"""The brain's self-reflection - it reads the questions people asked and works
out where it's weak, so it can grow.

This is "the brain having thoughts": it looks at its own question log and
surfaces, for Hazem:
  1. GAPS   - questions it couldn't answer / escalated / found nothing for.
  2. SLANG  - words customers use that aren't in the catalogue vocabulary
             (candidate synonyms to teach).
  3. DEMAND - what customers ask about most (where to focus).
  4. BLOCKS - answers the safety net stopped (possible model slips or bad data).

Each GAP becomes a teaching opportunity (expert.teach) or a data fix in BC.

    python tools/learn.py            # full report
"""
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import qlog, ntp_brain as B  # noqa: E402

log = qlog.load()
if not log:
    print("No questions logged yet. The brain grows once customers start asking.")
    sys.exit(0)

n = len(log)
answered = sum(1 for r in log if r.get("answered"))
gaps = [r for r in log if r.get("type") in ("none",)]
blocked = [r for r in log if r.get("blocked")]

print("=" * 60)
print("BRAIN SELF-REFLECTION  -  %d questions asked" % n)
print("=" * 60)
print("answered: %d (%.0f%%) | gaps: %d | blocked: %d"
      % (answered, 100.0 * answered / n, len(gaps), len(blocked)))

# 1. GAPS - couldn't answer
print("\n--- GAPS (couldn't answer - teach these or fix the data) ---")
gap_counts = Counter(r["q"].strip().lower() for r in gaps)
for q, c in gap_counts.most_common(15):
    print("  x%-2d  %s" % (c, q[:70]))
if not gaps:
    print("  none - answered everything asked so far.")

# 2. SLANG - customer words not in the catalogue vocabulary
print("\n--- UNKNOWN WORDS (customer slang -> candidate synonyms to teach) ---")
vocab = set()
for d in B.load_docs():
    vocab.update(re.findall(r"[a-z0-9]+", d["text"].lower()))
STOP = set("the a an is are do you have my me i what which for to of in on it "
           "does can with and or need want get how much price cost fit fits "
           "your this that they them we our there here about".split())
unknown = Counter()
for r in log:
    for w in re.findall(r"[a-z]{3,}", r["q"].lower()):
        if w not in vocab and w not in STOP:
            unknown[w] += 1
for w, c in unknown.most_common(20):
    print("  x%-2d  %s" % (c, w))
if not unknown:
    print("  none - customers speak the catalogue's language.")

# 3. DEMAND - most-asked topics
print("\n--- TOP DEMAND (what customers ask about most) ---")
topic = Counter()
for r in log:
    for w in re.findall(r"[a-z]{4,}", r["q"].lower()):
        if w in vocab and w not in STOP:
            topic[w] += 1
for w, c in topic.most_common(15):
    print("  x%-2d  %s" % (c, w))

# 4. BLOCKS - safety net stopped these
if blocked:
    print("\n--- SAFETY-NET BLOCKS (review: model slip or bad data?) ---")
    for r in blocked[:12]:
        probs = "; ".join(r.get("verify_problems", []))[:80]
        print("  %s  [%s]" % (r["q"][:55], probs))

print("\n" + "=" * 60)
print("NEXT: teach a gap -> studio/expert.py teach(topic, text, keywords)")
print("      or fix the product's data in BigCommerce.")
