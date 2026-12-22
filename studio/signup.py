"""Dealer-acquisition intent: prospective buyers who show up in the chat asking
how to sign up, register, become a dealer, or find one. Real traffic already
does this - so instead of a generic catalogue answer, route them to the right
page AND capture their contact to Hazem's phone so a lead is never lost.

Returns a result dict for a signup/locate intent, else None.
"""
import json
import os
import re
import time

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths

LEADS = _paths.kb("leads.jsonl")
STORE = os.environ.get("NTP_STORE_URL", "https://nationaltruckparts.com").rstrip("/")

# "I want to buy / become a dealer / register" - anonymous prospect intent.
_BECOME = re.compile(
    r"\b(become a dealer|sign\s?up|sign me up|regist\w*|create (an? )?account|"
    r"open (an? )?account|new account|get (a|an) (login|log in|account)|"
    r"set up (an? )?account|apply|application|wholesale account|dealer account|"
    r"how (do|can|would) i (buy|order|purchase|get pricing|see prices|get started)|"
    r"how (do|to) (i )?(buy|order|get started|sign up|log ?in|register)|"
    r"(buy|order|purchase) (in )?bulk|wholesale pricing|trade account|"
    r"where.*(get|see) (the )?prices?)\b", re.I)

# "where's a dealer near me" - buyer looking for a local reseller.
_LOCATE = re.compile(
    r"\b(find|locate|where.{0,15}(is|are|can i (find|get)))\b.{0,20}\bdealer(s)?\b"
    r"|\bdealer(s)? (near|around|by) me\b|\bnearest dealer\b|\blocal dealer\b"
    r"|\bwho sells\b", re.I)

_EMAIL = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
_PHONE = re.compile(r"(?:\+?1[\s.\-]?)?\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]?\d{4}")

_CTX = re.compile(r"\b(dealer|account|sign\s?up|regist|apply|wholesale|login|log in|buy)\b", re.I)


def _become_msg():
    return (
        "NTP sells wholesale to the trade, so pricing and online ordering open up "
        "once you're set up with a dealer account. Two quick steps:\n\n"
        "1. Apply here: %s/become-a-dealer\n"
        "2. Once you're approved and logged in, your dealer pricing shows up and you "
        "can order right here in the chat.\n\n"
        "Want an NTP rep to reach out and get you set up faster? Just drop your name, "
        "your shop or company, and the best phone or email - I'll send it straight to "
        "the team." % STORE)


def _locate_msg():
    return (
        "Looking for a dealer near you? Use our locator: %s/locate-dealer - enter your "
        "location and it'll show the closest NTP dealers.\n\n"
        "If you're a shop or reseller who wants to buy wholesale directly, you can apply "
        "to become a dealer here: %s/become-a-dealer." % (STORE, STORE))


def _save_lead(contact, question, history):
    row = {"contact": contact, "q": question,
           "history": [h.get("q", "") for h in (history or [])[-4:]],
           "ts": int(time.time())}
    try:
        os.makedirs(os.path.dirname(LEADS), exist_ok=True)
        with open(LEADS, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _has_signup_context(q, history):
    if _BECOME.search(q) or _LOCATE.search(q):
        return True
    for h in (history or [])[-4:]:
        if _CTX.search((h.get("q") or "") + " " + (h.get("a") or "")):
            return True
    return False


def handle(question, history=None):
    q = question.strip()

    # 1. A prospect dropped contact info in a signup conversation -> capture the lead.
    email = _EMAIL.search(q)
    phone = _PHONE.search(q)
    if (email or phone) and _has_signup_context(q, history):
        contact = q
        _save_lead(contact, q, history)
        try:
            from studio import escalate
            escalate.notify(
                "\U0001F680 NEW DEALER LEAD from the website chat:\n\n\"%s\"\n\n"
                "(they were asking about signing up / becoming a dealer)" % q[:400])
        except Exception:
            pass
        return {"answer": ("Got it - thank you! I've passed your info straight to the "
                           "NTP team and someone will reach out shortly to get you set "
                           "up. In the meantime you can start your application here: "
                           "%s/become-a-dealer." % STORE),
                "sources": [], "source_type": "lead_captured"}

    # 2. "where's a dealer near me"
    if _LOCATE.search(q):
        return {"answer": _locate_msg(), "sources": [], "source_type": "locate_dealer"}

    # 3. "how do I sign up / become a dealer / start buying"
    if _BECOME.search(q):
        return {"answer": _become_msg(), "sources": [], "source_type": "become_dealer"}

    return None
