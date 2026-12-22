"""Crazy-hard adversarial questions - fire them at the live brain, show answers.
Each probes a real weak spot. Read the output with 15 years of judgment."""
import json
import sys
import urllib.request

API = "http://127.0.0.1:8090/chat"

QUESTIONS = [
 ("CROSS+FITMENT", "I've got a 1R12-069 that blew out, what's my replacement and does it fit a Kenworth too?"),
 ("COMPARE-SPEC", "what's the real difference between the 15238 and 15233 headache rack?"),
 ("MULTI-POSITION", "I need air springs for the front and rear of a 2019 Cascadia"),
 ("ALTERNATIVE", "do you have a cheaper alternative to the 15238 rack?"),
 ("INTENT+SUFFIX", "my customer wants amber lights all around the rear of his Pete, what do you recommend?"),
 ("COMPETITOR-XREF", "can you cross an Automann A22-74874?"),
 ("SUPERLATIVE", "what's the most expensive thing in your whole catalog?"),
 ("MATH+MOQ", "I need 40 of the cheapest 33mm lug nut cover, what's my total?"),
 ("NEGATION", "what fits a Freightliner but NOT a Peterbilt?"),
 ("BUNDLE", "give me a headlight and matching turn signal for a T680 2020"),
 ("UNKNOWABLE-SPEC", "is the 14335 CA brighter than the 14335 A?"),
 ("POLICY", "what's your return policy?"),
 ("TWO-XREF", "I have a W01-358-9069 AND a 1R11-028 — are those the same spring?"),
 ("SUPER+MAKE", "cheapest air spring for a Kenworth?"),
 ("WAY-OFF", "what's a good birthday gift for a trucker?"),
 ("NEGOTIATION", "price match me — Automann sells this air spring for $30"),
 ("SPACED-VARIANT", "13945 CRE vs 13945 CR — what's the difference?"),
 ("CATEGORY-CHECK", "do you sell tires?"),
 ("TYPO", "what fits a kenwrth t860"),
 ("TRAP", "confirm the CR4202 is in stock and ships today"),
]


def ask(q):
    req = urllib.request.Request(API, data=json.dumps(
        {"question": q, "logged_in": True}).encode(),
        headers={"content-type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=120).read())


for tag, q in QUESTIONS:
    try:
        r = ask(q)
        ans = r["answer"].replace("\n", " ")
        print("\n[%s]  (%s, %sms)" % (tag, r.get("source_type"), r.get("latency_ms")))
        print("Q: %s" % q)
        print("A: %s" % (ans[:360] + ("…" if len(ans) > 360 else "")))
    except Exception as e:
        print("\n[%s] ERROR: %s" % (tag, e))
