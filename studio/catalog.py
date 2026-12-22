"""Authoritative category engine - the brain's map of the ACTUAL NTP catalogue.

Built from BigCommerce's real category tree (knowledge/catalog_categories.json),
not from guessing product types out of names. When a dealer asks about a
category ("how many tool boxes", "list your visors", "cheapest aluminum wheel"),
this resolves their words to NTP's real BC category and returns the EXACT product
set - complete and correct, because it is NTP's own filing, not a keyword match.

This is what makes the brain OWN the catalogue instead of retrieving near it.
"""
import json
import os
import re

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths

CATFILE = _paths.kb("catalog_categories.json")

# Dealer slang / plain words -> the real BC category NAME they mean. Anything not
# here falls back to matching category names directly. Keep this to genuine
# aliases where the customer's word != NTP's category label.
ALIASES = {
    "rim": "Aluminum Wheels", "rims": "Aluminum Wheels",
    "aluminum wheel": "Aluminum Wheels",
    "wheel": "Wheels", "wheels": "Wheels",          # the Wheels subtree
    "tool box": "Tool Boxes", "toolbox": "Tool Boxes", "tool boxes": "Tool Boxes",
    "led light": "LED Lighting", "led lights": "LED Lighting", "led": "LED Lighting",
    "mud flap hanger": "Mud Flap Hanger Sets", "flap hanger": "Mud Flap Hanger Sets",
    "mud flap": "Mud Flaps", "mudflap": "Mud Flaps",
    "center piece": "Axle Covers", "center pieces": "Axle Covers",
    "axle cover": "Axle Covers", "hub cap": "Hubcaps", "hubcap": "Hubcaps",
    "visor": "Visors", "sun visor": "Visors",
    "grille": "Grilles", "grill": "Grilles", "grills": "Grilles",
    "seat cover": "Seats & Seat Covers", "seat covers": "Seats & Seat Covers",
    "oversize": "Oversize and Safety", "oversized": "Oversize and Safety",
    "headache rack": "Headache Racks",
    "headlight": "Headlight Assemblies", "headlights": "Headlight Assemblies",
    "fog light": "Fog Lights", "fog lights": "Fog Lights",
    "fender": "Fenders", "fenders": "Fenders",
    "bumper": "Bumpers", "bumpers": "Bumpers",
    "exhaust": "Exhaust Systems", "stack": "Stacks", "stacks": "Stacks",
    "air spring": "Air Springs", "air springs": "Air Springs",
    "air line": "Airlines", "air lines": "Airlines", "airline": "Airlines",
    "lug nut": "LugNuts", "lug nuts": "LugNuts", "lugnut": "LugNuts",
    "steering wheel": "Steering Wheels", "steering wheels": "Steering Wheels",
    "floor mat": "Floor Mats", "floor mats": "Floor Mats",
    "mirror": "Mirror Covers", "mud flap weight": "Mud Flap Weights",
}

_DATA = None


def _data():
    global _DATA
    if _DATA is None:
        with open(CATFILE, encoding="utf-8") as fh:
            _DATA = json.load(fh)
    return _DATA


def _cats():
    return _data()["categories"]


def all_leaf_names():
    return set(_data()["leaf_index"].keys())


def _skus_in_subtree(cat_name):
    """Every SKU in this category OR any descendant of it - so 'LED Lighting'
    returns all 352, not just the ones filed directly on that node."""
    d = _data()
    skus = set()
    for full_path, sku_list in d["path_index"].items():
        segments = full_path.split(" > ")
        if cat_name in segments:
            skus.update(sku_list)
    return skus


# Category subtrees that are NOT product types - a dealer saying "for a peterbilt"
# is giving fitment, not asking for the "Peterbilt" category. Never resolve to these.
_NOT_A_TYPE = {"Applications", "Promotions", "Fishbowl Product Export"}


def _prefix(phrase, hay):
    """Plural-tolerant word-boundary match: '\\bhub cap' matches 'hub caps',
    '\\bgrille' matches 'grilles'. Boundary only on the LEFT so trailing s/es
    don't block the match."""
    return re.search(r"\b" + re.escape(phrase), hay) is not None


def _is_type_category(cat_name):
    """A real product category, not a truck-make/promotion bucket."""
    d = _data()
    for c in d["categories"].values():
        if c["name"] == cat_name:
            if set(c["path"]) & _NOT_A_TYPE:
                return False
    return True


def resolve(question):
    """Map a question's category words to (canonical_category_name, [skus]).
    Returns None if no NTP category is clearly named. Longest alias wins so
    'mud flap hanger' beats 'mud flap'; plural forms are handled."""
    q = " " + question.lower() + " "
    # 1. known aliases (longest phrase first, plural-tolerant)
    best = None
    for phrase in sorted(ALIASES, key=len, reverse=True):
        if _prefix(phrase, q):
            best = ALIASES[phrase]
            break
    # 2. else match a real PRODUCT category name directly ("watermelon lights"),
    #    never a truck make or promo bucket
    if not best:
        names = sorted(all_leaf_names(), key=len, reverse=True)
        for name in names:
            if (len(name) >= 4 and _is_type_category(name)
                    and _prefix(name.lower(), q)):
                best = name
                break
    if not best:
        return None
    skus = _skus_in_subtree(best)
    return (best, sorted(skus)) if skus else None


def category_of(sku):
    """The category path(s) a SKU is filed under - so the brain can say WHERE a
    part lives ('that's under Exterior > Fenders > Half Fenders')."""
    d = _data()
    out = []
    for full_path, sku_list in d["path_index"].items():
        if sku in sku_list:
            out.append(full_path)
    return out
