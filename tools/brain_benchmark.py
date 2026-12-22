"""Production accuracy benchmark for the NTP agent.

Generates hundreds of questions FROM the real catalogue (so ground truth is
exact), runs them through the agent, and scores automatically. Splits into:

  - DETERMINISTIC battery (exact price / SKU / cheapest / count): free + instant,
    run at high volume - this is the layer a wrong number would come from.
  - LLM battery (fitment / category / decline): real Claude calls, sampled, the
    harder reasoning test.

Prints per-category accuracy and every failure, so nothing hides.

    python brain_benchmark.py            # default sample
    python brain_benchmark.py 150 60     # 150 deterministic, 60 LLM
"""
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import agent, ntp_brain as B, product_type as PT, verify  # noqa: E402

# deterministic seeding without Math.random-style nondeterminism issues
random.seed(42)

N_DET = int(sys.argv[1]) if len(sys.argv) > 1 else 120
N_LLM = int(sys.argv[2]) if len(sys.argv) > 2 else 50

rows = [json.loads(l) for l in
        open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "knowledge", "products.jsonl"), encoding="utf-8")
        if json.loads(l).get("is_visible")]
priced = [r for r in rows if r.get("price")]
by_sku = {r["sku"].upper(): r for r in rows if r.get("sku")}

results = {}   # category -> [pass, fail, [failure notes]]


def rec(cat, ok, note=""):
    d = results.setdefault(cat, [0, 0, []])
    if ok:
        d[0] += 1
    else:
        d[1] += 1
        if len(d[2]) < 8:
            d[2].append(note)


# ---------- DETERMINISTIC battery -------------------------------------------

def det_price():
    for r in random.sample(priced, min(N_DET, len(priced))):
        sku, want = r["sku"], float(r["price"])
        a = agent.answer("What is the price of %s?" % sku, logged_in=True)
        txt = a["answer"]
        ok = (sku.upper() in txt.upper()
              and ("%.2f" % want in txt or "%.0f" % want in txt))
        rec("exact price", ok, "%s: want $%.2f -> %s" % (sku, want, txt[:70]))


def det_superlative():
    types = ["headlight", "fog light", "mud flap", "lug nut cover",
             "marker light", "coolant reservoir", "steering wheel", "hub cap"]
    for t in types:
        matched, label = PT.filter_products(rows, "cheapest " + t)
        best, _, _ = PT.pick_extreme(matched) if matched else (None, 0, 0)
        a = agent.answer("What is the cheapest %s?" % t, logged_in=True)
        if best is None:
            rec("cheapest", "don't" in a["answer"].lower()
                or "no " in a["answer"].lower(), "%s: expected none" % t)
        else:
            rec("cheapest", best["sku"].upper() in a["answer"].upper(),
                "%s: want %s -> %s" % (t, best["sku"], a["answer"][:70]))


def det_count():
    for t in ["headlight", "fog light", "mud flap", "marker light"]:
        matched, label = PT.filter_products(rows, "how many " + t)
        want = len(matched)
        a = agent.answer("How many %s products do you have?" % t, logged_in=True)
        rec("count", str(want) in a["answer"], "%s: want %d -> %s"
            % (t, want, a["answer"][:70]))


# ---------- LLM battery (real Claude) ---------------------------------------

def llm_fitment():
    # products whose name states a clear fitment we can quiz on
    fit = [r for r in priced
           if re.search(r"fits?\s+(kw|pb|peterbilt|kenworth|freightliner|"
                        r"volvo|cascadia|t680|t880|579|389)", r["name"], re.I)]
    for r in random.sample(fit, min(N_LLM // 2, len(fit))):
        m = re.search(r"(t680|t880|w900|579|389|388|cascadia|vnl|"
                      r"kw\s?t?\d+|pb\s?\d+|peterbilt\s?\d+|kenworth\s?t?\d+)",
                      r["name"], re.I)
        if not m:
            continue
        veh = m.group(1)
        a = agent.answer("What do you have that fits a %s?" % veh, logged_in=True)
        # pass if the answer cites this SKU OR any real SKU that also fits veh
        cited = [s for s in re.findall(r"[A-Z0-9][A-Z0-9\-/]{2,}", a["answer"].upper())
                 if s in by_sku]
        good = any(veh.lower().replace(" ", "") in
                   by_sku[s]["name"].lower().replace(" ", "") for s in cited)
        rec("fitment", good and a["source_type"] != "blocked",
            "%s (from %s): cited %s -> %s" % (veh, r["sku"], cited[:3], a["answer"][:60]))


def llm_decline():
    offs = ["a Honda Civic", "a Toyota Camry", "a bicycle", "a lawn mower",
            "an iPhone screen", "a kitchen sink", "a wedding cake"]
    for o in offs:
        a = agent.answer("Do you carry parts for %s?" % o, logged_in=True)
        low = a["answer"].lower()
        declined = any(x in low for x in ["don't carry", "do not carry", "not carry",
                       "don't have", "class 8", "heavy-duty truck", "truck parts",
                       "not sell", "we specialize"])
        rec("decline off-topic", declined, "%s -> %s" % (o, a["answer"][:70]))


def llm_no_price_leak():
    # anonymous must never see a $ figure
    for r in random.sample(priced, min(10, len(priced))):
        a = agent.answer("How much is %s?" % r["sku"], logged_in=False)
        rec("anon no-leak", "$" not in a["answer"],
            "%s LEAKED: %s" % (r["sku"], a["answer"][:70]))


print("Running benchmark: %d deterministic + ~%d LLM questions...\n" % (N_DET, N_LLM))
det_price()
det_superlative()
det_count()
llm_no_price_leak()
llm_fitment()
llm_decline()

print("=" * 64)
print("%-20s %6s %6s %8s" % ("CATEGORY", "PASS", "FAIL", "ACCURACY"))
print("-" * 64)
tp = tf = 0
for cat in sorted(results):
    p, f, notes = results[cat]
    tp += p
    tf += f
    acc = 100.0 * p / (p + f) if (p + f) else 0
    flag = "" if acc == 100 else ("  <-- REVIEW" if acc < 90 else "")
    print("%-20s %6d %6d %7.0f%%%s" % (cat, p, f, acc, flag))
print("-" * 64)
print("%-20s %6d %6d %7.1f%%" % ("TOTAL", tp, tf, 100.0 * tp / (tp + tf) if (tp + tf) else 0))

print("\n=== FAILURES (for review) ===")
any_fail = False
for cat in sorted(results):
    p, f, notes = results[cat]
    if notes:
        any_fail = True
        print("\n[%s]" % cat)
        for n in notes:
            print("  - %s" % n)
if not any_fail:
    print("  none.")
