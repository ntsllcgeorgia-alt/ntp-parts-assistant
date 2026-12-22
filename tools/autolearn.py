"""Nightly auto-reflection - the brain thinking about its own traffic.

Runs unattended (systemd timer). Reads the live question log and maintains
knowledge/brain_insights.json:

  - stats      : how many asked, answered %, gaps, blocks
  - demand     : what dealers ask about most (where to add depth)
  - gaps       : the actual questions it could NOT answer -> your queue to teach
  - blocks     : answers the safety net stopped (possible data problems)
  - slang      : words dealers used that aren't in the catalogue vocabulary
                 (candidate synonyms to teach)

SAFE by design: it auto-*surfaces* everything but never auto-rewrites a fact -
a wrong auto-learned part number would be worse than a gap. The gaps queue is
what the dashboard shows you to answer and lock in permanently.
"""
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths  # noqa: E402

KB = _paths.kb()
STOP = set("the a an of for to is are do you your with and or what which how many "
           "much price cost in on my me i need want does it fit fits have has "
           "carry sell stock this that they them can could would will show list "
           "give get got find looking any all whats where when who".split())


def load_questions():
    p = _paths.kb("questions.jsonl")
    if not os.path.exists(p):
        return []
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def catalog_vocab():
    """Every word the catalogue actually knows - to detect unknown slang."""
    vocab = set()
    docs = _paths.kb("documents.jsonl")
    if os.path.exists(docs):
        for line in open(docs, encoding="utf-8"):
            for w in re.findall(r"[a-z0-9]+", json.loads(line)["text"].lower()):
                vocab.add(w)
    return vocab


def main():
    rows = load_questions()
    if not rows:
        print("no questions yet")
        return
    n = len(rows)
    answered = sum(1 for r in rows if r.get("answered"))
    gaps = [r for r in rows if r.get("type") in ("none", "empty")]
    blocks = [r for r in rows if r.get("blocked")]

    # demand: content words across all questions
    words = Counter()
    for r in rows:
        for w in re.findall(r"[a-z0-9]+", (r.get("q") or "").lower()):
            if w not in STOP and len(w) > 2 and not w.isdigit():
                words[w] += 1

    # unknown slang: frequent question words the catalogue never uses
    vocab = catalog_vocab()
    slang = [(w, c) for w, c in words.most_common(60)
             if w not in vocab and c >= 2]

    insights = {
        "stats": {"asked": n, "answered": answered,
                  "answered_pct": round(100.0 * answered / n, 1),
                  "gaps": len(gaps), "blocks": len(blocks)},
        "demand": words.most_common(25),
        "gaps": [{"q": r.get("q"), "ts": r.get("ts")} for r in gaps][-50:],
        "blocks": [{"q": r.get("q"), "why": r.get("verify_problems"),
                    "ts": r.get("ts")} for r in blocks][-50:],
        "slang_candidates": slang,
    }
    out = _paths.kb("brain_insights.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(insights, fh, ensure_ascii=False, indent=1)
    s = insights["stats"]
    print("auto-learn: %d asked, %.0f%% answered, %d gaps, %d blocks, %d slang"
          % (s["asked"], s["answered_pct"], s["gaps"], s["blocks"], len(slang)))


if __name__ == "__main__":
    main()
