/* NTP Parts Assistant — storefront embed loader.
 *
 * One line installs it on BigCommerce:
 *   <script src="https://YOUR-BRAIN-HOST/embed.js" defer></script>
 *
 * Security model:
 *  - Defaults to ANONYMOUS. Anonymous users never see pricing (masked server-side).
 *  - Dealer pricing unlocks ONLY when BigCommerce hands us a signed current-customer
 *    JWT, which the brain verifies with the app secret. The client cannot fake it.
 *  - Brain origin is derived from this script's own src, so moving domains needs no edit.
 */
(function () {
  "use strict";
  if (window.__ntpBrainLoaded) return;
  window.__ntpBrainLoaded = true;

  // ---- config injected by the server at serve time ----
  var CLIENT_ID = "__CLIENT_ID__";           // BigCommerce app client id (for the JWT)
  // brain origin = where this script came from
  var me = document.currentScript ||
    (function () { var s = document.getElementsByTagName("script"); return s[s.length - 1]; })();
  var BRAIN = (function () {
    try { return new URL(me.src).origin; } catch (e) { return ""; }
  })();
  var API = BRAIN + "/chat";

  // ---- funnel beacons: reach -> open -> ask ----
  // We could see questions but not whether the widget was ever SEEN, so a quiet
  // day was unreadable. These three pings make it readable. Anonymous: a random
  // per-tab id, the page path, phone-vs-desktop. No PII, and every call is
  // wrapped so instrumentation can never break the storefront.
  function newId() {
    return Math.random().toString(36).slice(2) + Date.now().toString(36);
  }
  var SID = (function () {
    try {
      var k = "ntp_sid", v = sessionStorage.getItem(k);
      if (!v) { v = newId(); sessionStorage.setItem(k, v); }
      return v;
    } catch (e) {
      // Storage blocked (locked-down corporate browser, cookies off). A FIXED
      // fallback id would merge every such visitor into one session, collapsing
      // reach and pushing open-rate toward 100% - the funnel would read great
      // precisely because it was broken. A fresh id per page load instead
      // OVER-counts reach, so the error is conservative, never flattering.
      return newId();
    }
  })();
  function beacon(step) {
    try {
      var body = JSON.stringify({
        step: step, sid: SID,
        path: location.pathname.slice(0, 160),   // pathname only - query strings can carry PII
        // referrer HOST only, never the full URL: an inbound link can carry an
        // email or token in its query string, and "came from Google" is the
        // only part we actually use.
        ref: (function () {
          try { return document.referrer ? new URL(document.referrer).hostname : ""; }
          catch (e) { return ""; }
        })(),
        dev: window.innerWidth <= 480 ? "m" : "d",
        // note: on "impression" this is still false even for a dealer - the BC
        // token fetch hasn't resolved yet. Segment logged-in on open/ask, where
        // it is accurate. Firing impression immediately keeps reach honest,
        // which matters more than labelling it.
        logged: !!ccJwt
      });
      var url = BRAIN + "/beacon";
      // text/plain keeps this a CORS-simple request (no preflight), and
      // sendBeacon survives the page unloading mid-navigation.
      if (navigator.sendBeacon) {
        navigator.sendBeacon(url, new Blob([body], { type: "text/plain" }));
      } else {
        fetch(url, { method: "POST", headers: { "content-type": "text/plain" },
                     body: body, keepalive: true }).catch(function () {});
      }
    } catch (e) { /* never let analytics break the widget */ }
  }
  var ccJwt = null;      // hoisted: beacon() reports login state

  // ---- styles (scoped under #ntp-brain-root) ----
  var css = [
    "#ntp-brain-root{--navy:#1B3764;--dark:#131E50;--orange:#F37F32;--orange2:#FF9450;",
    "--canvas:#0F1729;--surface:#17223D;--border:#2C3855;--text:#FFF;--muted:#A8B0BF;}",
    "#ntp-brain-root *{box-sizing:border-box;font-family:-apple-system,Segoe UI,Inter,Roboto,sans-serif}",
    // bottom-LEFT so it never collides with the Smile.io rewards launcher (bottom-right)
    "#ntp-launch{position:fixed;bottom:22px;left:22px;width:60px;height:60px;border-radius:50%;",
    "background:var(--orange);border:none;cursor:pointer;box-shadow:0 6px 20px rgba(0,0,0,.4);",
    "display:flex;align-items:center;justify-content:center;font-size:26px;z-index:2147483000;color:#1a1200}",
    "#ntp-launch:hover{background:var(--orange2)}",
    "#ntp-panel{position:fixed;bottom:94px;left:22px;width:380px;max-width:calc(100vw - 32px);",
    "height:560px;max-height:calc(100vh - 130px);background:var(--canvas);border:1px solid var(--border);",
    "border-radius:16px;overflow:hidden;display:none;flex-direction:column;z-index:2147483001;",
    "box-shadow:0 12px 40px rgba(0,0,0,.5)}",
    "#ntp-panel.open{display:flex}",
    // ---- live header (L1): D wordmark title + rotating capability ticker ----
    "#ntp-panel .hd{position:relative;background:linear-gradient(135deg,var(--navy),var(--dark));padding:15px 18px 13px;border-bottom:1px solid var(--border)}",
    "#ntp-panel .hd .ctl{position:absolute;top:12px;right:13px;display:flex;gap:6px;z-index:3}",
    "#ntp-panel .hd .ctl button{width:28px;height:28px;border-radius:8px;background:transparent;border:none;display:flex;align-items:center;justify-content:center;cursor:pointer;color:var(--muted);padding:0}",
    "#ntp-panel .hd .ctl button:hover{background:rgba(255,255,255,.08);color:#fff}",
    "#ntp-panel .hd .ctl svg{width:16px;height:16px;stroke:currentColor;stroke-width:2;fill:none;stroke-linecap:round;stroke-linejoin:round}",
    "#ntp-panel .hd .wm{display:flex;align-items:center;gap:9px;padding-right:70px;font:800 19px/1.1 -apple-system,Segoe UI,Inter,sans-serif;letter-spacing:-.3px;color:var(--text)}",
    "#ntp-panel .hd .wm b{color:var(--orange2);font-weight:800}",
    "#ntp-panel .hd .live{width:7px;height:7px;border-radius:50%;background:#00B800;flex:none;box-shadow:0 0 0 0 rgba(0,184,0,.5);animation:ntppulse 2.4s infinite}",
    "@keyframes ntppulse{0%{box-shadow:0 0 0 0 rgba(0,184,0,.45)}70%{box-shadow:0 0 0 6px rgba(0,184,0,0)}100%{box-shadow:0 0 0 0 rgba(0,184,0,0)}}",
    "#ntp-panel .hd .rule{height:2px;width:44px;background:var(--orange);border-radius:2px;margin:9px 0 8px}",
    "#ntp-panel .hd .trow{display:flex;align-items:center;justify-content:space-between;gap:10px}",
    "#ntp-panel .hd .tick{position:relative;height:16px;flex:1;overflow:hidden}",
    "#ntp-panel .hd .tick .line{position:absolute;inset:0;display:flex;align-items:center;gap:7px;font:12px/1 -apple-system,Segoe UI,Inter,sans-serif;color:var(--muted);opacity:0;transform:translateY(100%);transition:opacity .45s ease,transform .45s ease}",
    "#ntp-panel .hd .tick .line.in{opacity:1;transform:translateY(0)}",
    "#ntp-panel .hd .tick .line.out{opacity:0;transform:translateY(-100%)}",
    "#ntp-panel .hd .tick .line .c{width:5px;height:5px;border-radius:50%;background:#00B800;flex:none}",
    "#ntp-panel .hd .tier{font:600 11px/1 ui-monospace,Menlo,Consolas,monospace;color:var(--orange2);background:#0d1526;padding:3px 8px;border-radius:10px;flex:none}",
    "#ntp-panel .hd .tier:empty{display:none}",
    "#ntp-panel .msgs{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:12px}",
    "#ntp-panel .msg{max-width:85%;padding:10px 13px;border-radius:12px;font-size:14px;line-height:1.5;white-space:pre-wrap;word-wrap:break-word}",
    "#ntp-panel .bot{background:var(--surface);border:1px solid var(--border);align-self:flex-start;border-bottom-left-radius:4px;color:var(--text)}",
    "#ntp-panel .me{background:var(--orange);color:#1a1200;align-self:flex-end;border-bottom-right-radius:4px}",
    "#ntp-panel .typing{color:var(--muted);font-size:13px;align-self:flex-start}",
    "#ntp-panel .sku{font-family:ui-monospace,Menlo,Consolas,monospace;background:#0d1526;padding:1px 5px;border-radius:4px;color:var(--orange2);font-size:13px}",
    "#ntp-panel a.sku{text-decoration:none;cursor:pointer;border:1px solid #2c3855}",
    "#ntp-panel a.sku:hover{background:var(--orange);color:#1a1200;border-color:var(--orange)}",
    "#ntp-panel .cart{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}",
    "#ntp-panel a.cartbtn{display:inline-flex;align-items:center;gap:5px;background:var(--orange);color:#1a1200;",
    "text-decoration:none;font-size:12px;font-weight:600;padding:6px 11px;border-radius:8px;cursor:pointer}",
    "#ntp-panel a.cartbtn:hover{background:var(--orange2)}",
    "#ntp-panel .sug{display:flex;flex-wrap:wrap;gap:6px;padding:0 16px 10px;transition:opacity .24s ease}",
    "#ntp-panel .sug button{background:var(--surface);color:var(--muted);border:1px solid var(--border);border-radius:14px;padding:6px 11px;font-size:12px;cursor:pointer}",
    "#ntp-panel .sug button:hover{border-color:var(--orange);color:var(--text)}",
    "#ntp-panel .inp{display:flex;gap:8px;padding:12px;border-top:1px solid var(--border);background:var(--surface)}",
    "#ntp-panel .inp input{flex:1;background:var(--canvas);border:1px solid var(--border);color:var(--text);border-radius:10px;padding:11px 13px;font-size:14px;outline:none}",
    "#ntp-panel .inp input:focus{border-color:var(--orange)}",
    "#ntp-panel .inp button{background:var(--orange);border:none;color:#1a1200;border-radius:10px;padding:0 16px;font-weight:600;cursor:pointer}",
    "#ntp-panel .foot{text-align:center;font-size:10px;color:#4a5570;padding:0 0 8px}",
    // ---- mobile: go full-screen so nothing is cramped or cut off ----
    "@media (max-width:480px){",
    "#ntp-panel{top:0;left:0;right:0;bottom:0;width:auto;max-width:none;height:auto;max-height:none;border-radius:0}",
    "#ntp-panel .msgs{padding:14px}",
    "#ntp-panel .inp{padding-bottom:calc(12px + env(safe-area-inset-bottom))}",
    "#ntp-launch{bottom:16px;left:16px;width:56px;height:56px}",
    "}"
  ].join("");

  function boot() {
    var root = document.createElement("div");
    root.id = "ntp-brain-root";
    var style = document.createElement("style");
    style.textContent = css;
    root.appendChild(style);
    root.insertAdjacentHTML("beforeend",
      '<button id="ntp-launch" title="Ask NTP" aria-label="Ask NTP Parts Assistant">💬</button>' +
      '<div id="ntp-panel" role="dialog" aria-label="NTP Parts Assistant">' +
        '<div class="hd">' +
          '<div class="ctl">' +
            '<button id="ntp-min" title="Minimize" aria-label="Minimize chat">' +
              '<svg viewBox="0 0 24 24"><line x1="5" y1="12" x2="19" y2="12"/></svg></button>' +
            '<button id="ntp-clear" title="Delete this chat" aria-label="Delete chat">' +
              '<svg viewBox="0 0 24 24"><polyline points="3 6 5 6 21 6"/>' +
              '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>' +
              '<path d="M10 11v6M14 11v6"/><path d="M9 6V4a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2"/></svg></button>' +
          '</div>' +
          '<div class="wm"><span class="live"></span>NTP Parts <b>Intelligence</b></div>' +
          '<div class="rule"></div>' +
          '<div class="trow"><div class="tick" id="ntp-tick"></div>' +
            '<span class="tier" id="ntp-tier"></span></div></div>' +
        '<div class="msgs" id="ntp-msgs"></div>' +
        '<div class="sug" id="ntp-sug"></div>' +
        '<div class="inp"><input id="ntp-q" placeholder="Type your question..." autocomplete="off">' +
          '<button id="ntp-send">Send</button></div>' +
        '<div class="foot">Powered by the NTP brain</div>' +
      '</div>');
    document.body.appendChild(root);
    beacon("impression");          // the launcher is now on screen = reach

    var msgs = root.querySelector("#ntp-msgs");
    var input = root.querySelector("#ntp-q");
    var panel = root.querySelector("#ntp-panel");
    var tierBadge = root.querySelector("#ntp-tier");

    // ---- live header ticker: rotates through what the brain does, so the box
    // always feels active. Real capabilities, no fabricated numbers. ----
    var TICK = [
      "Thousands of SKUs indexed & searchable",
      "Instant fitment & cross-reference",
      "Live stock + restock dates",
      "Dealer pricing, secured",
      "Never off the clock — 24/7"
    ];
    (function () {
      var host = root.querySelector("#ntp-tick"); if (!host) return;
      var i = 0, cur = null;
      function show(idx) {
        var el = document.createElement("div"); el.className = "line";
        var c = document.createElement("span"); c.className = "c";
        var t = document.createElement("span"); t.textContent = TICK[idx];
        el.appendChild(c); el.appendChild(t);
        host.appendChild(el); void el.offsetWidth; el.classList.add("in");
        if (cur) {
          var old = cur; old.classList.remove("in"); old.classList.add("out");
          setTimeout(function () { if (old.parentNode) old.parentNode.removeChild(old); }, 500);
        }
        cur = el;
      }
      show(0);
      setInterval(function () { i = (i + 1) % TICK.length; show(i); }, 2600);
    })();

    // ---- rotating suggestion chips: strong questions that span the brain's
    // whole range (cross-ref, fitment, stock, orders, bulk, knowledge) and cycle
    // so the box always feels alive and keeps nudging the next question ----
    // Curated from a 1,200-question stress test - every one was verified to give
    // a strong answer, so no rotating chip ever dead-ends. Big pool = endless feel.
    var SUGGESTIONS = [
      "What air spring fits a Peterbilt 379?",
      "What headlight fits a Peterbilt 389?",
      "What grille fits a Peterbilt 567?",
      "What headlight fits a Peterbilt 579?",
      "What grille fits a Peterbilt 379?",
      "What air spring fits a Kenworth T680?",
      "What headlight fits a Kenworth T680?",
      "What grille fits a Kenworth W900?",
      "What headlight fits a Kenworth T800?",
      "What air spring fits a Kenworth W900?",
      "What air spring fits a Freightliner Cascadia?",
      "What headlight fits a Freightliner Cascadia?",
      "What grille fits a Freightliner Columbia?",
      "What air spring fits a Volvo VNL?",
      "What headlight fits a Volvo VNR?",
      "What grille fits a Volvo VNL?",
      "What air spring fits an International ProStar?",
      "What headlight fits an International ProStar?",
      "What grille fits an International LT?",
      "What headlight fits a Western Star 4900?",
      "What air spring fits a Western Star 4900?",
      "What grille fits a Freightliner Cascadia?",
      "What air spring fits a Peterbilt 389?",
      "What headlight fits a Peterbilt 567?",
      "Show me your grilles",
      "Cheapest visors you carry?",
      "Show me your tool boxes",
      "Cheapest lugnuts you carry?",
      "Show me your bumpers",
      "Cheapest headlight assemblies you carry?",
      "Show me your seats and seat covers",
      "Show me your visors",
      "Cheapest grilles you carry?",
      "Show me your headlight assemblies",
      "Cheapest tool boxes you carry?",
      "How many grilles do you have?",
      "What's the widest visor you carry?",
      "Cheapest LED headlight you've got?",
      "Most expensive grille?",
      "What's your biggest tool box?",
      "What air spring cross-references W01-358-9422?",
      "I need to cross-reference a Firestone air spring",
      "What does the CR suffix mean?",
      "What does the CHD suffix mean?",
      "Difference between A8501 and A8513?",
      "Where's my last order?",
      "Reorder my last order",
      "Track my order",
      "My recent orders",
      "Quote a list of part numbers for me"
    ];
    (function () {
      var host = root.querySelector("#ntp-sug"); if (!host) return;
      var L = SUGGESTIONS.length;
      var i = Math.floor(Math.random() * L);      // varied start per open
      var paused = false;
      function render() {
        host.style.opacity = "0";
        setTimeout(function () {
          host.innerHTML = [0, 1].map(function (k) {
            return "<button>" + esc(SUGGESTIONS[(i + k) % L]) + "</button>";
          }).join("");
          host.style.opacity = "1";
        }, 240);
      }
      render();
      setInterval(function () { if (!paused) { i = (i + 2) % L; render(); } }, 5500);
      // don't swap a chip out from under a finger/cursor
      host.addEventListener("pointerenter", function () { paused = true; });
      host.addEventListener("pointerleave", function () { paused = false; });
      host.addEventListener("pointerdown", function () { paused = true; });
    })();

    // Real add-to-cart via BigCommerce's Storefront Cart API (same-origin on the
    // store). Falls back to opening the product page if the add can't complete
    // (e.g. the product needs options chosen).
    function addToCart(btn, pid, url) {
      var label = btn.textContent; btn.textContent = "Adding…";
      var api = "/api/storefront/carts";
      var body = JSON.stringify({ lineItems: [{ quantity: 1, productId: pid }] });
      var H = { "content-type": "application/json" };
      fetch(api, { credentials: "include", headers: H })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (carts) {
          if (carts && carts.length) {
            return fetch(api + "/" + carts[0].id + "/items", { method: "POST", credentials: "include", headers: H, body: body });
          }
          return fetch(api, { method: "POST", credentials: "include", headers: H, body: body });
        })
        .then(function (r) {
          if (r && r.ok) { btn.textContent = "✓ Added — view cart"; btn.onclick = null; btn.href = "/cart.php"; btn.target = "_blank"; }
          else { throw new Error("add failed"); }
        })
        .catch(function () { btn.textContent = label; if (url) window.open(url, "_blank"); });
    }

    function esc(s) { return s.replace(/[&<>]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]; }); }
    function fmt(s, links) {
      s = esc(s);
      s = s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
      // wrap SKU-looking tokens as styled chips
      s = s.replace(/\b([A-Z0-9]{2,}[A-Z0-9\-]*\d[A-Z0-9\- ]*)\b/g, function (m) { return '<span class="sku">' + m.trim() + "</span>"; });
      // upgrade any chip we have a product URL for into a clickable link
      if (links) {
        Object.keys(links).forEach(function (sku) {
          var chip = '<span class="sku">' + esc(sku) + "</span>";
          var link = '<a class="sku" href="' + links[sku] + '" target="_blank" rel="noopener" title="View on nationaltruckparts.com">' + esc(sku) + "</a>";
          s = s.split(chip).join(link);
        });
      }
      return s;
    }
    function add(text, who, links, cart) {
      var d = document.createElement("div");
      d.className = "msg " + (who === "me" ? "me" : "bot");
      d.innerHTML = who === "me" ? esc(text) : fmt(text, links);
      if (who !== "me" && cart && Object.keys(cart).length) {
        var row = document.createElement("div"); row.className = "cart";
        Object.keys(cart).forEach(function (sku) {
          var info = cart[sku]; if (!info) return;
          var b = document.createElement("a");
          b.className = "cartbtn"; b.href = info.url || "#"; b.rel = "noopener";
          b.textContent = "🛒 Add " + sku + " to cart";
          b.onclick = function (e) { e.preventDefault(); addToCart(b, info.id, info.url); };
          row.appendChild(b);
        });
        d.appendChild(row);
      }
      msgs.appendChild(d); msgs.scrollTop = msgs.scrollHeight; return d;
    }
    // ---- persistent memory: the conversation survives reloads, logoff, and
    // revisits. It is ONLY erased when the dealer taps the trash icon. ----
    var STORE_KEY = "ntp_brain_convo_v1";
    var GREET = "Hi! I'm the NTP parts assistant — ask me about any part, fitment, "
      + "cross-reference, stock, or help placing an order.";
    var convo = [];
    function saveConvo() { try { localStorage.setItem(STORE_KEY, JSON.stringify(convo.slice(-80))); } catch (e) {} }
    function greet() { add(GREET, "bot"); }
    function restore() {
      var saved = [];
      try { saved = JSON.parse(localStorage.getItem(STORE_KEY) || "[]"); } catch (e) { saved = []; }
      if (saved && saved.length) {
        convo = saved;
        saved.forEach(function (t) {
          if (t.q) add(t.q, "me");
          if (t.a) add(t.a, "bot", t.links, t.cart);
        });
        return true;
      }
      return false;
    }
    function clearChat() {
      try { localStorage.removeItem(STORE_KEY); } catch (e) {}
      convo = []; msgs.innerHTML = ""; greet();
    }

    if (!restore()) greet();

    // ---- dealer auth: ask BigCommerce for a signed customer token (same-origin) ----
    if (CLIENT_ID && CLIENT_ID.charAt(0) !== "_") {
      try {
        fetch("/customer/current.jwt?app_client_id=" + encodeURIComponent(CLIENT_ID), { credentials: "include" })
          .then(function (r) { return r.ok ? r.text() : null; })
          .then(function (tok) {
            if (tok && tok.split(".").length === 3) {
              ccJwt = tok.trim();
              tierBadge.textContent = "Dealer";
            }
          })
          .catch(function () { /* stay anonymous */ });
      } catch (e) { /* stay anonymous */ }
    }

    var busy = false;
    function ask(text) {
      if (busy || !text.trim()) return;
      beacon("ask");                               // engagement
      busy = true;
      add(text, "me"); input.value = "";
      var t = document.createElement("div"); t.className = "typing"; t.textContent = "typing…";
      msgs.appendChild(t); msgs.scrollTop = msgs.scrollHeight;
      var payload = { question: text, history: convo.slice(-6) };
      if (ccJwt) payload.cc_jwt = ccJwt;
      fetch(API, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(payload) })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          t.remove();
          var a = j.answer || "(no answer)";
          add(a, "bot", j.links, j.cart);
          if (j.tier_label) tierBadge.textContent = j.tier_label;
          convo.push({ q: text, a: a, links: j.links || null, cart: j.cart || null });
          saveConvo();
          if (j.escalated && j.ticket) pollExpert(j.ticket);
        })
        .catch(function () { t.remove(); add("Connection issue — please try again in a moment.", "bot"); })
        .then(function () { busy = false; input.focus(); });
    }

    // when a question is escalated to Hazem, poll for his reply and show it live
    function pollExpert(ticket) {
      var tries = 0, waited = null;
      var iv = setInterval(function () {
        tries++;
        if (tries === 3 && !waited) { waited = add("An NTP expert is looking at this now…", "bot"); }
        if (tries > 100) { clearInterval(iv); return; }   // ~5 min cap
        fetch(BRAIN + "/pending?ticket=" + encodeURIComponent(ticket))
          .then(function (r) { return r.json(); })
          .then(function (p) {
            if (p && p.answered) {
              clearInterval(iv);
              if (waited) waited.remove();
              var ex = "💬 NTP expert: " + p.answer;
              add(ex, "bot");
              convo.push({ q: "", a: ex, links: null });
              saveConvo();
            }
          }).catch(function () {});
      }, 3000);
    }

    root.querySelector("#ntp-min").onclick = function () { panel.classList.remove("open"); };
    root.querySelector("#ntp-clear").onclick = function () {
      if (convo.length && !confirm("Delete this chat and start over? This can't be undone.")) return;
      clearChat();
    };
    root.querySelector("#ntp-send").onclick = function () { ask(input.value); };
    input.addEventListener("keydown", function (e) { if (e.key === "Enter") ask(input.value); });
    root.querySelector("#ntp-sug").addEventListener("click", function (e) {
      if (e.target.tagName === "BUTTON") ask(e.target.textContent);
    });
    root.querySelector("#ntp-launch").onclick = function () {
      panel.classList.toggle("open");
      if (panel.classList.contains("open")) { beacon("open"); input.focus(); }
    };
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
