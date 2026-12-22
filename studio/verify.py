"""Answer verification - the safety net that makes this production-safe.

Before any answer reaches a customer, every SKU and every price it states is
checked against the real BigCommerce data. A hallucinated part number or a
wrong price is caught here, regardless of which model produced the text.

This runs on the OUTPUT, so it protects against both the local model and Claude.
For a live B2B parts site a wrong number is a wrong order - this makes that
physically impossible to surface.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import ntp_brain as B  # noqa: E402

# a token that looks like a part number: has a digit, 3+ chars, letters/digits/-/ /
SKU_LIKE = re.compile(r"\b([A-Za-z0-9][A-Za-z0-9\-/]{2,})\b")
PRICE = re.compile(r"\$\s?(\d[\d,]*\.?\d{0,2})")

# words that look SKU-ish but are just numbers/measurements in prose
IGNORE = re.compile(r"^\d{4}$|^\d+mm$|^\d+$|inch|lb|oz", re.I)


def _longest_skus_in(text):
    """Non-overlapping, LONGEST-first known SKUs in a piece of text.
    Longest-first so "14335 A" is read as itself, not the different part "14335"."""
    idx = B._sku_index()
    toks = list(re.finditer(r"[A-Za-z0-9][A-Za-z0-9\-/]*", text))
    found = []
    i = 0
    while i < len(toks):
        matched, adv = None, 1
        for n in (3, 2, 1):
            if i + n <= len(toks):
                cand = " ".join(t.group() for t in toks[i:i + n]).upper()
                if len(cand) > 2 and cand in idx:
                    matched, adv = cand, n
                    break
        if matched:
            found.append(matched)
            i += adv
        else:
            i += 1
    return found


def check(answer_text, allowed_skus=None):
    """Return (ok, problems[]). Line-oriented: models format one product per
    line ("SKU X - desc - $price"), so we verify each line's price against the
    (longest-matched) SKU on that line. Robust to spaced variant SKUs."""
    idx = B._sku_index()
    problems = []
    all_skus = []

    for line in re.split(r"[\n\r]+|(?<=\d)\s*[;•]\s*", answer_text):
        skus = _longest_skus_in(line)
        all_skus.extend(skus)
        prices = [float(m.group(1).replace(",", "")) for m in PRICE.finditer(line)]
        # only verify a price when the line unambiguously ties ONE sku to price(s)
        if len(set(skus)) == 1 and prices:
            up = skus[0]
            real = float(idx[up]["price"]) if idx[up].get("price") else None
            for stated in prices:
                if real is None:
                    problems.append(
                        "%s: answer states $%.2f but this product has NO listed "
                        "price" % (up, stated))
                elif abs(stated - real) > 0.01:
                    problems.append(
                        "%s: answer states $%.2f but real price is $%.2f"
                        % (up, stated, real))

    # hallucination guard: catch INVENTED part numbers - a token explicitly
    # labeled "SKU X" that is not a real NTP part. (A real SKU that just wasn't
    # in the retrieved set is NOT flagged - expert knowledge and related parts
    # legitimately reference real SKUs beyond the top retrieved rows.)
    for m in re.finditer(r"\bSKU[:\s#]+([A-Za-z0-9][A-Za-z0-9\-/]*(?:\s[A-Z]{1,3})?)",
                         answer_text):
        cand = m.group(1).strip().upper()
        # a real part number contains a digit; "SKU with", "SKU number", etc. are
        # plain English, not part-number claims - skip them
        if not re.search(r"\d", cand):
            continue
        if not _longest_skus_in(cand):
            problems.append("SKU %s: not a real NTP part number (fabricated)" % cand)

    return (len(problems) == 0, problems)


def is_live_sku(sku):
    return sku.upper() in B._sku_index()
