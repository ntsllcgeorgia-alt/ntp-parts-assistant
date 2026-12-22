"""Widget funnel log - measures reach -> open -> ask.

`questions.jsonl` only ever sees a dealer who actually TYPED something. It
cannot tell us whether the widget was even seen, so "4 questions a day" is
unreadable: is nobody visiting, is nobody noticing the launcher, or is
everybody noticing it and choosing not to ask? Those three have completely
different fixes.

This records the two steps before the question:
  impression  the widget rendered on a page (reach)
  open        the dealer opened the panel (interest)
  ask         the dealer sent a question (engagement)
keyed by an anonymous per-tab session id, so the funnel is computed as UNIQUE
SESSIONS at each stage rather than raw hit counts.

Append-only JSONL, same shape and discipline as qlog. No PII: no name, email,
IP, or customer id - just a random client-generated id, the page path, and the
step. `logged` is a client-side hint for segmenting only; it is never trusted
for anything that matters (pricing still requires the verified BC JWT).
"""
import json
import os
import threading

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths

LOG = _paths.kb("beacons.jsonl")

# Only these steps are ever written - an open endpoint must not let anyone
# invent log fields or flood the file with arbitrary strings.
STEPS = ("impression", "open", "ask", "lead", "cart")

_WLOCK = threading.Lock()
_MAX = 160          # clip every free-text field; the endpoint is public


def _clip(s, n=_MAX):
    if not isinstance(s, str):
        return ""
    s = s.replace("\n", " ").replace("\r", " ").strip()
    return s[:n]


def record(step, sid, path="", ref="", dev="", logged=False, ts=None):
    """Append one funnel event. Returns True if it was written."""
    if step not in STEPS:
        return False
    row = {
        "step": step,
        "sid": _clip(sid, 40),
        "path": _clip(path),
        "ref": _clip(ref, 80),
        "dev": "m" if dev == "m" else "d",
        "logged": bool(logged),
        "ts": ts,
    }
    line = json.dumps(row, ensure_ascii=False) + "\n"
    with _WLOCK:
        # This runs on the event loop and fires on EVERY page view, so the hot
        # path is just the append - no makedirs stat per beacon. The directory
        # is created only on the one call that finds it missing.
        try:
            with open(LOG, "a", encoding="utf-8") as fh:
                fh.write(line)
        except FileNotFoundError:
            os.makedirs(os.path.dirname(LOG), exist_ok=True)
            with open(LOG, "a", encoding="utf-8") as fh:
                fh.write(line)
    return True


# One impression per page view means this file grows forever. load() is called
# by the report, so an unbounded read would eventually pull hundreds of MB into
# the live brain's process. The log is append-only and chronological, so reading
# a bounded TAIL is exact for recent windows - which is all the report asks for.
MAX_READ = int(os.environ.get("NTP_BEACON_MAX_READ", str(8 * 1024 * 1024)))


def load(max_bytes=MAX_READ):
    """Newest events, capped. Returns (rows, truncated)."""
    if not os.path.exists(LOG):
        return [], False
    truncated = False
    with open(LOG, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        if max_bytes and size > max_bytes:
            fh.seek(size - max_bytes)
            fh.readline()          # discard the partial line we landed inside
            truncated = True
        raw = fh.read()
    out = []
    for line in raw.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue          # never let one bad line kill the report
    return out, truncated


def funnel(since_ts=None):
    """Unique-session funnel + the pages that actually produce opens.

    Sessions, not hits: one dealer browsing 12 pages is 1 reach, not 12."""
    all_rows, truncated = load()
    rows = [r for r in all_rows if not since_ts or (r.get("ts") or 0) >= since_ts]
    seen = {s: set() for s in STEPS}
    hits = {s: 0 for s in STEPS}
    pages = {}
    for r in rows:
        st = r.get("step")
        if st not in seen:
            continue
        hits[st] += 1
        sid = r.get("sid") or ""
        if sid:
            seen[st].add(sid)
        if st == "open":
            p = r.get("path") or "/"
            pages[p] = pages.get(p, 0) + 1
    reach = len(seen["impression"]) or 0
    opens = len(seen["open"]) or 0
    asks = len(seen["ask"]) or 0

    def pct(n, d):
        return round(100.0 * n / d, 1) if d else 0.0

    return {
        "sessions_reached": reach,
        "sessions_opened": opens,
        "sessions_asked": asks,
        "open_rate_pct": pct(opens, reach),
        "ask_rate_pct": pct(asks, opens),
        "end_to_end_pct": pct(asks, reach),
        "raw_hits": hits,
        "top_open_pages": sorted(pages.items(), key=lambda kv: -kv[1])[:10],
        "events": len(rows),
        # never let the report imply it saw everything when it didn't
        "truncated": truncated,
    }
