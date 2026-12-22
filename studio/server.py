"""NTP brain web API - makes the agent callable from a webpage.

Preloads the whole brain once at startup (index + embeddings + sku table), then
serves:
  POST /chat   {question, logged_in}  -> {answer, sources, type}
  GET  /       -> the chat widget demo page
  GET  /health -> ok

CORS-open for local testing. Run:
  python -m studio.server            (from local-ai-studio dir)
This is the reference implementation we later port to Cloudflare for production.
"""
import asyncio
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from aiohttp import web

# The brain's work (retrieval + LLM call + BC order lookups) is blocking. Run it
# in a bounded thread pool so concurrent dealers are served in parallel instead
# of serializing on the aiohttp event loop - essential at scale.
_EXEC = ThreadPoolExecutor(max_workers=16, thread_name_prefix="brain")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import agent, ntp_brain as B, semantic  # noqa: E402

WIDGET = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "web", "widget.html")
EMBED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "web", "embed.js")
ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "web", "assets")

# BigCommerce app credentials - used ONLY to verify the storefront's
# current-customer JWT so dealer pricing can't be spoofed by the client.
import base64
import hashlib
import hmac

BC_CLIENT_ID = os.environ.get("BC_CLIENT_ID", "")
BC_CLIENT_SECRET = os.environ.get("BC_CLIENT_SECRET", "")


def _b64url(seg):
    seg += "=" * (-len(seg) % 4)
    return base64.urlsafe_b64decode(seg)


def verify_customer_jwt(token, now):
    """Verify a BigCommerce current-customer JWT (HS256, signed with the app
    secret). Returns {logged_in, customer_id, group_id} on success, else None.
    Fail-safe: any problem -> None -> anonymous (no pricing)."""
    if not token or not BC_CLIENT_SECRET:
        return None
    try:
        head_b64, body_b64, sig_b64 = token.split(".")
        header = json.loads(_b64url(head_b64))
        # BigCommerce current-customer JWTs are HS512 (older ones HS256) - accept both
        alg = header.get("alg")
        if alg == "HS256":
            digestmod = hashlib.sha256
        elif alg == "HS512":
            digestmod = hashlib.sha512
        else:
            return None
        signing_input = (head_b64 + "." + body_b64).encode("ascii")
        expected = hmac.new(BC_CLIENT_SECRET.encode("utf-8"),
                            signing_input, digestmod).digest()
        if not hmac.compare_digest(expected, _b64url(sig_b64)):
            return None
        claims = json.loads(_b64url(body_b64))
        # audience must be our app; token must not be expired
        aud = claims.get("aud")
        if BC_CLIENT_ID and aud != BC_CLIENT_ID:
            return None
        if claims.get("exp") and now > float(claims["exp"]) + 30:
            return None
        cust = claims.get("customer") or {}
        cid = cust.get("id")
        if not cid:
            return None
        return {"logged_in": True, "customer_id": cid,
                "group_id": cust.get("group_id")}
    except Exception:
        return None


# in production, lock CORS to the storefront; "*" for local dev
ALLOW_ORIGIN = os.environ.get("NTP_ALLOW_ORIGIN", "*")


def _cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = ALLOW_ORIGIN
    resp.headers["Access-Control-Allow-Headers"] = "content-type"
    resp.headers["Access-Control-Allow-Methods"] = "POST, GET, OPTIONS"
    return resp


# simple per-IP rate limit so a bot can't run up the Claude bill
_HITS = {}
_RL_MAX = int(os.environ.get("NTP_RATE_MAX", "30"))      # requests
_RL_WIN = 60                                              # per 60s


def _rate_ok(ip, now):
    q = _HITS.setdefault(ip, [])
    cutoff = now - _RL_WIN
    while q and q[0] < cutoff:
        q.pop(0)
    if len(q) >= _RL_MAX:
        return False
    q.append(now)
    return True


async def health(request):
    return _cors(web.json_response({"ok": True}))


async def options(request):
    return _cors(web.Response())


async def chat(request):
    t0 = time.time()
    ip = (request.headers.get("CF-Connecting-IP")
          or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
          or request.remote or "?")
    if not _rate_ok(ip, t0):
        return _cors(web.json_response(
            {"answer": "One moment — you're sending questions very fast. "
                       "Please wait a few seconds.", "sources": [], "type": "rate"},
            status=429))
    try:
        body = await request.json()
    except Exception:
        return _cors(web.json_response({"error": "bad json"}, status=400))
    q = (body.get("question") or "").strip()
    history = body.get("history") or []          # [{q,a}, ...] recent turns
    # Pricing gate: trust ONLY a server-verified BigCommerce customer JWT.
    # The client's own "logged_in" flag is intentionally ignored so pricing
    # can't be unlocked by anyone crafting a request. No JWT -> anonymous.
    auth = verify_customer_jwt(body.get("cc_jwt"), t0)
    logged_in = bool(auth)
    if not q:
        return _cors(web.json_response({"answer": "What can I help you find?",
                                        "sources": [], "type": "empty"}))
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(
        _EXEC, lambda: agent.answer(q, logged_in=logged_in, ts=int(t0),
                                    history=history, auth=auth))
    if logged_in:
        result["tier_label"] = "Dealer"
    # Human handoff: if the brain couldn't answer, ping Hazem on Telegram and
    # tell the customer an expert is on it. The widget then polls /pending.
    if result.get("source_type") in ("none", "blocked", "restock_no_eta"):
        try:
            from studio import escalate
            if escalate.enabled():
                tid = escalate.open_ticket(q, history)
                if tid:
                    result["escalated"] = True
                    result["ticket"] = tid
                    result["answer"] = ("Let me get an NTP expert on this — I've "
                                        "sent your question over and I'll post "
                                        "their answer right here in a moment. "
                                        "Feel free to keep it open.")
        except Exception:
            pass
    result["latency_ms"] = int((time.time() - t0) * 1000)
    return _cors(web.json_response(result))


# ---- funnel instrumentation -------------------------------------------------
# The widget fires these; they answer "was it seen / opened / used", which
# questions.jsonl structurally cannot. Its own rate bucket (a browsing dealer
# legitimately fires an impression per page view) so it never eats the chat
# allowance, and vice versa.
_B_HITS = {}
_B_MAX = int(os.environ.get("NTP_BEACON_MAX", "120"))     # per IP per 60s


def _beacon_rate_ok(ip, now):
    # Beacons see EVERY visitor, not just the few who ask a question, so this
    # dict accumulates unique IPs far faster than the chat one. Bound it: for an
    # analytics endpoint, dropping the window occasionally is harmless, an
    # ever-growing dict in a long-lived process is not.
    if len(_B_HITS) > 5000:
        _B_HITS.clear()
    q = _B_HITS.setdefault(ip, [])
    cutoff = now - _RL_WIN
    while q and q[0] < cutoff:
        q.pop(0)
    if len(q) >= _B_MAX:
        return False
    q.append(now)
    return True


async def beacon(request):
    """Record one funnel event. Deliberately tolerant: this must NEVER be able
    to break the storefront, so every failure path still returns 204."""
    t0 = time.time()
    ip = (request.headers.get("CF-Connecting-IP")
          or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
          or request.remote or "?")
    if _beacon_rate_ok(ip, t0):
        try:
            # sendBeacon posts text/plain (keeps it a CORS-simple request, so
            # there is no preflight to fail) - parse the body ourselves.
            body = json.loads(await request.text())
            from studio import beacon as B_
            B_.record(body.get("step"), body.get("sid"),
                      path=body.get("path", ""), ref=body.get("ref", ""),
                      dev=body.get("dev", ""), logged=body.get("logged"),
                      ts=int(t0))
        except Exception:
            pass
    return _cors(web.Response(status=204))


async def funnel(request):
    """Hazem's read-only funnel report, openable from any device:
      /funnel?k=<key>[&days=7]"""
    # Disabled unless NTP_FUNNEL_KEY is set - the funnel is business data.
    if not FUNNEL_KEY or request.query.get("k") != FUNNEL_KEY:
        return _cors(web.json_response({"error": "forbidden"}, status=403))
    try:
        days = float(request.query.get("days", "7"))
    except Exception:
        days = 7.0
    since = time.time() - days * 86400 if days > 0 else None
    try:
        from studio import beacon as B_
        rep = B_.funnel(since_ts=since)
    except Exception as e:
        return _cors(web.json_response({"error": str(e)}, status=500))
    rep["window_days"] = days
    return _cors(web.json_response(rep))


async def pending(request):
    """Widget polls this with a ticket id; returns Hazem's answer once he replies."""
    tid = request.query.get("ticket", "")
    try:
        from studio import escalate
        ans = escalate.get_answer(tid)
    except Exception:
        ans = None
    if ans:
        return _cors(web.json_response({"answered": True, "answer": ans["answer"]}))
    return _cors(web.json_response({"answered": False}))


async def widget(request):
    if os.path.exists(WIDGET):
        return web.FileResponse(WIDGET)
    return web.Response(text="widget.html not found", status=404)


_EMBED_CACHE = None


async def embed_js(request):
    """The storefront loader. Injects the BC client id so the widget can request
    a signed customer token for the dealer-pricing gate."""
    global _EMBED_CACHE
    if _EMBED_CACHE is None:
        if not os.path.exists(EMBED):
            return web.Response(text="// embed.js not found", status=404,
                                content_type="application/javascript")
        with open(EMBED, encoding="utf-8") as fh:
            _EMBED_CACHE = fh.read().replace("__CLIENT_ID__", BC_CLIENT_ID)
    resp = web.Response(text=_EMBED_CACHE, content_type="application/javascript")
    resp.headers["Cache-Control"] = "public, max-age=60"
    return _cors(resp)


# Read-only funnel report key (set NTP_FUNNEL_KEY in the env; unset = /funnel off).
FUNNEL_KEY = os.environ.get("NTP_FUNNEL_KEY")


_ASSET_OK = re.compile(r"^[A-Za-z0-9_.-]+\.(jpg|jpeg|png|webp|gif)$")


async def asset(request):
    """Serve static widget assets from web/assets.
    Whitelisted filenames only - no path traversal, images only."""
    name = request.match_info.get("name", "")
    if not _ASSET_OK.match(name):
        return web.Response(status=404)
    path = os.path.join(ASSETS, name)
    if os.path.isfile(path):
        resp = web.FileResponse(path)
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return _cors(resp)
    return web.Response(status=404)


def build_app():
    print("preloading NTP brain...")
    t0 = time.time()
    agent._index()                 # BM25 + docs
    B._sku_index()                 # exact-lookup table
    if semantic.available():
        semantic._load()           # embedding model into memory
    # warm one answer so the first real customer isn't slow
    agent._answer_impl("test", logged_in=True)
    print("brain ready in %.1fs" % (time.time() - t0))

    app = web.Application()
    app.router.add_get("/", widget)
    app.router.add_get("/embed.js", embed_js)
    app.router.add_get("/health", health)
    app.router.add_post("/chat", chat)
    app.router.add_route("OPTIONS", "/chat", options)
    app.router.add_post("/beacon", beacon)
    app.router.add_route("OPTIONS", "/beacon", options)
    app.router.add_get("/funnel", funnel)
    app.router.add_get("/pending", pending)
    app.router.add_get("/assets/{name}", asset)
    return app


if __name__ == "__main__":
    # PORT is set by most hosts (DigitalOcean App Platform, etc.)
    port = int(os.environ.get("PORT", os.environ.get("NTP_BRAIN_PORT", "8090")))
    host = os.environ.get("NTP_BIND", "0.0.0.0")   # public bind for deployment
    web.run_app(build_app(), host=host, port=port)
