"""Bulk quote / list paste: a dealer drops in a list of part numbers and the
brain resolves every one at once and builds a single cart - matching how B2B
buyers actually order (off a list, not one part at a time).

Resolution order per token, fastest first:
  1. exact NTP SKU (local in-memory index)  -> instant
  2. air-spring / OEM cross-reference        -> instant
  3. live BigCommerce SKU lookup             -> catches brand-new SKUs

Returns None unless the message really looks like a multi-part list, so it
never hijacks an ordinary one-part question.
"""
import re

from studio import ntp_brain as B

# a part-number-ish token: has a digit, >=4 chars, letters/digits/dashes/dots
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-/]{3,}")
_HAS_DIGIT = re.compile(r"\d")
_CUE = re.compile(
    r"\b(quote|bulk|these|this list|add (all |these)|need (all )?these|"
    r"cart|order all|part numbers|list of parts)\b", re.I)

# words that look tokeny but aren't part numbers - keep them out of the parse
_STOP = {"about", "would", "could", "there", "their", "truck", "trucks", "parts",
         "price", "prices", "stock", "these", "those", "order", "orders", "quote",
         "please", "need", "want", "have", "with", "each", "cart", "list", "much"}


def _candidates(text):
    seen, out = set(), []
    for m in _TOKEN.finditer(text):
        tok = m.group(0).strip(".-/")
        low = tok.lower()
        if low in _STOP or not _HAS_DIGIT.search(tok):
            continue
        key = tok.upper()
        if key in seen:
            continue
        seen.add(key)
        out.append(tok)
    return out


def looks_like_list(text):
    """True when the message is plausibly a multi-part list."""
    cands = _candidates(text)
    if len(cands) >= 3:
        return cands
    if len(cands) >= 2 and _CUE.search(text):
        return cands
    return None


def _resolve(tok):
    """Return (sku, rec) if we can identify this token, else (None, None).
    rec carries id/name/price/inventory for cart + display."""
    idx = B._sku_index()
    rec = idx.get(tok.upper())
    if rec and rec.get("id"):
        return tok.upper(), rec
    # cross-reference (old OEM / Firestone / Goodyear numbers -> NTP sku)
    try:
        from studio import air_springs
        xref = air_springs.lookup(tok)
        if xref:
            sku = xref[0][0]
            rec2 = idx.get(sku.upper())
            if rec2 and rec2.get("id"):
                return sku.upper(), rec2
    except Exception:
        pass
    # live BC lookup - catches SKUs newer than the local snapshot
    try:
        from studio import bc_api, links
        p = bc_api.product_by_sku(tok)
        if p and p.get("id"):
            return (p.get("sku") or tok).upper(), {
                "id": p.get("id"), "name": p.get("name"),
                "price": p.get("price"), "inventory": p.get("inventory_level"),
                "url": links.url((p.get("sku") or tok))}
    except Exception:
        pass
    return None, None


def handle(question, logged_in=False):
    cands = looks_like_list(question)
    if not cands:
        return None
    from studio import links

    matched, missing = [], []
    for tok in cands[:40]:            # cap: no runaway lists
        sku, rec = _resolve(tok)
        if sku:
            matched.append((tok, sku, rec))
        else:
            missing.append(tok)

    if not matched:
        return None    # nothing resolved - let the normal brain try

    lines = ["Here's your list - I found %d of %d:" % (len(matched), len(cands)), ""]
    skus, cart = [], {}
    for tok, sku, rec in matched:
        price = rec.get("price")
        if not logged_in:
            pstr = "[log in for pricing]"
        elif price:
            try:
                pstr = "$%,.2f" % float(price)
            except (TypeError, ValueError):
                pstr = "pricing not listed - contact NTP"
        else:
            pstr = "pricing not listed - contact NTP"
        inv = rec.get("inventory_level")
        if inv is None:
            inv = rec.get("inventory")          # BC live-lookup fallback shape
        invs = ("%s in stock" % inv) if (inv or 0) else "out of stock"
        shown = ("%s -> %s" % (tok, sku)) if tok.upper() != sku else sku
        lines.append("  - %s  (%s, %s)" % (shown, pstr, invs))
        skus.append(sku)
        cart[sku] = {"id": rec.get("id"), "url": rec.get("url") or links.url(sku)}

    if missing:
        lines.append("")
        lines.append("Couldn't match: %s" % ", ".join(missing[:15]))
        lines.append("Send those again with a little more of the number, or ask me "
                     "to cross-reference one and I'll dig in.")

    lines.append("")
    lines.append("Tap any part below to add it to your cart.")
    res = {"answer": "\n".join(lines), "sources": skus, "source_type": "bulk_quote"}
    lk = links.links_for(skus)
    if lk:
        res["links"] = lk
    if cart:
        res["cart"] = cart
    return res
