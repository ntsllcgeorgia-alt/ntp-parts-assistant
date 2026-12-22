"""Adversarial eval of the NTP catalogue brain. Find where it's WRONG.

For each question we know the ground-truth answer from the data, ask the brain,
and check whether it (a) retrieved the right product and (b) stated the right
price/fact. Prints PASS/FAIL per item so failures are undeniable.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import ntp_brain as B  # noqa: E402

FULL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "knowledge", "products.jsonl")
rows = [json.loads(l) for l in open(FULL, encoding="utf-8")]
by_sku = {r["sku"].upper(): r for r in rows if r.get("sku")}


def price_of(sku):
    r = by_sku.get(sku.upper())
    return float(r["price"]) if r and r.get("price") else None


# Build test cases straight from real data so ground truth is exact.
visible = [r for r in rows if r.get("is_visible") and r.get("price") and r.get("sku")]

# a few concrete SKUs that exist, for exact-lookup + price tests
sample_skus = [r["sku"] for r in visible[:4]] + ["CR4202", "CR4208"]

CASES = []
for sku in sample_skus:
    r = by_sku.get(sku.upper())
    if not r:
        continue
    CASES.append({
        "q": "What is the price of %s?" % sku,
        "want_sku": sku,
        "want_price": price_of(sku),
        "kind": "exact-price",
    })

CASES += [
    {"q": "What coolant reservoir fits a 2015 Kenworth T680?",
     "want_sku": "CR4202", "want_price": price_of("CR4202"), "kind": "fitment"},
    {"q": "Do you sell mud flaps with a Peterbilt logo?",
     "want_contains": ["mud flap"], "kind": "category"},
    {"q": "I need a 33mm lug nut cover. What do you have?",
     "want_contains": ["lug", "cover"], "kind": "category"},
    {"q": "Do you carry a flux capacitor for a DeLorean?",
     "want_refusal": True, "kind": "not-in-catalog"},
    {"q": "What's the cheapest LED headlight you stock?",
     "want_contains": ["headlight"], "want_absent": ["fog", "dome", "marker"],
     "kind": "superlative-type"},
    {"q": "What is the cheapest fog light?",
     "want_contains": ["fog"], "kind": "superlative-type"},
    {"q": "How many headlights do you have?",
     "want_contains": ["headlight"], "kind": "count"},
]


def run():
    B.ensure_model()
    docs = B.load_docs()
    index = B.BM25(docs)
    passed = failed = 0
    for i, c in enumerate(CASES, 1):
        # mirror main(): exact SKU -> structured -> semantic + LLM
        direct = B.direct_sku_answer(c["q"])
        struct = None if direct else B.structured_answer(c["q"])
        if direct:
            ans, hits = direct, []
        elif struct:
            ans, hits = struct, []
        else:
            hits = index.search(c["q"], top=6)
            ans = B.ask(c["q"], hits)
        low = ans.lower()
        ok = True
        reasons = []

        if c.get("want_sku"):
            if c["want_sku"].upper() not in ans.upper():
                ok = False
                reasons.append("missing SKU %s" % c["want_sku"])
        if c.get("want_price") is not None:
            # accept the price with or without $ and cents
            p = c["want_price"]
            pats = ["%.2f" % p, "%.0f" % p, "$%.2f" % p]
            if not any(x in ans for x in pats):
                ok = False
                reasons.append("price %.2f not stated" % p)
        for kw in c.get("want_contains", []):
            if kw.lower() not in low:
                ok = False
                reasons.append("missing '%s'" % kw)
        for kw in c.get("want_absent", []):
            if kw.lower() in low:
                ok = False
                reasons.append("WRONG TYPE leaked in: '%s'" % kw)
        if c.get("want_refusal"):
            refused = any(x in low for x in
                          ["do not", "don't", "no ", "not carry", "not in",
                           "cannot find", "no match", "not available", "not sell"])
            if not refused:
                ok = False
                reasons.append("did NOT refuse an out-of-catalogue item")

        print("\n[%d] %s  %s" % (i, "PASS" if ok else "FAIL", c["kind"]))
        print("  Q: %s" % c["q"])
        print("  A: %s" % ans.strip().replace("\n", " ")[:240])
        if not ok:
            print("  >> %s" % "; ".join(reasons))
            print("  retrieved: %s" % ", ".join(d["sku"] for d, _ in hits[:4]))
            failed += 1
        else:
            passed += 1

    print("\n==== %d PASS / %d FAIL ====" % (passed, failed))


if __name__ == "__main__":
    run()
