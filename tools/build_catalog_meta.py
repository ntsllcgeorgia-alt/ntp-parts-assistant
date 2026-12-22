"""Rebuild the category backbone + SKU->URL link map from BigCommerce.

Part of the nightly refresh. Writes:
  knowledge/catalog_categories.json  - authoritative category tree + sku sets
  knowledge/sku_links.json           - sku -> live product-page URL

Portable: reads BC creds from env vars (BC_STORE_HASH / BC_ACCESS_TOKEN) or a
.env file at NTP_ENV, writes into NTP_KB.
"""
import json
import os
import urllib.request
from collections import defaultdict

KB = os.environ.get("NTP_KB", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "knowledge"))
ENV = os.environ.get(
    "NTP_ENV", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
STORE_BASE = os.environ.get("NTP_STORE_URL", "https://nationaltruckparts.com")


def creds():
    hash_, token = os.environ.get("BC_STORE_HASH"), os.environ.get("BC_ACCESS_TOKEN")
    if hash_ and token:
        return hash_, token
    try:
        for line in open(ENV, encoding="utf-8-sig"):
            line = line.strip()
            if line.startswith("BC_STORE_HASH="):
                hash_ = line.split("=", 1)[1].strip().strip('"').strip("'")
            elif line.startswith("BC_ACCESS_TOKEN="):
                token = line.split("=", 1)[1].strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return hash_, token


HASH, TOKEN = creds()
BASE = "https://api.bigcommerce.com/stores/%s/v3" % HASH


def get(path):
    req = urllib.request.Request(
        BASE + path, headers={"X-Auth-Token": TOKEN, "Accept": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=60).read())


def main():
    # category tree
    cats = {}
    page = 1
    while True:
        d = get("/catalog/categories?limit=250&page=%d" % page)
        for c in d["data"]:
            cats[c["id"]] = {"name": c["name"], "parent": c["parent_id"]}
        if page >= d["meta"]["pagination"]["total_pages"]:
            break
        page += 1

    def path(cid):
        names, seen = [], set()
        while cid and cid in cats and cid not in seen:
            seen.add(cid)
            names.append(cats[cid]["name"])
            cid = cats[cid]["parent"]
        return list(reversed(names))

    for cid in cats:
        cats[cid]["path"] = path(cid)

    # products -> category assignments + links
    leaf_index, path_index, links = defaultdict(list), defaultdict(list), {}
    page = 1
    n = 0
    while True:
        d = get("/catalog/products?limit=250&page=%d"
                "&include_fields=sku,categories,is_visible,custom_url" % page)
        for p in d["data"]:
            if not p.get("is_visible") or not p.get("sku"):
                continue
            n += 1
            for cid in p.get("categories", []):
                if cid in cats:
                    pth = cats[cid]["path"]
                    path_index[" > ".join(pth)].append(p["sku"])
                    leaf_index[pth[-1]].append(p["sku"])
            u = (p.get("custom_url") or {}).get("url")
            if u:
                links[p["sku"]] = u
        if page >= d["meta"]["pagination"]["total_pages"]:
            break
        page += 1

    out = {"categories": {str(k): v for k, v in cats.items()},
           "leaf_index": {k: sorted(set(v)) for k, v in leaf_index.items()},
           "path_index": {k: sorted(set(v)) for k, v in path_index.items()},
           "product_count": n}
    with open(os.path.join(KB, "catalog_categories.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(KB, "sku_links.json"), "w", encoding="utf-8") as fh:
        json.dump({"base": STORE_BASE.rstrip("/"), "links": links},
                  fh, ensure_ascii=False, indent=1)
    print("catalog_meta: %d categories, %d products, %d links" % (len(cats), n, len(links)))


if __name__ == "__main__":
    main()
