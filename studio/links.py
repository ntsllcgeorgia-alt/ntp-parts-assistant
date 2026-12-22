"""SKU -> live product-page URL, so the chat can hand back clickable links.

Every answer that names a real NTP SKU should let the dealer click straight
through to that product on nationaltruckparts.com. Map built from BigCommerce's
own custom_url per product (knowledge/sku_links.json), refreshed by the nightly
sync so new products get links automatically.
"""
import json
import os

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths

LINKFILE = _paths.kb("sku_links.json")
_DATA = None


def _data():
    global _DATA
    if _DATA is None:
        try:
            with open(LINKFILE, encoding="utf-8") as fh:
                _DATA = json.load(fh)
        except Exception:
            _DATA = {"base": "https://nationaltruckparts.com", "links": {}}
    return _DATA


def url(sku):
    """Full product URL for a SKU, or None if we don't have one."""
    d = _data()
    path = d["links"].get(sku) or d["links"].get(sku.upper()) or d["links"].get(sku.strip())
    if not path:
        return None
    return d["base"].rstrip("/") + path


def links_for(skus):
    """{sku: url} for the SKUs we can link (skips any without a URL)."""
    out = {}
    for s in skus or []:
        u = url(s)
        if u:
            out[s] = u
    return out
