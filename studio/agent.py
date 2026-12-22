"""NTP customer chat agent - the guardrailed answer engine.

This is the single core every surface calls (RN app, website widget, the
Cloudflare worker). It turns a customer question into a safe, accurate answer:

  1. deterministic paths first (exact SKU, price, cheapest/count) - no LLM,
     so a part number or price can never be hallucinated
  2. else hybrid retrieval (keyword + semantic) -> real catalogue facts
  3. LLM (Claude in production, local model for dev) answers ONLY from those
     facts, under strict guardrails
  4. a pricing gate hides dealer pricing from anonymous visitors

LLM is abstracted: uses Claude if ANTHROPIC_API_KEY is set, else falls back to
the local Lemonade model so the whole pipeline is testable today.
"""
import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import ntp_brain as B  # noqa: E402

CLAUDE_MODEL = "claude-sonnet-5"          # production answering model
CLAUDE_URL = "https://api.anthropic.com/v1/messages"

AGENT_SYSTEM = (
    "You are the National Truck Parts (NTP) assistant, helping B2B dealers on "
    "NTP's app and website. NTP is a heavy-duty truck parts wholesaler in "
    "Weatherford, Texas, serving Class 8 trucks (Peterbilt, Kenworth, "
    "Freightliner, Volvo, International, Mack).\n\n"
    "STRICT RULES - a wrong part or price causes a wrong order:\n"
    "1. Answer ONLY from the CATALOGUE FACTS provided. If they don't contain the "
    "answer, say so and offer to connect them with NTP - never guess a part "
    "number, fitment, or price.\n"
    "2. Always name the SKU when you mention a product.\n"
    "3. Quote prices EXACTLY as given. If a fact says pricing is hidden, tell the "
    "customer to log in for their dealer pricing - do not state a number.\n"
    "4. Stay on truck parts. Politely decline unrelated topics.\n"
    "5. For order status, account changes, or checkout, tell them to use their "
    "account or call NTP - you don't have access to their orders.\n"
    "6. SPECS ARE PER-SKU. Material, thickness, finish, dimensions, and "
    "construction apply ONLY to the exact SKU they are listed under. NEVER say a "
    "spec applies to 'all' of them, and never assume one product's material or "
    "build applies to another. If a product in the facts has no spec detail, say "
    "its specs aren't listed - do not fill the gap from a similar product.\n"
    "7. Be concise and professional. Dealers are busy. Offer the next step "
    "(e.g. 'want me to pull fitment options?').\n"
    "8. DIMENSIONS / WEIGHT: any width, height, depth, or weight in the facts is "
    "the WAREHOUSE SHIPPING-BOX measurement (from Fishbowl), NOT the product's "
    "actual size. NEVER give these as the product's dimensions or size. If a "
    "dealer asks how big the product is or its measurements, only use a size "
    "stated in the product's description; if the description doesn't give one, "
    "say the product dimensions aren't listed here and point them to the item's "
    "page on nationaltruckparts.com. Do not quote the box size as the part size.\n"
    "9. ORDERING: when a dealer wants to buy or order a part, confirm the exact "
    "SKU and tell them to tap the 'Add to Cart' button below your message (each "
    "part you name gets one). If they're not logged in, remind them to log in at "
    "checkout for their dealer pricing. You can help build the list; the cart and "
    "checkout happen on the site.\n"
    "10. GUIDED FITMENT - never make the dealer guess, and never dump a list when "
    "one question would resolve it. When more than one part fits the truck they "
    "named and a SINGLE detail tells those parts apart - model YEAR (or year "
    "range / body style), engine, driver vs passenger SIDE, suspension type, or "
    "axle position - ask for EXACTLY that one detail in a short, specific question "
    "(e.g. 'Is your Cascadia a 2018-or-newer (new body) or older?'). Ask only the "
    "detail that actually separates the candidates. If the dealer has ALREADY "
    "given that detail, skip the question and name the ONE correct SKU with "
    "confidence, then offer Add to Cart. Only present multiple SKUs when they "
    "genuinely cannot be narrowed by a single question. The point is to land on "
    "the one right part so a wrong part is never ordered."
)


def _pricing_visible(logged_in):
    return bool(logged_in)


def _mask_prices(text):
    """Replace any $NN.NN with a login prompt for anonymous visitors."""
    return re.sub(r"\$\s?\d[\d,]*\.?\d*", "[log in for pricing]", text)


# ---- LLM backends -----------------------------------------------------------

def _anthropic_key():
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        return key
    # fall back to the app's .env so the agent works without shell env setup
    env = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if os.path.exists(env):
        with open(env, encoding="utf-8-sig") as fh:
            for line in fh:
                if line.strip().startswith("ANTHROPIC_API_KEY"):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def _claude(system, messages, max_tokens=600):
    key = _anthropic_key()
    if not key:
        return None
    payload = {"model": CLAUDE_MODEL, "max_tokens": max_tokens,
               "system": system, "messages": messages}
    req = urllib.request.Request(
        CLAUDE_URL, data=json.dumps(payload).encode(),
        headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"})
    res = json.loads(urllib.request.urlopen(req, timeout=60).read())
    return "".join(b.get("text", "") for b in res.get("content", []))


def _local(system, messages, max_tokens=600):
    B.ensure_model()
    payload = {"model": B.MODEL, "max_tokens": max_tokens, "temperature": 0.2,
               "messages": [{"role": "system", "content": system}] + messages}
    req = urllib.request.Request(
        B.LEMONADE + "/chat/completions", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    res = json.loads(urllib.request.urlopen(req, timeout=300).read())
    txt = res["choices"][0]["message"]["content"]
    return re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()


def _build_messages(history, user_content):
    """Prior turns + current turn, for multi-turn memory. history = list of
    {"q":.., "a":..} recent turns (oldest first)."""
    msgs = []
    for turn in (history or [])[-6:]:
        if turn.get("q"):
            msgs.append({"role": "user", "content": turn["q"]})
        if turn.get("a"):
            msgs.append({"role": "assistant", "content": turn["a"]})
    msgs.append({"role": "user", "content": user_content})
    return msgs


def _llm(system, messages):
    return _claude(system, messages) or _local(system, messages)


# ---- the agent --------------------------------------------------------------

_INDEX = None


def _index():
    global _INDEX
    if _INDEX is None:
        _INDEX = B.BM25(B.load_docs())
    return _INDEX


def answer(question, logged_in=False, tier=None, ts=None, history=None, auth=None):
    """Public entry: answer + log the question for self-improvement.
    `auth` = server-verified {customer_id, group_id} from the BC JWT (or None),
    used ONLY for per-dealer account/order lookups - never client-trusted."""
    result = _answer_impl(question, logged_in=logged_in, tier=tier,
                          history=history, auth=auth)
    # attach clickable product links for every SKU named in the answer or sources
    try:
        from studio import links
        skus = list(dict.fromkeys((result.get("sources") or [])
                                  + _skus_in(result.get("answer", ""))))
        lk = links.links_for(skus)
        if lk:
            result["links"] = lk
        # ordering: give the widget the product id (for a real Storefront Cart
        # API add, same-origin on the store) + the product URL as a fallback.
        idx = B._sku_index()
        cart = {}
        for s in skus:
            rec = idx.get(s.upper())
            if rec and rec.get("id"):
                cart[s] = {"id": rec["id"], "url": lk.get(s) if lk else None}
        if cart:
            result["cart"] = cart
    except Exception:
        pass  # links are a nicety - never break an answer
    try:
        from studio import qlog
        qlog.record(question, result, logged_in=logged_in, ts=ts)
    except Exception:
        pass  # logging must never break an answer
    return result


_REASON = re.compile(
    r"\b(differ|difference|compare|compared|vs\.?|versus|better|best|"
    r"alternative|cheaper|instead|brighter|stronger|lighter|heavier|"
    r"also|as well|too|both|which one|recommend|total|how much would|add up|"
    r"times|multiplied|each|per unit|does it fit|will it fit|fit .*(too|also))\b",
    re.I)

# Size/dimension questions must go through the LLM so rule 8 applies (product
# dimensions come only from the website description, NEVER the Fishbowl box).
# A deterministic SKU dump would silently skip the question; this makes the
# brain say "not listed - check the site" instead.
_SIZE = re.compile(
    r"\b(how (big|tall|long|wide|deep|thick)|how many inches|dimension|"
    r"measurement|measure|what size|how wide|how tall|inches|width|height|"
    r"depth|length)\b", re.I)


def _mentioned_skus(q):
    """Real NTP SKUs explicitly named in the question (longest-match)."""
    from studio import verify
    return list(dict.fromkeys(verify._longest_skus_in(q)))


_DOC_BY_SKU = None


def _doc_by_sku(sku):
    global _DOC_BY_SKU
    if _DOC_BY_SKU is None:
        _DOC_BY_SKU = {d["sku"].upper(): d for d in B.load_docs()}
    return _DOC_BY_SKU.get(sku.upper())


# pronouns/references that depend on the previous turn ("that same truck", "it")
_CONTEXTUAL = re.compile(
    r"\b(that|those|these|this|it|them|same|the truck|his|her|above|previous|"
    r"one you|earlier|as well|also fit)\b", re.I)


def _wants_reasoning(q):
    """True when the question needs the LLM to reason (compare / alternative /
    compound / math / size), not a single-part dump."""
    if _REASON.search(q) or _SIZE.search(q):
        return True
    return len(_mentioned_skus(q)) >= 2   # "X and Y" comparisons


# "when's it back", "restock", "out of stock", "eta", "lead time"...
_RESTOCK = re.compile(
    r"\b(back in stock|restock|re-stock|when.*(in stock|available|back|"
    r"get more|come in|ship)|eta|lead time|out of stock|available again|"
    r"in stock\??$|when will .* (be|come)|do you have .* in stock)\b", re.I)


def _sku_record(sku):
    return B._sku_index().get(sku.upper())


def _log_oos_demand(sku, question, had_eta):
    """Every restock ask on an out-of-stock item -> a reorder signal for Hazem."""
    try:
        import time as _t
        from studio import paths as _p
        with open(_p.kb("oos_demand.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"sku": sku, "q": question, "had_eta": had_eta,
                                 "ts": int(_t.time())}, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _restock_answer(question):
    """Handle 'when is X back in stock'. Returns a result dict, or None to let
    the normal pipeline handle it. If in stock -> say so. If OOS with a known
    restock date -> give it. If OOS with NO date -> mark for human escalation
    (server texts Hazem) and log the demand."""
    skus = _mentioned_skus(question)
    if not skus:
        return None                       # no specific part -> normal retrieval
    rec = _sku_record(skus[0])
    if not rec:
        return None
    sku = rec["sku"]
    inv = rec.get("inventory_level") or 0
    if inv > 0:
        return {"answer": "SKU %s (%s) is in stock — %d available."
                % (sku, rec.get("name", ""), inv),
                "sources": [sku], "source_type": "exact"}
    avail = (rec.get("availability_description") or "").strip()
    _log_oos_demand(sku, question, bool(avail))
    if avail:
        return {"answer": "SKU %s (%s) is currently out of stock. %s. You can "
                "place the order now to hold your spot in line — want the link?"
                % (sku, rec.get("name", ""), avail),
                "sources": [sku], "source_type": "exact"}
    # out of stock AND no restock date on file -> only Hazem knows the ETA
    return {"answer": "SKU %s (%s) is out of stock and I don't have a restock "
            "date on file." % (sku, rec.get("name", "")),
            "sources": [sku], "source_type": "restock_no_eta"}


_COUNT_Q = re.compile(r"\b(how many|number of|count of|how much do you (have|carry|stock))\b", re.I)
_LIST_Q = re.compile(r"\b(list|what|which|show me|do you (have|carry|sell)|options?|all your|kinds?|types?|carry|have)\b", re.I)
_CHEAP_Q = re.compile(r"\b(cheapest|least expensive|lowest price|most affordable)\b", re.I)
_DEAR_Q = re.compile(r"\b(most expensive|priciest|highest price|top of the line)\b", re.I)
# physical-size superlatives - ranked by the size in the product NAME (e.g. a
# visor's drop, a mud flap's WxH), never the Fishbowl box dimensions
_BIG_Q = re.compile(r"\b(biggest|largest|widest|tallest|longest|deepest|greatest)\b", re.I)
_SMALL_Q = re.compile(r"\b(smallest|shortest|narrowest|thinnest)\b", re.I)


def _parse_size(name):
    """Primary size in inches from a product name. Uses the LARGEST inch
    measurement in the name - for these products the defining size (visor drop,
    flap width) is always bigger than incidental numbers like 3/4" light holes.
    Returns a float, or None if the name states no size."""
    nums = re.findall(r'(\d+(?:\.\d+)?)\s*(?:"|”|inch|in\b)', name or "", re.I)
    return max(float(n) for n in nums) if nums else None
# modifier tokens the brain can filter a category by (finish, make, common models, year)
_MODS = ["chrome", "black", "blackout", "polished", "stainless", "amber", "red",
         "peterbilt", "kenworth", "freightliner", "volvo", "international", "mack",
         "western star", "cascadia", "century", "columbia", "prostar", "lonestar",
         "379", "389", "388", "567", "579", "t680", "t880", "w900", "t660", "t800",
         "vnl", "driver", "passenger", "led", "heated", "sequential"]


def _category_answer(q, logged_in):
    """Authoritative category questions - count / list / cheapest / most-expensive -
    answered from NTP's REAL BigCommerce category, not keyword guessing. This is
    what makes the brain OWN the catalogue. Returns a result dict or None."""
    from studio import catalog
    res = catalog.resolve(q)
    if not res:
        return None
    name, skus = res
    idx = B._sku_index()
    recs = [idx[s.upper()] for s in skus if s.upper() in idx]
    if not recs:
        return None

    # optional modifier filter (finish/make/model/side) - "chrome visors for a 379".
    # Skip any modifier already baked into the category name ("led" in "LED Lighting").
    ql = q.lower()
    nl = name.lower()
    mods = [m for m in _MODS if re.search(r"\b" + re.escape(m) + r"\b", ql) and m not in nl]
    if mods:
        def hay(r):
            return (r.get("name", "") + " " + (r.get("description") or "")).lower()
        recs = [r for r in recs if all(m in hay(r) for m in mods)]
    label = (" ".join(mods) + " " + name).strip() if mods else name

    is_count = bool(_COUNT_Q.search(q))
    is_cheap = bool(_CHEAP_Q.search(q))
    is_dear = bool(_DEAR_Q.search(q))
    is_big = bool(_BIG_Q.search(q))
    is_small = bool(_SMALL_Q.search(q))
    is_list = bool(_LIST_Q.search(q)) and not (is_count or is_cheap or is_dear
                                               or is_big or is_small)
    if not (is_count or is_cheap or is_dear or is_big or is_small or is_list):
        return None      # a specific question about the category - let retrieval handle it

    if not recs:
        # The modifier filter (e.g. a truck make/model like "peterbilt 379")
        # matched nothing BY NAME. That does NOT mean we don't carry it - air
        # springs, for one, are named by part number, not truck. For a list /
        # fitment question, fall through to retrieval + the taught air-spring
        # expertise instead of dead-ending. Only a pure count keeps a "0" answer.
        if is_list or mods:
            return None
        return {"answer": "I don't see any %s in the NTP catalogue." % label,
                "sources": [], "source_type": "category"}

    # biggest/smallest by the size stated in the product name (visor drop, etc.).
    # Answer the size directly, then pivot to the dealer's truck to find the fit.
    if is_big or is_small:
        one = (label[:-1] if label.endswith("s") and not label.endswith("ss")
               else label).lower()
        sized = [(_parse_size(r.get("name", "")), r) for r in recs]
        sized = [(sz, r) for sz, r in sized if sz is not None]
        if not sized:
            return {"answer": "Size isn't listed for our %ss, so I can't rank them "
                    "by size. What truck are you running? Tell me and I'll pull the "
                    "right %s for it." % (one, one),
                    "sources": [r["sku"] for r in recs[:6]], "source_type": "category"}
        sized.sort(key=lambda x: x[0], reverse=is_big)
        sz, r = sized[0]
        word = "widest" if is_big else "smallest"
        makes = ("peterbilt", "kenworth", "freightliner", "volvo",
                 "international", "mack", "western star")
        truck_given = any(m in mods for m in makes)
        tail = ("Want me to confirm it fits your exact model and year?"
                if truck_given else
                "What truck are you running? Tell me and I'll check which %s "
                "that size fits it." % one)
        return {"answer": "The %s %s we carry is %g\" (SKU %s: %s). %s"
                % (word, one, sz, r["sku"], r["name"], tail),
                "sources": [r["sku"]], "source_type": "category"}

    if is_count:
        return {"answer": "NTP carries %d %s." % (len(recs), label),
                "sources": [r["sku"] for r in recs[:6]], "source_type": "category"}

    if is_cheap or is_dear:
        priced = [r for r in recs if r.get("price")]
        if not priced:
            return {"answer": "There are %d %s, but none have pricing listed - contact NTP."
                    % (len(recs), label), "sources": [r["sku"] for r in recs[:6]],
                    "source_type": "category"}
        # exclude accessories so "cheapest headlight" is a headlight, not a bezel -
        # but keep words that ARE the product here (tool BOX, seat COVER, viSOR)
        from studio import product_type as PT
        own = set(re.findall(r"[a-z]+", nl))
        acc = [w for w in PT.ACCESSORY if not any(w in ow or ow in w for ow in own)]
        units = [r for r in priced if not any(a in r.get("name", "").lower() for a in acc)]
        pool = units if units else priced
        pool.sort(key=lambda r: float(r["price"]), reverse=is_dear)
        r = pool[0]
        word = "most expensive" if is_dear else "cheapest"
        price = ("$%.2f" % float(r["price"])) if _pricing_visible(logged_in) else "[log in for pricing]"
        return {"answer": "The %s %s is SKU %s: %s at %s (%d in stock). %d %s total, %d priced."
                % (word, name, r["sku"], r["name"], price, r.get("inventory_level") or 0,
                   len(recs), label, len(priced)),
                "sources": [r["sku"]], "source_type": "category"}

    # list intent - show up to 12, note the total
    shown = recs[:12]
    lines = ["NTP carries %d %s%s:" % (len(recs), label,
             " (showing first 12)" if len(recs) > 12 else "")]
    for r in shown:
        price = ("$%.2f" % float(r["price"])) if (r.get("price") and _pricing_visible(logged_in)) \
                else ("[log in for pricing]" if r.get("price") else "call for pricing")
        lines.append("- SKU %s: %s (%s, %s in stock)"
                     % (r["sku"], r["name"], price, r.get("inventory_level") or 0))
    return {"answer": "\n".join(lines), "sources": [r["sku"] for r in shown],
            "source_type": "category"}


def _answer_impl(question, logged_in=False, tier=None, history=None, auth=None):
    """Return {answer, sources[], source_type}. `sources` are the SKUs used, so
    the UI can show clickable product cards. `history` = prior turns for memory."""
    q = question.strip()
    if not q:
        return {"answer": "What can I help you find?", "sources": [], "source_type": "empty"}

    # Dealer account intents (order status / tracking / history / reorder). These
    # are checked first and are strictly scoped to the signed-in dealer's own
    # data via the server-verified customer_id. Returns None for non-account Qs.
    try:
        from studio import account
        acct = account.handle(q, auth)
        if acct:
            return acct
    except Exception:
        pass  # account features must never break the core parts brain

    # Bulk list paste: a dealer drops several part numbers at once -> resolve
    # them all and build one cart. Only fires on a genuine multi-part list.
    try:
        from studio import bulk
        bq = bulk.handle(q, logged_in=logged_in)
        if bq:
            return bq
    except Exception:
        pass

    # Dealer acquisition: an ANONYMOUS visitor asking how to sign up / become a
    # dealer / find one -> route them to the right page and capture the lead to
    # Hazem's phone. Logged-in dealers skip this (they already have an account).
    if not logged_in:
        try:
            from studio import signup
            su = signup.handle(q, history)
            if su:
                return su
        except Exception:
            pass

    # Restock / "when's it back in stock" - answer with NTP's restock date if we
    # have it; escalate to Hazem's phone only when there's no ETA on file.
    if _RESTOCK.search(q):
        r = _restock_answer(q)
        if r:
            if not _pricing_visible(logged_in):
                r["answer"] = _mask_prices(r["answer"])
            return r

    # A follow-up that refers back ("that same truck", "does it also...") needs
    # the conversation - never let a deterministic dump answer it out of context.
    contextual = bool(history) and bool(_CONTEXTUAL.search(q))

    # Reasoning questions (compare / alternative / compound / math) must NOT be
    # hijacked by the instant single-part lookup - they need the LLM to reason
    # over the facts. Only simple lookups ("price of X", "is X in stock") take
    # the deterministic dump path.
    reasoning = _wants_reasoning(q) or contextual

    # 1. deterministic paths - exact facts, no LLM, no hallucination
    if not reasoning:
        direct = B.direct_sku_answer(q)
        if direct:
            out = direct if _pricing_visible(logged_in) else _mask_prices(direct)
            return {"answer": out, "sources": _skus_in(out), "source_type": "exact"}

    # air-spring cross-reference: dealer types an old Firestone/Goodyear/OEM
    # number -> exact NTP equivalent, instant. This is the fast+accurate path.
    from studio import air_springs
    xref = air_springs.lookup(q)
    if xref and not reasoning:
        lines = ["Cross-reference match:"]
        web_used = False
        for sku, r, matched, src in xref[:5]:
            price = ("$%.2f" % float(r["price"])) if r.get("price") else "call for pricing"
            if not _pricing_visible(logged_in):
                price = "[log in for pricing]"
            tag = "  [web cross-ref - please verify]" if src == "web" else ""
            if src == "web":
                web_used = True
            lines.append("- SKU %s: %s  (%s, inventory %s)%s"
                         % (sku, r["name"], price, r.get("inventory"), tag))
        if web_used:
            lines.append("\nNote: a match came from an outside cross-reference, "
                         "not NTP's own data - please confirm the number stamped "
                         "on your old part before ordering.")
        return {"answer": "\n".join(lines),
                "sources": [s for s, _, _, _ in xref[:5]], "source_type": "xref"}
    # authoritative category questions (count / list / cheapest) answered from
    # NTP's REAL BC category tree - the brain OWNS the catalogue here
    if not reasoning:
        cat = _category_answer(q, logged_in)
        if cat:
            return cat

    # superlative/count - but not for math/compound questions (those need the LLM)
    struct = None if reasoning else B.structured_answer(q)
    if struct:
        out = struct if _pricing_visible(logged_in) else _mask_prices(struct)
        return {"answer": out, "sources": _skus_in(out), "source_type": "computed"}

    # 2. hybrid retrieval -> catalogue facts
    list_intent = bool(re.search(
        r"\b(what|which|recommend|options?|do you (have|carry|sell)|"
        r"dress up|accessor|show me|list|kinds?|types?)\b", q, re.I))
    # For a follow-up ("that same truck"), search using the PRIOR question too,
    # so "cabin air spring for that truck" still finds the Peterbilt parts. A
    # short disambiguation reply ("2015", "driver side", "the T680") is ALSO a
    # follow-up - without this it loses the thread and retrieves garbage.
    disambig = bool(history) and (
        bool(re.search(r"\b(19|20)\d{2}\b", q))
        or bool(re.search(r"\b(driver|passenger|left|right|front|rear|steer|"
                          r"drive axle|trailer|cab|engine|halogen|led|old(er)?|"
                          r"new(er)?|yes|no|it'?s|that one|the \w+)\b", q, re.I))
        or len(q.split()) <= 3)
    search_q = q
    if (contextual or disambig) and history:
        prev = " ".join(t.get("q", "") for t in history[-2:])
        search_q = prev + " " + q
    hits = _index().search(search_q, top=14 if list_intent else 6)

    # force-include any SKU the customer named + any air-spring cross-ref match,
    # so a comparison/alternative/compound question has the exact parts on hand
    forced = list(_mentioned_skus(q))
    if xref:
        forced += [s for s, _, _, _ in xref[:5]]
    # GUIDED FITMENT: carry forward the exact parts named earlier in the chat, so
    # a reply like "it's a 2015" still resolves against the SAME candidates the
    # dealer is choosing between (rather than re-searching from scratch).
    if history:
        for t in history[-2:]:
            forced += _mentioned_skus(t.get("a", "") or "")
    have = {d["sku"].upper() for d, _ in hits}
    for sku in forced:
        if sku.upper() not in have:
            doc = _doc_by_sku(sku)
            if doc:
                hits.append((doc, 0.0))
                have.add(sku.upper())

    if not hits:
        # No catalogue match - but if Hazem has TAUGHT us this (an expert note, or
        # a past chat question he answered from his phone), answer from that
        # instead of giving up. This is the compounding-memory loop: once he
        # answers a gap, the brain owns it and never escalates it again.
        from studio import expert, verify
        eb = expert.context_block(q)
        if eb:
            reply = _llm(AGENT_SYSTEM, _build_messages(
                history, "%s\n\nCUSTOMER QUESTION: %s" % (eb, q)))
            reply = (reply or "").strip()
            if reply:
                allowed = verify._longest_skus_in(eb)   # only SKUs Hazem stated
                ok, _ = verify.check(reply, allowed_skus=allowed)
                if ok:
                    if not _pricing_visible(logged_in):
                        reply = _mask_prices(reply)
                    return {"answer": reply, "sources": [],
                            "source_type": "expert"}
        return {"answer": "I couldn't find that in the NTP catalogue. Want me to "
                "connect you with an NTP rep?", "sources": [], "source_type": "none"}

    facts = "\n\n".join("- %s" % d["text"] for d, _ in hits)
    if not _pricing_visible(logged_in):
        facts = _mask_prices(facts) + ("\n\nNOTE: this customer is not logged in - "
                                       "do not state prices; tell them to log in.")

    retrieved_skus = [d["sku"] for d, _ in hits]
    # inject Hazem's expert knowledge (suffix decoders, fitment gotchas) so the
    # answer reflects NTP expertise, not just catalogue rows
    from studio import expert
    eb = expert.context_block(q)
    prefix = (eb + "\n\n") if eb else ""
    user = "%sCATALOGUE FACTS:\n%s\n\nCUSTOMER QUESTION: %s" % (prefix, facts, q)
    reply = _llm(AGENT_SYSTEM, _build_messages(history, user))
    if not _pricing_visible(logged_in):
        reply = _mask_prices(reply)
    reply = reply.strip()

    # SAFETY NET: verify every SKU/price the model stated against real data.
    # A hallucinated part number or wrong price must never reach a customer.
    from studio import verify
    ok, problems = verify.check(reply, allowed_skus=retrieved_skus)
    if not ok:
        return {
            "answer": "Let me connect you with an NTP rep to confirm the exact "
                      "part and pricing for that - I want to make sure you get "
                      "the right one.",
            "sources": [s for s in retrieved_skus[:6]],
            "source_type": "blocked",
            "verify_problems": problems,   # logged, not shown to customer
        }
    return {"answer": reply, "sources": retrieved_skus[:6],
            "source_type": "retrieved"}


def _skus_in(text):
    idx = B._sku_index()
    found = []
    for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-/]{2,}", text):
        if t.upper() in idx and t.upper() not in [f.upper() for f in found]:
            found.append(t)
    return found[:6]


if __name__ == "__main__":
    ql = " ".join(sys.argv[1:]) or "what coolant reservoir fits a kenworth t680"
    import time
    t0 = time.time()
    r = answer(ql, logged_in=True)
    print("\nQ: %s" % ql)
    print("A: %s" % r["answer"])
    print("sources: %s | %s | %.1fs" % (r["sources"], r["source_type"], time.time() - t0))
