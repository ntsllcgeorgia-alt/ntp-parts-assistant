"""Human-in-the-loop escalation - when the brain can't answer, reach Hazem.

Flow:
  1. Brain returns a gap/blocked answer -> server calls open_ticket().
  2. We Telegram the question to Hazem's phone with a short ticket code.
  3. Hazem REPLIES to that Telegram message from his phone.
  4. tools/telegram_poller.py reads the reply and writes the answer.
  5. The widget polls /pending and drops Hazem's answer into the live chat.

Two files, single-writer each (no cross-process races):
  escalations.json  - server writes (ticket + telegram message id), poller reads
  answers.json      - poller writes (Hazem's reply), server reads

Dormant until TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID are set - safe to deploy now.
"""
import json
import os
import re
import secrets
import time
import urllib.parse
import urllib.request

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths

TICKETS = _paths.kb("escalations.json")
ANSWERS = _paths.kb("answers.json")

BOT = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT = os.environ.get("TELEGRAM_CHAT_ID", "")


def enabled():
    return bool(BOT and CHAT)


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _tg(method, **params):
    url = "https://api.telegram.org/bot%s/%s" % (BOT, method)
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data)
    return json.loads(urllib.request.urlopen(req, timeout=20).read())


def open_ticket(question, history=None):
    """Create a ticket, ping Hazem on Telegram, return the ticket id (or None)."""
    if not enabled():
        return None
    tid = secrets.token_hex(3)          # short code, e.g. 'a3f9c1'
    ctx = ""
    if history:
        last = [h.get("q", "") for h in history[-2:] if h.get("q")]
        if last:
            ctx = "\n(context: " + " / ".join(last) + ")"
    text = ("🔧 NTP chat needs you [#%s]\n\nA customer asked:\n\"%s\"%s\n\n"
            "Reply to THIS message with the answer and I'll send it to them."
            % (tid, question, ctx))
    try:
        r = _tg("sendMessage", chat_id=CHAT, text=text)
        msg_id = r.get("result", {}).get("message_id")
    except Exception:
        return None
    store = _load(TICKETS)
    store[tid] = {"q": question, "ts": int(time.time()),
                  "tg_msg_id": msg_id, "status": "open"}
    _save(TICKETS, store)
    return tid


def get_answer(ticket_id):
    """Hazem's answer for a ticket, or None if he hasn't replied yet."""
    return _load(ANSWERS).get(ticket_id)


def notify(text):
    """Fire-and-forget Telegram ping to Hazem (no ticket/poll). Used for dealer
    leads so a prospective buyer is never lost. Returns True if sent."""
    if not enabled():
        return False
    try:
        _tg("sendMessage", chat_id=CHAT, text=text)
        return True
    except Exception:
        return False


# -------- poller side (imported by tools/telegram_poller.py) --------

def ticket_for_message(reply_to_msg_id):
    """Map a Telegram reply back to the ticket it answers."""
    for tid, t in _load(TICKETS).items():
        if t.get("tg_msg_id") == reply_to_msg_id:
            return tid
    return None


def oldest_open_ticket():
    """Fallback when Hazem sends a plain message (not a reply): the oldest
    still-unanswered ticket."""
    store = _load(TICKETS)
    answered = _load(ANSWERS)
    opens = [(t["ts"], tid) for tid, t in store.items() if tid not in answered]
    return min(opens)[1] if opens else None


# very common words that make bad retrieval keywords
_STOP_KW = {"the", "a", "an", "is", "are", "was", "were", "do", "does", "did",
            "what", "which", "when", "where", "how", "who", "why", "can", "you",
            "your", "my", "me", "i", "we", "it", "this", "that", "for", "of",
            "to", "in", "on", "and", "or", "with", "have", "has", "get", "any",
            "please", "thanks", "hi", "hey", "would", "could", "should", "much"}


def _learn_from_answer(question, answer):
    """COMPOUNDING MEMORY: turn Hazem's phone reply into permanent taught
    knowledge, keyed to the original question's words, so the brain answers it
    directly next time instead of escalating again."""
    q = (question or "").strip()
    a = (answer or "").strip()
    if not q or len(a) < 2:
        return
    from studio import expert
    words = re.findall(r"[a-z0-9][a-z0-9\-]{2,}", q.lower())
    kws = [w for w in dict.fromkeys(words) if w not in _STOP_KW][:8]
    if not kws:
        return
    topic = "dealer-q-%s-%d" % (kws[0], int(time.time()))
    text = "When a dealer asks \"%s\", the answer is: %s" % (q, a)
    try:
        expert.teach(topic, text, kws, source="Hazem (chat escalation reply)")
    except Exception:
        pass


def record_answer(ticket_id, answer):
    ans = _load(ANSWERS)
    ans[ticket_id] = {"answer": answer, "ts": int(time.time())}
    _save(ANSWERS, ans)
    store = _load(TICKETS)
    if ticket_id in store:
        store[ticket_id]["status"] = "answered"
        _save(TICKETS, store)
        # teach the brain this Q->A permanently (never re-escalate the same gap)
        _learn_from_answer(store[ticket_id].get("q", ""), answer)
