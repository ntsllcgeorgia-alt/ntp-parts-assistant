"""Air-spring cross-reference engine.

Dealers cross-reference air springs by the OLD number off the failed part:
Firestone (W01-358-xxxx), Goodyear (1R12-xxx), OEM 'replaces' numbers, Contitech.
This extracts every such number from the catalogue and maps it -> NTP SKU, so
"what's your equivalent for 1R12-069" or "cross W01-358-9069" is instant + exact.

build_index() scans the catalogue once -> knowledge/air_spring_xref.json
lookup(query) finds any known cross-ref number in a question -> matching SKU(s)
"""
import json
import os
import re

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths
KB = _paths.kb("products.jsonl")
XREF = _paths.kb("air_spring_xref.json")

MAKES = ("peterbilt", "kenworth", "freightliner", "volvo", "international",
         "mack", "western star", "navistar", "sterling")


def _is_air_spring(r):
    hay = (r.get("name", "") + " " + " ".join(r.get("categories", [])) + " "
           + (r.get("description") or "")).lower()
    return any(k in hay for k in ("air spring", "air bag", "airbag", "air ride",
                                  "air suspension", "1r1", "w01-358",
                                  "convoluted", "rolling lobe", "reversible sleeve"))


# number formats seen in the data
PATTERNS = [
    re.compile(r"W0\d[\-\s]?\d{3}[\-\s]?\d{3,4}", re.I),         # Firestone W01-358-xxxx
    re.compile(r"\b1[RT]1[0-9][\-\s]?\d{2,4}\b", re.I),          # Goodyear 1R12-xxx
    re.compile(r"\bK[\-\s]?303[\-\s]?\d{1,3}\b", re.I),          # Kenworth K-303-xx
    re.compile(r"\bC8\d[\-\s]?\d{3,4}\b", re.I),                 # C81-1013 style
    re.compile(r"\b0\d[\-\s]?\d{4,5}\b"),                        # 03-01649 style
    re.compile(r"\bS[\-\s]?\d{4,5}\b", re.I),                    # trailer S-20900
    re.compile(r"\b\d{6,8}[A-Z]?\d?\b"),                         # OEM 3541731C1 etc
    re.compile(r"\b16[\-\s]?\d{4,5}[\-\s]?\d{3}\b"),             # 16-17575-000
]


def _norm(s):
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def _extract_refs(text):
    refs = set()
    for pat in PATTERNS:
        for m in pat.findall(text):
            n = _norm(m)
            if len(n) >= 5:
                refs.add(n)
    # labeled cross-refs: "Firestone W01-358-9069", "Goodyear 1R12-069", etc.
    labels = "|".join(["firestone", "goodyear", "contitech"] + list(MAKES))
    for m in re.finditer(r"(?:" + labels + r")\s+([A-Z0-9][A-Z0-9\-\s]{3,15})",
                         text, re.I):
        n = _norm(m.group(1).split()[0])
        if len(n) >= 5:
            refs.add(n)
    # a real part number always contains a digit - drop words like REPLACES,
    # NUMBER, FIRESTONE that the label regex may have grabbed
    return {r for r in refs if re.search(r"\d", r)}


def build_index():
    rows = [json.loads(l) for l in open(KB, encoding="utf-8")
            if json.loads(l).get("is_visible")]
    springs = [r for r in rows if _is_air_spring(r)]
    xref = {}          # normalized number -> [sku,...]
    catalog = {}       # sku -> {name, price, refs, makes}
    for r in springs:
        text = r.get("name", "") + " " + (r.get("description") or "")
        refs = _extract_refs(text)
        makes = [m for m in MAKES if m in text.lower()]
        catalog[r["sku"]] = {
            "name": r["name"], "price": r.get("price"),
            "inventory": r.get("inventory_level"),
            "refs": sorted(refs), "makes": makes,
        }
        for n in refs:
            xref.setdefault(n, [])
            if r["sku"] not in xref[n]:
                xref[n].append(r["sku"])
    out = {"xref": xref, "catalog": catalog, "count": len(springs)}
    with open(XREF, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    return out


_IDX = None


def _idx():
    global _IDX
    if _IDX is None:
        if not os.path.exists(XREF):
            build_index()
        _IDX = json.load(open(XREF, encoding="utf-8"))
    return _IDX


WEBXREF = _paths.kb("web_crossref.json")
_WEB = None


def _web():
    global _WEB
    if _WEB is None:
        try:
            _WEB = json.load(open(WEBXREF, encoding="utf-8")).get("map", {})
        except Exception:
            _WEB = {}
    return _WEB


def lookup(question):
    """If the question contains a known air-spring cross-ref number, return the
    matching SKU record(s). Each hit is (sku, rec, matched_number, source) where
    source is 'catalog' (verified NTP data) or 'web' (suggested, needs verify)."""
    idx = _idx()
    cands = set()
    for pat in PATTERNS:
        for m in pat.findall(question):
            cands.add(_norm(m))
    # include dots and slashes so "566.ER8852" isn't split at the dot
    for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-\./]{4,}", question):
        n = _norm(tok)
        if re.search(r"\d", n):
            cands.add(n)

    hits = []
    seen = set()
    # 1. verified catalogue cross-refs first
    for c in cands:
        for sku in idx["xref"].get(c, []):
            if sku not in seen:
                seen.add(sku)
                hits.append((sku, idx["catalog"][sku], c, "catalog"))
    # 2. web-sourced cross-refs (only if not already matched) - flagged 'web'
    web = _web()
    for c in cands:
        entry = web.get(c)
        if entry and entry["sku"] not in seen:
            sku = entry["sku"]
            if sku in idx["catalog"]:
                seen.add(sku)
                hits.append((sku, idx["catalog"][sku], c, "web"))
    return hits


def by_make(make):
    idx = _idx()
    make = make.lower()
    return [(sku, rec) for sku, rec in idx["catalog"].items()
            if make in rec.get("makes", [])]
