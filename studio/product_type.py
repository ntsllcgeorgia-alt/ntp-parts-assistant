"""Product-type intelligence for the NTP brain.

A category tag is not a product type. NTP files a fog light under "Headlights",
so trusting the category makes the brain call a fog light a headlight. This
module decides what a product ACTUALLY is from its name, and knows that light
types are mutually exclusive - a headlight is not a fog light is not a marker.
"""
import re

# Canonical light type -> phrases that appear in real NTP product names.
# These are SIBLINGS: a product is at most one of them, so asking for one must
# exclude the others.
LIGHT_TYPES = {
    "headlight": ["headlight", "headlamp", "head light", "head lamp"],
    "fog light": ["fog light", "fog lamp", "foglight"],
    "dome light": ["dome light", "dome lamp", "dome lt"],
    "marker light": ["marker light", "marker lamp", "clearance marker", "side marker"],
    "cab light": ["cab light", "cab lamp", "cab marker"],
    "tail light": ["tail light", "tail lamp", "taillight"],
    "turn signal": ["turn signal", "turn light", "turn lamp"],
    "license light": ["license light", "license lamp", "license plate light"],
    "utility light": ["utility light", "work light", "flood light", "spot light"],
    "strobe light": ["strobe", "beacon"],
    "clearance light": ["clearance light", "clearance lamp"],
    "interior light": ["interior light", "courtesy light", "map light", "load light"],
    "projector": ["projector"],
    "reverse light": ["reverse light", "back up light", "backup light"],
}

# Words that mean the item is an ACCESSORY for a light, not the light itself.
# "cheapest headlight" should return a headlight, not a headlight bezel.
ACCESSORY = [
    "bezel", "cover", "switch", "frame", "bracket", "mount", "guard", "visor",
    "trim", "kit", "box", "tester", "ring", "grommet", "plug", "pigtail",
    "harness", "socket", "lens", "panel", "extension", "adapter", "spacer",
    "gasket", "seal", "door", "housing only", "wire",
]

_ALL_LIGHT_PHRASES = [(canon, p) for canon, ps in LIGHT_TYPES.items() for p in ps]


# ---- non-light product types -------------------------------------------------
# The catalogue is far more than lights. Each entry: the phrases that MEAN this
# type, and `not_` phrases that look similar but are a different product (so
# "rim" doesn't return a steering wheel, "mud flap" doesn't return its hanger).
# `own_accessory` = words that are normally accessory-noise but ARE the product
# here (a tool BOX is not an accessory; a seat COVER is the product).
PART_TYPES = {
    "grille": {
        "syn": ["grille", "grill"],
        "not_": ["grille guard", "grill guard", "bug", "insert screen only"],
    },
    "sun visor": {                       # exterior cab visor, NOT a light visor
        "syn": ["visor", "sun shield", "windshield visor"],
        "not_": ["headlight", "head light", "fog", "door", "window vent"],
    },
    "tool box": {
        "syn": ["tool box", "toolbox", "tool-box"],
        "not_": [], "own_accessory": ["box"],
    },
    "seat cover": {
        "syn": ["seat cover", "seat covers", "seat protector"],
        "not_": ["armrest", "steering"], "own_accessory": ["cover"],
    },
    "wheel": {                           # rims / wheels themselves
        "syn": ["rim", "wheel", "wheels"],
        "not_": ["steering wheel", "fifth wheel", "5th wheel", "wheel cover",
                 "wheel simulator", "hub cap", "hubcap", "wheel seal",
                 "wheel liner", "lug", "wheel stud", "wheel nut", "spacer",
                 "wheel chock", "axle", "trim", "pin puller"],
    },
    "hub cap": {                         # center pieces / axle covers / hub covers
        "syn": ["hub cap", "hubcap", "hub cover", "axle cover", "center piece",
                "centerpiece", "center cap", "wheel cover", "wheel simulator"],
        "not_": [], "own_accessory": ["cover"],
    },
    "mud flap hanger": {
        "syn": ["mud flap hanger", "mudflap hanger", "flap hanger",
                "spring loaded hanger", "spring hanger"],
        "not_": [],
    },
    "mud flap": {
        "syn": ["mud flap", "mudflap", "splash guard"],
        "not_": ["hanger", "flap weight", "flap plate", "flap bar",
                 "flap bracket", "flap clamp"],
    },
    "fender": {
        "syn": ["fender", "half fender", "full fender", "quarter fender"],
        "not_": ["bracket", "mount only", "flare"],
    },
    "bumper": {
        "syn": ["bumper"],
        "not_": ["bracket only", "bumper guard"],
    },
}


def wanted_part_type(question):
    """If the question names one of the non-light part types, return its canonical
    key, else None. Longest phrase wins so 'mud flap hanger' beats 'mud flap'."""
    q = " " + question.lower() + " "
    best = None
    best_len = 0
    for key, spec in PART_TYPES.items():
        for s in spec["syn"]:
            if s in q and len(s) > best_len:
                # reject if a disqualifying phrase is present for THIS type
                if any(nf in q for nf in spec.get("not_", [])):
                    continue
                best, best_len = key, len(s)
    return best


def _word_in(phrase, hay):
    """Word-boundary containment: 'rim' matches 'rim' but NOT 'trim'; multi-word
    phrases like 'mud flap' match as a unit."""
    return re.search(r"\b" + re.escape(phrase) + r"\b", hay) is not None


def matches_part_type(row, key):
    """True only if the product genuinely IS this part type. Word-boundary
    matched, so 'rim' never matches 'trim' and 'wheel' excludes 'fifth wheel'."""
    spec = PART_TYPES[key]
    name = row.get("name", "").lower()
    cats = " ".join(row.get("categories") or []).lower()
    hay = name + " | " + cats
    # exclusions first (a disqualifying phrase kills the match)
    if any(_word_in(nf, hay) for nf in spec.get("not_", [])):
        return False
    return any(_word_in(s, hay) for s in spec["syn"])


def part_is_accessory(name, key):
    """Accessory check that respects this type's OWN words (a tool 'box' or seat
    'cover' is the product, not an accessory)."""
    n = name.lower()
    own = set(PART_TYPES.get(key, {}).get("own_accessory", []))
    return any(w in n for w in ACCESSORY if w not in own)


# ---- fitment / attribute extraction -----------------------------------------
_MAKES = {
    "peterbilt": ["peterbilt", "pete", " pb "], "kenworth": ["kenworth", " kw "],
    "freightliner": ["freightliner", "cascadia", "century", "columbia", "coronado"],
    "volvo": ["volvo", " vnl", " vhd"], "international": ["international", "prostar",
    "lonestar", "lt625", "hx520", "durastar"], "mack": ["mack", "anthem", "pinnacle"],
    "western star": ["western star", "westernstar"], "kenworth ": ["t680", "t880",
    "w900", "t660", "t800", "t700"],
}
_SIDE = [("driver", ["driver", "(d)", " lh", "left"]),
         ("passenger", ["passenger", "(p)", " rh", "right"])]
_FINISH = [("chrome", ["chrome"]), ("black", ["black", "blackout", "blk"]),
           ("polished", ["polished", "stainless", "aluminum"])]


def fitment(row):
    """Structured attributes pulled from a product's name+description:
    makes, model hints, year range, side, finish, and whether it's LED/oversize."""
    text = (row.get("name", "") + " " + (row.get("description") or "")).lower()
    makes = sorted({m for m, kws in _MAKES.items()
                    if any(k.strip() in text for k in kws) and " " not in m[-1:]})
    years = [int(y) for y in re.findall(r"\b(19[89]\d|20[0-4]\d)\b", text)]
    yr = (min(years), max(years)) if years else None
    side = next((s for s, kws in _SIDE if any(k in text for k in kws)), None)
    finish = next((f for f, kws in _FINISH if any(k in text for k in kws)), None)
    return {
        "makes": [m for m in makes if m in _MAKES],
        "years": yr, "side": side, "finish": finish,
        "led": "led" in text, "oversize": "oversize" in text or "over size" in text,
    }


def light_types_in(text):
    """Which canonical light types are named in this text."""
    t = " " + text.lower() + " "
    found = set()
    for canon, phrase in _ALL_LIGHT_PHRASES:
        if phrase in t:
            found.add(canon)
    return found


def is_accessory(name):
    n = name.lower()
    return any(w in n for w in ACCESSORY)


def wanted_light_type(question):
    """If the question asks for a specific light type, return its canonical
    name, else None. 'led headlight' -> 'headlight'."""
    types = light_types_in(question)
    # 'light' alone is generic; only act when a specific sibling is named
    return sorted(types)[0] if len(types) == 1 else None


def matches_light_type(row, want):
    """True only if the product genuinely IS `want` - its name contains that
    type AND names no competing sibling type."""
    name = row.get("name", "").lower()
    syns = LIGHT_TYPES[want]
    if not any(s in name for s in syns):
        return False
    for canon, phrases in LIGHT_TYPES.items():
        if canon == want:
            continue
        if any(p in name for p in phrases):
            return False   # e.g. asked headlight, name says 'fog light'
    return True


# generic (non-light) type nouns where a plain name match is enough
def matches_generic(row, terms):
    hay = (" ".join(row.get("categories", [])) + " " + row.get("name", "")).lower()
    return all(t in hay for t in terms)


STOP = {
    "cheapest", "least", "expensive", "lowest", "highest", "price", "priced",
    "most", "priciest", "how", "many", "number", "of", "count", "the", "what",
    "whats", "is", "your", "you", "stock", "sell", "carry", "do", "does", "a",
    "an", "in", "have", "has", "s", "'s", "which", "that", "for", "with", "and",
    "me", "i", "need", "want", "show", "list", "give", "there", "are", "any",
    "products", "product", "item", "items", "options", "option", "available",
    "stock", "sells", "carries", "get", "got", "find", "looking", "sku", "skus",
}


def content_terms(question):
    return [w for w in re.findall(r"[a-z0-9/]+", question.lower())
            if w not in STOP and len(w) > 1]


def filter_products(rows, question):
    """Return (matched_rows, description-of-filter). Type-aware: light queries
    get sibling-exclusion + accessory-awareness; everything else falls back to
    plain term matching."""
    want = wanted_light_type(question)
    terms = content_terms(question)

    if want:
        # modifiers = content terms that aren't part of the type phrase itself
        type_words = set(re.findall(r"[a-z]+", " ".join(LIGHT_TYPES[want])))
        mods = [t for t in terms if t not in type_words]
        matched = [r for r in rows if matches_light_type(r, want)]
        # apply remaining modifiers (led, chrome, red, 4x6...) against name+cat
        for m in mods:
            matched = [r for r in matched
                       if m in (r.get("name", "") + " " +
                                " ".join(r.get("categories", []))).lower()]
        return matched, want
    else:
        if not terms:
            return [], ""
        # "most expensive thing/item/product in the catalog" = whole catalogue,
        # not a type filter on the word "thing"
        generic = {"thing", "things", "item", "items", "product", "products",
                   "stuff", "catalog", "catalogue", "everything", "anything",
                   "part", "parts", "overall", "inventory", "whole", "entire",
                   "full", "complete", "our", "store", "sell", "selling"}
        real = [t for t in terms if t not in generic]
        if not real:
            return rows, "product"
        return [r for r in rows if matches_generic(r, real)], " ".join(real)


def pick_extreme(matched, most_expensive=False):
    """Cheapest/most-expensive, preferring the actual item over accessories."""
    priced = [r for r in matched if r.get("price")]
    if not priced:
        return None, len(matched), 0
    real = [r for r in priced if not is_accessory(r.get("name", ""))]
    pool = real if real else priced
    pool.sort(key=lambda r: float(r["price"]), reverse=most_expensive)
    return pool[0], len(matched), len(priced)
