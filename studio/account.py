"""Dealer account capabilities for the NTP brain: order status & tracking,
order history, and one-tap reorder.

Every function here is gated on a SERVER-VERIFIED customer_id (from the
BigCommerce customer JWT the store hands us). If we don't have one, we ask the
dealer to log in - we NEVER guess, and a dealer can only ever see their own
orders. Order lookups by number are ownership-checked before anything is shown.

`handle(question, auth)` returns a result dict {answer, sources, source_type,
links?, cart?} when the question is an account/order intent, else None so the
normal parts brain takes over.
"""
import re
from email.utils import parsedate_to_datetime

from studio import bc_api

# ---- intent detection -----------------------------------------------------
# Deliberately tight: these must NOT fire on ordinary parts questions like
# "where is the cheapest visor" - every branch is anchored to an order/shipment.
_STATUS = re.compile(
    r"\b(tracking|track my|"
    r"status of (my |this |the )?(order|shipment)|"
    r"where('?s| is| are)?\s+(my|the|this)\s+"
    r"(order|orders|parts|stuff|shipment|package|delivery|freight)|"
    r"(order|shipment|package|parts|it).{0,18}(shipped|ship yet|arrived|"
    r"delivered|on its way|out for delivery)|"
    r"when.{0,18}(will|does).{0,12}(arrive|deliver|ship out|get here)|"
    r"has .{0,18}shipped|shipped yet)\b", re.I)
_HISTORY = re.compile(
    r"\b(my orders|order history|past orders|recent orders|order i placed|"
    r"what (have i|did i) (order|buy|purchase)|orders i('| ha)ve|"
    r"my (recent |last )?(purchase|order)s?)\b", re.I)
_REORDER = re.compile(
    r"\b(re-?order|order (it|that|them) again|buy (it|that|them) again|"
    r"same as (last time|before)|repeat (my |the )?(last |previous )?order)\b", re.I)
# an explicit order number the dealer names ("order 1378", "PO #1378", "#1378")
_ORDER_NUM = re.compile(r"\b(?:order|po|invoice|#)\s*#?\s*(\d{2,8})\b", re.I)

# a generic order/account cue - so we can catch "log in for orders" for anon users
_ANY_ORDER_CUE = re.compile(
    r"\b(order|orders|tracking|shipment|shipped|reorder|invoice|my purchase)\b", re.I)


def _fmt_date(s):
    try:
        return parsedate_to_datetime(s).strftime("%b %-d, %Y")
    except Exception:
        try:
            # Windows/py builds without %-d
            return parsedate_to_datetime(s).strftime("%b %d, %Y")
        except Exception:
            return (s or "").split(" +")[0]


def _money(v):
    try:
        return "$%,.2f" % float(v)
    except (TypeError, ValueError):
        return None


# common carrier tracking URLs (truck parts often ship LTL freight, which has no
# universal link - we show carrier + number and link the ones we can)
_CARRIER_URL = {
    "ups": "https://www.ups.com/track?tracknum=%s",
    "fedex": "https://www.fedex.com/fedextrack/?trknbr=%s",
    "usps": "https://tools.usps.com/go/TrackConfirmAction?tLabels=%s",
}


def _tracking_link(provider, num):
    if not num:
        return None
    p = (provider or "").lower()
    for key, tmpl in _CARRIER_URL.items():
        if key in p:
            return tmpl % num
    return None


def _status_hint(status):
    """A short, honest, dealer-respectful gloss. 'Awaiting Payment' is a NORMAL
    PO step here - never framed as a problem."""
    s = (status or "").lower()
    if "awaiting payment" in s:
        return "on account - normal PO step, nothing needed from you here"
    if "awaiting fulfillment" in s:
        return "paid and being pulled/packed"
    if "awaiting shipment" in s:
        return "packed, waiting on the carrier"
    if "partially shipped" in s:
        return "some lines have shipped - tracking below"
    if "shipped" in s:
        return "on the way - tracking below"
    if "completed" in s:
        return "complete"
    if "cancelled" in s:
        return "cancelled"
    if "refunded" in s:
        return "refunded"
    return None


def _order_line(o, with_hint=True):
    parts = ["Order #%s" % o.get("id"), _fmt_date(o.get("date_created"))]
    total = _money(o.get("total_inc_tax"))
    if total:
        parts.append(total)
    parts.append(o.get("status") or "")
    line = "  -  ".join([p for p in parts if p])
    if with_hint:
        h = _status_hint(o.get("status"))
        if h:
            line += "\n   (%s)" % h
    return line


def _shipment_lines(order_id):
    out = []
    for s in bc_api.order_shipments(order_id):
        num = s.get("tracking_number")
        carrier = s.get("shipping_provider") or s.get("shipping_method") or "carrier"
        if not num:
            continue
        link = _tracking_link(s.get("shipping_provider"), num)
        if link:
            out.append("   Tracking (%s): %s  ->  %s" % (carrier, num, link))
        else:
            out.append("   Tracking (%s): %s" % (carrier, num))
    return out


def _cart_from_products(prods):
    """Build the widget's cart payload {sku: {id, url}} + SKU list from order
    line items, so reorder shows one-tap add-to-cart buttons."""
    from studio import links
    skus, cart = [], {}
    for p in prods:
        sku = p.get("sku")
        pid = p.get("product_id")
        if not sku or not pid:
            continue
        skus.append(sku)
        cart[sku] = {"id": pid, "url": None}
    lk = links.links_for(skus) if skus else {}
    for sku in cart:
        cart[sku]["url"] = lk.get(sku)
    return skus, cart, lk


def _need_login(kind="orders"):
    return {
        "answer": ("To pull up your %s I need you signed in to your NTP dealer "
                   "account - log in on the site and ask me again, and I'll have "
                   "them right here." % kind),
        "sources": [], "source_type": "auth_required"}


# ---- public entry ---------------------------------------------------------
def handle(question, auth):
    """auth = {'customer_id': int, ...} from the verified JWT, or None/anon."""
    q = question.strip()
    cid = (auth or {}).get("customer_id")

    is_status = bool(_STATUS.search(q))
    is_history = bool(_HISTORY.search(q))
    is_reorder = bool(_REORDER.search(q))
    onum = _ORDER_NUM.search(q)

    # an explicit order number + a tracking/status cue is a status intent even if
    # the verbs above didn't match ("1378 shipped?" / "info on order 1378")
    if onum and _ANY_ORDER_CUE.search(q):
        is_status = True

    if not (is_status or is_history or is_reorder):
        return None    # not an account question

    if not bc_api.configured():
        return None    # infra not available -> let normal brain answer

    if not cid:
        kind = "order history" if is_history else "orders"
        return _need_login(kind)

    # ---- reorder ----------------------------------------------------------
    if is_reorder:
        return _do_reorder(cid, onum)

    # ---- explicit order number (status of a specific order) --------------
    if onum:
        return _do_specific_order(cid, int(onum.group(1)))

    # ---- status wins over history when both match ("where is my order") ---
    if is_status:
        return _do_latest_status(cid)

    # ---- history ("my orders", "order history", "what did I buy") ---------
    if is_history:
        return _do_history(cid)

    return _do_latest_status(cid)


def _do_specific_order(cid, order_id):
    # SECURITY: only reveal if this order belongs to the signed-in dealer
    if not bc_api.order_belongs_to(order_id, cid):
        return {"answer": ("I can't find order #%s on your account. Double-check "
                           "the number, or ask me for 'my recent orders' and I'll "
                           "list them." % order_id),
                "sources": [], "source_type": "not_found"}
    o = bc_api.order(order_id)
    lines = ["Here's order #%s:" % order_id, "", _order_line(o)]
    ship = _shipment_lines(order_id)
    if ship:
        lines += [""] + ship
    prods = bc_api.order_products(order_id)
    if prods:
        lines.append("")
        lines.append("On this order:")
        for p in prods[:12]:
            lines.append("  - %s x%s  (%s)" % (p.get("sku"), p.get("quantity"),
                         (p.get("name") or "")[:46]))
    skus, cart, lk = _cart_from_products(prods)
    res = {"answer": "\n".join(lines), "sources": skus, "source_type": "order_status"}
    if lk:
        res["links"] = lk
    if cart:
        res["cart"] = cart
    return res


def _do_latest_status(cid):
    orders = bc_api.orders_for_customer(cid, limit=1)
    if not orders:
        return {"answer": ("I don't see any orders on your account yet. When you "
                           "place one it'll show up here and I can track it for you."),
                "sources": [], "source_type": "order_status"}
    o = orders[0]
    lines = ["Your most recent order:", "", _order_line(o)]
    ship = _shipment_lines(o.get("id"))
    if ship:
        lines += [""] + ship
    lines += ["", "Want the full list? Just ask for 'my recent orders'."]
    return {"answer": "\n".join(lines), "sources": [], "source_type": "order_status"}


def _do_history(cid):
    orders = bc_api.orders_for_customer(cid, limit=8)
    if not orders:
        return {"answer": ("No orders on your account yet - once you place one, "
                           "ask me any time and I'll track it."),
                "sources": [], "source_type": "order_history"}
    lines = ["Your recent orders:", ""]
    for o in orders:
        lines.append(_order_line(o, with_hint=False))
    lines += ["", "Say 'track order #<number>' for details, or 'reorder my last "
              "order' and I'll set it right back up."]
    return {"answer": "\n".join(lines), "sources": [], "source_type": "order_history"}


def _do_reorder(cid, onum):
    # reorder a specific named order, else the most recent
    if onum:
        oid = int(onum.group(1))
        if not bc_api.order_belongs_to(oid, cid):
            return {"answer": ("I can't find order #%s on your account to reorder. "
                               "Ask for 'my recent orders' and I'll list them." % oid),
                    "sources": [], "source_type": "not_found"}
    else:
        orders = bc_api.orders_for_customer(cid, limit=1)
        if not orders:
            return {"answer": ("You don't have a previous order for me to repeat yet."),
                    "sources": [], "source_type": "reorder"}
        oid = orders[0].get("id")

    prods = bc_api.order_products(oid)
    if not prods:
        return {"answer": ("I couldn't read the line items on order #%s - open it on "
                           "the site and use Reorder there." % oid),
                "sources": [], "source_type": "reorder"}
    skus, cart, lk = _cart_from_products(prods)
    lines = ["Here's everything from order #%s - tap to add each back to your cart:"
             % oid, ""]
    for p in prods[:15]:
        lines.append("  - %s x%s  (%s)" % (p.get("sku"), p.get("quantity"),
                     (p.get("name") or "")[:46]))
    res = {"answer": "\n".join(lines), "sources": skus, "source_type": "reorder"}
    if lk:
        res["links"] = lk
    if cart:
        res["cart"] = cart
    return res
