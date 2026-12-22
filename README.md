# NTP Parts Assistant

A chat assistant for a BigCommerce parts store. Customers type a question ("coolant reservoir for a Peterbilt 389", "how many LED headlights do you have", "CR4202") and it answers from the store's real catalogue: real SKUs, real stock, real restock dates, and dealer pricing only for logged-in customers.

It runs as a small Python web server plus one `<script>` tag on the storefront.

## How it answers

```
question
  -> exact SKU / count / cheapest / most-expensive   (answered from data, no AI)
  -> order status, order history, reorder            (logged-in dealers only)
  -> hybrid search: keyword (BM25 + category boost) + meaning (BGE embeddings),
     fused by reciprocal rank
  -> Claude writes the answer from the retrieved products only
  -> verifier checks every SKU and price in the answer against the catalogue
     (a wrong price or made-up SKU is blocked and handed to a human)
  -> pricing gate: no valid BigCommerce customer token = prices masked
```

The main pieces:

| File | What it does |
|---|---|
| `studio/server.py` | aiohttp server: `/chat`, `/embed.js`, `/health`, `/beacon`, `/funnel`, `/pending` |
| `studio/agent.py` | the answer engine: routing, retrieval, Claude call, guardrail prompt |
| `studio/ntp_brain.py` | catalogue index, BM25 search, exact-SKU lookup |
| `studio/semantic.py` | embedding search (BAAI/bge-small-en-v1.5) |
| `studio/product_type.py`, `catalog.py` | stops "headlight" matching fog lights; category engine |
| `studio/verify.py` | final check on every SKU and price before an answer is sent |
| `studio/account.py`, `bc_api.py` | order status / history / reorder, scoped to the verified customer |
| `studio/bulk.py` | paste a list of part numbers, get one cart |
| `studio/expert.py` | "taught" knowledge the catalogue doesn't hold (see below) |
| `studio/escalate.py` + `tools/telegram_poller.py` | unanswered questions go to the owner's phone via Telegram; the reply drops into the live chat and is learned |
| `studio/signup.py` | routes "how do I open an account" to the store's dealer pages and captures leads |
| `studio/beacon.py` | anonymous funnel counts: widget seen, opened, asked |
| `web/embed.js` | the storefront widget |
| `tools/` | catalogue export, embedding build, self-review (`learn.py`, `autolearn.py`), evals |

## Setup

Python 3.12.

```bash
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r deploy/requirements.txt
cp .env.example .env        # then fill it in
```

### 1. Build the knowledge base from your store

The repo ships with **no catalogue data**. Pull your own:

```bash
python tools/ntp_export.py          # products -> knowledge/products.jsonl, documents.jsonl
python tools/build_catalog_meta.py  # categories + SKU -> product-page links
python tools/build_embeddings.py    # embedding index (a few minutes on CPU)
```

Needs `BC_STORE_HASH` and `BC_ACCESS_TOKEN` (a store-level API account with read access to Catalog). Re-run these on a timer to keep prices and stock fresh; we run all three every 6 hours.

### 2. Run it

```bash
python -m studio.server     # http://localhost:8090  (GET / is a demo chat page)
```

Without `ANTHROPIC_API_KEY` it falls back to a local OpenAI-compatible model server (see `LEMONADE` in `studio/ntp_brain.py`). That is fine for testing; use Claude in production. A small local model got fitment wrong and answered off-topic questions in our tests; Claude did not.

### 3. Put it on the store

Serve it over HTTPS (we use Caddy in front of port 8090), then in BigCommerce **Script Manager** add, footer, all pages:

```html
<script src="https://YOUR-BRAIN-HOST/embed.js" defer></script>
```

Set the script's consent category to **Essential**. If it is "Functional", BigCommerce renders it as `type="text/plain"` until the visitor accepts cookies, and most visitors never load it.

### Dealer pricing (optional)

Prices stay masked unless the visitor is a logged-in customer. The widget fetches `/customer/current.jwt?app_client_id=...` from the store and the server verifies it.

- `BC_CLIENT_ID` / `BC_CLIENT_SECRET` must come from a **Developer Portal app** (devtools.bigcommerce.com -> Create app). It does not need to be installed. Store-level API accounts cannot issue customer JWTs.
- BigCommerce signs these with HS512; the server accepts HS256 and HS512.
- The client's own "logged in" claim is ignored, so it can't be faked.

## Teaching it

Things your team knows that aren't in the catalogue (part-number suffix meanings, cross-references, which fittings go with which tubing) go in `knowledge/expert_knowledge.jsonl`. See `knowledge/expert_knowledge.example.jsonl` for the format, or call:

```python
from studio import expert
expert.teach("lens suffixes", "A = amber, R = red ...", ["amber", "red", "lens"])
```

Every question is logged to `knowledge/questions.jsonl`. `python tools/learn.py` reports unanswered questions, customer words the catalogue doesn't use, and the most-asked items.

## Notes

- `knowledge/` is git-ignored except the example file: it holds your catalogue, customer questions and leads.
- The prompt, categories and truck-make lists are written for a heavy-duty truck parts store; adjust `studio/agent.py` and `studio/product_type.py` for other catalogues.
