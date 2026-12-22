"""Export the entire NTP catalogue into a local knowledge base.

This is the LANGUAGE half of teaching the stack NTP. The NPU cannot be
trained - it is inference-only silicon - so the way the chat model comes to
"know" the catalogue is retrieval over a local corpus, not fine-tuning.

Writes knowledge/products.jsonl - one product per line, plus a plain-text
"document" per product that reads well when handed to an LLM as context.
"""
import html
import json
import os
import re
import sys
import time
import urllib.request

# Portable: paths + creds come from env vars on the server, fall back to the
# repo's .env and knowledge/. Lets the same script run on the droplet nightly.
ENV = os.environ.get(
    "NTP_ENV", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.environ.get(
    "NTP_KB", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "knowledge"))


def load_env(path):
    out = {}
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    # environment variables win (how the droplet passes BC creds)
    for k in ("BC_STORE_HASH", "BC_ACCESS_TOKEN"):
        if os.environ.get(k):
            out[k] = os.environ[k]
    return out


env = load_env(ENV)
BASE = "https://api.bigcommerce.com/stores/%s/v3" % env["BC_STORE_HASH"]
HEADERS = {"X-Auth-Token": env["BC_ACCESS_TOKEN"], "Accept": "application/json"}


def api(path, **params):
    qs = "&".join("%s=%s" % (k, v) for k, v in params.items() if v is not None)
    req = urllib.request.Request("%s%s?%s" % (BASE, path, qs), headers=HEADERS)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read())
        except Exception:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))


TAG = re.compile(r"<[^>]+>")
WS = re.compile(r"\s+")


def clean(s):
    if not s:
        return ""
    s = TAG.sub(" ", s)
    s = html.unescape(s)
    return WS.sub(" ", s).strip()


os.makedirs(OUT, exist_ok=True)

print("=== categories ===")
cats, parents = {}, {}
page = 1
while True:
    res = api("/catalog/categories", limit=250, page=page)
    for c in res["data"]:
        cats[c["id"]] = c["name"]
        parents[c["id"]] = c.get("parent_id") or 0
    if page >= res["meta"]["pagination"]["total_pages"]:
        break
    page += 1
print("  %d categories" % len(cats))


def cat_path(cid, depth=0):
    """Full breadcrumb, e.g. 'Exterior > Lighting > LED Lighting'."""
    if depth > 8 or cid not in cats:
        return cats.get(cid, "")
    p = parents.get(cid, 0)
    if p and p in cats:
        return cat_path(p, depth + 1) + " > " + cats[cid]
    return cats[cid]


print("\n=== brands ===")
brands = {}
page = 1
while True:
    res = api("/catalog/brands", limit=250, page=page)
    for b in res["data"]:
        brands[b["id"]] = b["name"]
    if page >= res["meta"]["pagination"]["total_pages"]:
        break
    page += 1
print("  %d brands" % len(brands))

print("\n=== products ===")
rows = []
page = 1
while True:
    res = api("/catalog/products", limit=250, page=page,
              include="custom_fields,images,variants")
    for p in res["data"]:
        cids = p.get("categories") or []
        paths = [cat_path(c) for c in cids if c in cats]
        leaf = [cats[c] for c in cids if c in cats]
        cf = {f.get("name"): f.get("value")
              for f in (p.get("custom_fields") or []) if f.get("name")}
        imgs = p.get("images") or []
        variants = p.get("variants") or []

        rec = {
            "id": p.get("id"),
            "sku": p.get("sku") or "",
            "name": p.get("name") or "",
            "brand": brands.get(p.get("brand_id"), ""),
            # --- pricing (every tier BC exposes) ---
            "price": p.get("price"),
            "sale_price": p.get("sale_price") or None,
            "retail_price": p.get("retail_price") or None,
            "cost_price": p.get("cost_price") or None,
            "map_price": p.get("map_price") or None,
            "calculated_price": p.get("calculated_price") or None,
            "is_price_hidden": p.get("is_price_hidden"),
            # --- physical: needed for freight quotes ---
            "weight": p.get("weight"),
            "width": p.get("width"),
            "height": p.get("height"),
            "depth": p.get("depth"),
            "is_free_shipping": p.get("is_free_shipping"),
            "fixed_cost_shipping_price": p.get("fixed_cost_shipping_price") or None,
            # --- identifiers ---
            "upc": p.get("upc") or "",
            "mpn": p.get("mpn") or "",
            "gtin": p.get("gtin") or "",
            "bin_picking_number": p.get("bin_picking_number") or "",
            # --- ordering rules: B2B MOQ / case packs ---
            "order_quantity_minimum": p.get("order_quantity_minimum") or None,
            "order_quantity_maximum": p.get("order_quantity_maximum") or None,
            # --- stock ---
            "condition": p.get("condition") or "",
            "availability": p.get("availability") or "",
            "availability_description": p.get("availability_description") or "",
            "inventory_level": p.get("inventory_level"),
            "inventory_warning_level": p.get("inventory_warning_level"),
            "inventory_tracking": p.get("inventory_tracking") or "",
            "is_visible": p.get("is_visible"),
            "is_featured": p.get("is_featured"),
            # --- demand signal (Grade 10) ---
            "total_sold": p.get("total_sold"),
            "view_count": p.get("view_count"),
            "reviews_count": p.get("reviews_count"),
            # --- relationships ---
            "related_products": [r for r in (p.get("related_products") or [])
                                 if r and r != -1],
            "categories": leaf,
            "category_paths": paths,
            "custom_fields": cf,
            # descriptions are short (median ~180 chars) but carry the real
            # fitment/spec knowledge - keep them whole
            "description": clean(p.get("description")),
            "search_keywords": p.get("search_keywords") or "",
            "meta_keywords": " ".join(p.get("meta_keywords") or []),
            "meta_description": clean(p.get("meta_description"))[:400],
            "page_title": p.get("page_title") or "",
            "image_count": len(imgs),
            "variant_count": len(variants),
            "variant_skus": [v.get("sku") for v in variants
                             if v.get("sku") and v.get("sku") != p.get("sku")],
            "date_modified": p.get("date_modified") or "",
            "url": (p.get("custom_url") or {}).get("url", ""),
        }
        rows.append(rec)

    pag = res["meta"]["pagination"]
    sys.stdout.write("\r  page %d/%d  (%d products)" %
                     (page, pag["total_pages"], len(rows)))
    sys.stdout.flush()
    if page >= pag["total_pages"]:
        break
    page += 1

print("\n\n=== writing knowledge base ===")

jsonl = os.path.join(OUT, "products.jsonl")
with open(jsonl, "w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, ensure_ascii=False) + "\n")
print("  %s  (%d products)" % (jsonl, len(rows)))


def document(r):
    """One product rendered as prose an LLM can read cleanly.

    Everything the dealer might ask about goes in, because this text is BOTH
    the retrieval index and the model's context. A fact that isn't here is a
    fact the brain cannot know.
    """
    parts = ["SKU %s: %s." % (r["sku"], r["name"])]
    if r["brand"]:
        parts.append("Brand: %s." % r["brand"])
    if r["category_paths"]:
        parts.append("Category: %s." % "; ".join(r["category_paths"][:3]))

    # pricing
    if r["price"]:
        parts.append("Price: $%.2f." % float(r["price"]))
    if r.get("sale_price"):
        parts.append("Sale price: $%.2f." % float(r["sale_price"]))
    if r.get("retail_price"):
        parts.append("Retail/MSRP: $%.2f." % float(r["retail_price"]))
    if r.get("is_price_hidden"):
        parts.append("Pricing hidden - login required.")

    # ordering rules matter in B2B (case packs / MOQ)
    if r.get("order_quantity_minimum"):
        parts.append("Minimum order quantity: %s." % r["order_quantity_minimum"])
    if r.get("order_quantity_maximum"):
        parts.append("Maximum order quantity: %s." % r["order_quantity_maximum"])

    # identifiers
    for label, key in (("MPN", "mpn"), ("UPC", "upc"), ("GTIN", "gtin"),
                       ("Bin", "bin_picking_number")):
        if r.get(key):
            parts.append("%s %s." % (label, r[key]))

    # NOTE: BC width/height/depth/weight are Fishbowl WAREHOUSE SHIPPING-BOX
    # values, not the product's real dimensions. They are deliberately KEPT OUT
    # of the document text so the brain never quotes a box size as the part size.
    # Real product measurements live in the description, which is included below.
    if r.get("is_free_shipping"):
        parts.append("Ships free.")

    # stock
    if r.get("inventory_level") is not None:
        parts.append("Inventory %s." % r["inventory_level"])
    if r.get("availability_description"):
        parts.append("Availability: %s." % r["availability_description"])
    if r.get("condition"):
        parts.append("Condition: %s." % r["condition"])

    # demand signal
    if r.get("total_sold"):
        parts.append("Total sold: %s." % r["total_sold"])

    for k, v in (r["custom_fields"] or {}).items():
        parts.append("%s: %s." % (k, v))

    # the description carries the real fitment + spec knowledge - keep it whole
    if r["description"]:
        parts.append(r["description"])
    # search terms dealers actually type
    if r.get("search_keywords"):
        parts.append("Also known as: %s." % r["search_keywords"])
    if r.get("meta_keywords"):
        parts.append("Keywords: %s." % r["meta_keywords"])
    return " ".join(parts)


docs = os.path.join(OUT, "documents.jsonl")
# Hidden products (test SKUs, retired lines) must not reach the brain - they
# would be quoted to dealers as if they were real stock.
live = [r for r in rows if r.get("is_visible")]
with open(docs, "w", encoding="utf-8") as fh:
    for r in live:
        # category tokens kept separate so retrieval can WEIGHT them - a query
        # word that matches a product's category should count for more than the
        # same word buried in a description.
        cat_text = " ".join(r.get("category_paths") or r.get("categories") or [])
        fh.write(json.dumps({"id": r["id"], "sku": r["sku"],
                             "cats": cat_text,
                             "text": document(r)}, ensure_ascii=False) + "\n")
print("  %s  (%d live, %d hidden excluded)" % (docs, len(live), len(rows) - len(live)))

# quick corpus stats so we know what the model will actually be able to answer
with_desc = sum(1 for r in rows if len(r["description"]) > 40)
with_price = sum(1 for r in rows if r["price"])
with_mpn = sum(1 for r in rows if r["mpn"])
with_cf = sum(1 for r in rows if r["custom_fields"])
print("\n=== corpus coverage ===")
print("  products              : %d" % len(rows))
print("  with description      : %d (%.0f%%)" % (with_desc, 100.0 * with_desc / len(rows)))
print("  with price            : %d (%.0f%%)" % (with_price, 100.0 * with_price / len(rows)))
print("  with MPN              : %d (%.0f%%)" % (with_mpn, 100.0 * with_mpn / len(rows)))
print("  with custom fields    : %d (%.0f%%)" % (with_cf, 100.0 * with_cf / len(rows)))
avg = sum(len(document(r)) for r in rows) / float(len(rows))
print("  avg document length   : %.0f chars" % avg)
print()
