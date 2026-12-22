"""Shared BigCommerce API layer for the NTP brain.

Built for scale. Thousands of dealers a day must NOT translate into thousands
of BigCommerce API calls, and a BC hiccup must never take down chat:

  * TTL cache  - every GET is fronted by an in-process cache, so repeat
                 lookups (the same dealer refreshing "where's my order") are free.
  * Rate guard - we read BC's X-Rate-Limit headers and pre-emptively pause when
                 the window is nearly spent; 429s back off and retry.
  * Retries    - transient 5xx/network errors retry with backoff.
  * Degrades   - any unrecoverable error returns None/[] (never raises), so the
                 caller can fall back to a graceful "try again in a moment."

Sync on purpose: this is called from the server's thread-pool executor, so
blocking here never blocks the aiohttp event loop.

Security: order reads are ALWAYS filtered by a server-verified customer_id
(from the BigCommerce customer JWT). A dealer can only ever see their own data.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

_STORE = os.environ.get("BC_STORE_HASH", "")
_TOKEN = os.environ.get("BC_ACCESS_TOKEN", "")
_BASE = "https://api.bigcommerce.com/stores/%s" % _STORE


def configured():
    return bool(_STORE and _TOKEN)


# --------------------------------------------------------------------------
# thread-safe TTL cache
# --------------------------------------------------------------------------
class _TTLCache:
    def __init__(self, maxsize=4000):
        self._d = {}                 # key -> (expires_at, value)
        self._lock = threading.Lock()
        self._max = maxsize

    def get(self, key):
        now = time.time()
        with self._lock:
            v = self._d.get(key)
            if not v:
                return None
            exp, val = v
            if exp < now:
                self._d.pop(key, None)
                return None
            return val

    def put(self, key, val, ttl):
        with self._lock:
            if len(self._d) >= self._max:
                # evict the ~10% closest to expiry
                doomed = sorted(self._d, key=lambda k: self._d[k][0])[:self._max // 10]
                for k in doomed:
                    self._d.pop(k, None)
            self._d[key] = (time.time() + ttl, val)

    def invalidate(self, prefix):
        with self._lock:
            for k in [k for k in self._d if k.startswith(prefix)]:
                self._d.pop(k, None)


_cache = _TTLCache()

# --------------------------------------------------------------------------
# rate-limit guard
# --------------------------------------------------------------------------
_rl_lock = threading.Lock()
_rl_resume = 0.0        # epoch time until which callers should pause


def _pause_until(epoch):
    global _rl_resume
    with _rl_lock:
        if epoch > _rl_resume:
            _rl_resume = epoch


def _throttle():
    with _rl_lock:
        wait = _rl_resume - time.time()
    if wait > 0:
        time.sleep(min(wait, 5))


def _note_headers(hdrs):
    """If BC says the window is nearly spent, pre-emptively slow every caller."""
    try:
        remain = int(hdrs.get("X-Rate-Limit-Requests-Left", "999"))
        reset_ms = int(hdrs.get("X-Rate-Limit-Time-Reset-Ms", "0"))
    except (TypeError, ValueError):
        return
    if remain <= 2 and reset_ms:
        _pause_until(time.time() + reset_ms / 1000.0)


# --------------------------------------------------------------------------
# core request
# --------------------------------------------------------------------------
def _req(method, path, params=None, body=None, ttl=0, tries=3):
    """One BC API call. GET responses are cached for `ttl` seconds.
    Returns parsed JSON, or None on any unrecoverable failure."""
    if not configured():
        return None
    url = _BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)

    ckey = None
    if method == "GET" and ttl:
        ckey = url
        hit = _cache.get(ckey)
        if hit is not None:
            return hit

    data = json.dumps(body).encode() if body is not None else None
    headers = {"X-Auth-Token": _TOKEN, "Accept": "application/json",
               "Content-Type": "application/json"}

    for attempt in range(tries):
        _throttle()
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                _note_headers(r.headers)
                raw = r.read()
                val = json.loads(raw) if raw else None      # 204 -> None
                if ckey:
                    _cache.put(ckey, val, ttl)
                return val
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    reset_ms = int(e.headers.get("X-Rate-Limit-Time-Reset-Ms", "1000"))
                except (TypeError, ValueError):
                    reset_ms = 1000
                _pause_until(time.time() + reset_ms / 1000.0)
                time.sleep(min(reset_ms / 1000.0, 5))
                continue
            if 500 <= e.code < 600:
                time.sleep(0.4 * (attempt + 1))
                continue
            return None      # 4xx other than 429: not retryable (e.g. 404)
        except Exception:
            time.sleep(0.4 * (attempt + 1))
            continue
    return None


# --------------------------------------------------------------------------
# Orders  (v2 API)  - every read scoped to a verified customer_id
# --------------------------------------------------------------------------
def orders_for_customer(customer_id, limit=25):
    """Most-recent orders for ONE dealer. Empty list if none / not configured.
    Cached 60s: order status changes, but not second-to-second."""
    if not customer_id:
        return []
    res = _req("GET", "/v2/orders",
               params={"customer_id": int(customer_id),
                       "sort": "date_created:desc", "limit": int(limit)},
               ttl=60)
    return res or []


def order(order_id):
    """A single order header. Cached 45s."""
    return _req("GET", "/v2/orders/%s" % int(order_id), ttl=45)


def order_belongs_to(order_id, customer_id):
    """SECURITY gate: True only if this order is owned by this customer.
    Used before revealing any order a dealer names by number."""
    if not customer_id:
        return False
    o = order(order_id)
    try:
        return bool(o) and int(o.get("customer_id") or 0) == int(customer_id)
    except (TypeError, ValueError):
        return False


def order_products(order_id):
    """Line items on an order. Cached 5min (immutable once placed)."""
    return _req("GET", "/v2/orders/%s/products" % int(order_id), ttl=300) or []


def order_shipments(order_id):
    """Shipments + tracking for an order. Cached 60s (tracking can update)."""
    return _req("GET", "/v2/orders/%s/shipments" % int(order_id), ttl=60) or []


# --------------------------------------------------------------------------
# Catalog  (v3 API)  - used by bulk quote to resolve pasted part numbers
# --------------------------------------------------------------------------
def product_by_sku(sku):
    """Look up a live product by exact SKU. Cached 10min. None if not found."""
    if not sku:
        return None
    res = _req("GET", "/v3/catalog/products",
               params={"sku": sku, "include": "variants",
                       "limit": 1, "include_fields": "id,name,sku,price,inventory_level"},
               ttl=600)
    data = (res or {}).get("data") if isinstance(res, dict) else None
    return data[0] if data else None
