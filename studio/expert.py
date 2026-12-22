"""Expert knowledge layer - Hazem's 15 years, taught to the brain.

Facts, rules, and conventions that are NOT in the BigCommerce data: lens-color
suffixes, fitment gotchas, cross-references, "these two look alike but aren't".
Retrieved by keyword and injected into the answer context, so Claude can EXPLAIN
using the expert's knowledge, not just list catalogue rows.

This is how the brain surpasses the catalogue - and eventually the expert - by
combining perfect recall with captured judgment. Add to it via `teach()`.
"""
import json
import os
import re

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths
KB = _paths.kb("expert_knowledge.jsonl")


def load():
    if not os.path.exists(KB):
        return []
    return [json.loads(l) for l in open(KB, encoding="utf-8") if l.strip()]


def relevant(question, k=3):
    """Expert notes whose keywords/topic overlap the question."""
    notes = load()
    ql = question.lower()
    qwords = set(re.findall(r"[a-z0-9]+", ql))
    scored = []
    for n in notes:
        kws = [w.lower() for w in n.get("keywords", [])]
        # phrase keywords ("what does") match on substring; single words on token
        score = 0
        for kw in kws:
            if " " in kw:
                if kw in ql:
                    score += 2
            elif kw in qwords:
                score += 1
        if score:
            scored.append((score, n))
    scored.sort(key=lambda kv: kv[0], reverse=True)
    return [n for _, n in scored[:k]]


def context_block(question):
    """Formatted expert notes to prepend to the LLM context, or ''."""
    notes = relevant(question)
    if not notes:
        return ""
    lines = ["EXPERT KNOWLEDGE (NTP staff expertise - use it to explain accurately):"]
    for n in notes:
        lines.append("- %s" % n["text"])
    return "\n".join(lines)


def teach(topic, text, keywords, source="Hazem"):
    """Append a new expert note. Returns the note id."""
    nid = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")[:50]
    note = {"id": nid, "topic": topic, "text": text,
            "keywords": keywords, "source": source}
    with open(KB, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(note, ensure_ascii=False) + "\n")
    return nid
