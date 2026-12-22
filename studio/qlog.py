"""Question log - the raw material the brain learns from.

Every customer question is appended here with what happened: what was
retrieved, whether it answered, was blocked, or found nothing. This log is
what lets the brain improve itself - `tools/learn.py` reads it to surface
gaps, unknown slang, and the questions that need the expert's (Hazem's) answer.

Append-only JSONL. No PII beyond the question text.
"""
import json
import os
import threading

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths
LOG = _paths.kb("questions.jsonl")

# the brain now answers requests concurrently (thread pool), so appends must be
# serialized or lines can interleave and corrupt the log.
_WLOCK = threading.Lock()


def record(question, result, logged_in=False, ts=None):
    """ts passed in (scripts can't call time in some contexts); optional."""
    row = {
        "q": question,
        "type": result.get("source_type"),
        "sources": result.get("sources", []),
        "blocked": result.get("source_type") == "blocked",
        "answered": result.get("source_type") not in ("none", "blocked", "empty"),
        "logged_in": bool(logged_in),
        "verify_problems": result.get("verify_problems", []),
        "ts": ts,
    }
    line = json.dumps(row, ensure_ascii=False) + "\n"
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with _WLOCK:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(line)


def load():
    if not os.path.exists(LOG):
        return []
    return [json.loads(l) for l in open(LOG, encoding="utf-8") if l.strip()]
