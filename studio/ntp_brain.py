"""NTP product brain - retrieval over the local catalogue, answered by the
NPU-served LLM on Lemonade.

Important distinction: the XDNA2 NPU is inference-only silicon. It cannot be
fine-tuned. So the chat model does not "learn" NTP by training - it learns by
being handed the right catalogue rows at question time. That is what this does.

Pure-python BM25: numpy/pandas DLLs are blocked by Smart App Control on this
machine, so no scientific stack.

    python ntp_brain.py "what coolant reservoir fits a Kenworth T680"
    python ntp_brain.py --search "mud flap peterbilt"      (retrieval only)
"""
import json
import math
import os
import re
import subprocess
import sys
import urllib.request
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths
KB = _paths.kb("documents.jsonl")
FULL = _paths.kb("products.jsonl")
LEMONADE = "http://localhost:13305/api/v1"
# 8B, not 3B. Verified 2026-07-24: the 3B HALLUCINATED a product distinction -
# it swapped CR4202/CR4204 descriptions and stated it as fact. The 8B got every
# price, stock level and restock date right. ~25s vs 3s, but exact-SKU and
# superlative queries bypass the model entirely, so the cost only lands on
# open-ended questions. A wrong part number is worse than a slow answer.
MODEL = "DeepSeek-R1-Distill-Llama-8B-Hybrid"
LEMONADE_CLI = os.path.expandvars(
    r"%LOCALAPPDATA%\lemonade_server\bin\lemonade.exe")

TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?", re.I)
# Truck people write sizes a dozen ways; fold the common ones together.
SYNONYMS = {
    "kw": "kenworth", "pete": "peterbilt", "pb": "peterbilt",
    "fl": "freightliner", "freightshaker": "freightliner",
    "intl": "international", "vnl": "volvo",
    "lugnut": "lug", "lednut": "led",
    "reservoir": "reservoir", "tank": "reservoir",
    "flap": "flap", "mudflap": "flap",
}


def norm(text):
    out = []
    for t in TOKEN.findall((text or "").lower()):
        out.append(SYNONYMS.get(t, t))
    return out


class BM25:
    """Standard Okapi BM25. 1835 docs - a dict index is plenty."""

    def __init__(self, docs, k1=1.5, b=0.75):
        self.docs = docs
        self.k1, self.b = k1, b
        self.tf = []
        self.df = Counter()
        self.len = []
        self.cat_tokens = []   # category words per doc, for weighted boosting
        for d in docs:
            toks = norm(d["text"])
            c = Counter(toks)
            self.tf.append(c)
            self.len.append(len(toks))
            for term in c:
                self.df[term] += 1
            self.cat_tokens.append(set(norm(d.get("cats", ""))))
        self.N = len(docs)
        self.avg = (sum(self.len) / float(self.N)) if self.N else 0.0
        self.idf = {t: math.log(1 + (self.N - n + 0.5) / (n + 0.5))
                    for t, n in self.df.items()}
        self.postings = defaultdict(list)
        for i, c in enumerate(self.tf):
            for term in c:
                self.postings[term].append(i)

    def _keyword_scores(self, query):
        """BM25 + category-intent boost. Raw scores, no normalization."""
        q = norm(query)
        qset = set(q)
        scores = defaultdict(float)
        for term in q:
            if term not in self.idf:
                continue
            idf = self.idf[term]
            for i in self.postings[term]:
                f = self.tf[i][term]
                denom = f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg)
                scores[i] += idf * (f * (self.k1 + 1)) / denom
        generic_cat = {"all", "products", "product", "new", "accessories",
                       "parts", "applications", "shop", "lighting",
                       "peterbilt", "kenworth", "freightliner", "volvo",
                       "international", "mack", "western", "star", "ford"}
        for i, cats in enumerate(self.cat_tokens):
            hit = (qset & cats) - generic_cat
            if hit:
                scores[i] += 8.0 * len(hit)
        return scores

    def search(self, query, top=6, hybrid=True):
        """Hybrid retrieval via Reciprocal Rank Fusion.

        RRF fuses by RANK, not raw score, so keyword and semantic combine
        cleanly regardless of scale - and noise words in an intent query can't
        drown a strong semantic match (the bug plain score-addition had).
        Keyword owns part numbers; semantic owns meaning; exact SKU still wins.
        """
        K = 60.0
        kw = self._keyword_scores(query)
        kw_rank = {i: r for r, (i, _) in enumerate(
            sorted(kw.items(), key=lambda kv: kv[1], reverse=True))}

        sem_rank = {}
        if hybrid:
            try:
                from studio import semantic
                if semantic.available():
                    sims = semantic.rank(query, None)
                    sku_to_idx = {(d.get("sku") or ""): i
                                  for i, d in enumerate(self.docs)}
                    ranked_sem = sorted(
                        ((sku_to_idx[s], v) for s, v in sims.items()
                         if s in sku_to_idx and v > 0.30),
                        key=lambda kv: kv[1], reverse=True)
                    sem_rank = {i: r for r, (i, _) in enumerate(ranked_sem[:100])}
            except Exception:
                pass

        fused = defaultdict(float)
        for i, r in kw_rank.items():
            fused[i] += 1.0 / (K + r)
        for i, r in sem_rank.items():
            fused[i] += 1.0 / (K + r)

        # exact SKU always floats to the top - dealers quote part numbers
        qup = query.upper()
        for i, d in enumerate(self.docs):
            sku = (d.get("sku") or "").upper()
            if sku and len(sku) > 2 and sku in qup:
                fused[i] += 1.0

        ranked = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)
        return [(self.docs[i], s) for i, s in ranked[:top]]


def load_docs():
    if not os.path.exists(KB):
        print("knowledge base missing - run tools/ntp_export.py first")
        sys.exit(1)
    docs = []
    with open(KB, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                docs.append(json.loads(line))
    return docs


def ensure_model():
    """Lemonade returns 'No model loaded' unless a model is explicitly loaded."""
    try:
        req = urllib.request.Request(LEMONADE + "/models")
        loaded = json.loads(urllib.request.urlopen(req, timeout=10).read())
    except Exception:
        print("Lemonade is not reachable at %s" % LEMONADE)
        print("Start it (1 - START AI ENGINES) and try again.")
        sys.exit(1)
    if os.path.exists(LEMONADE_CLI):
        try:
            subprocess.run([LEMONADE_CLI, "load", MODEL],
                           capture_output=True, timeout=180)
        except Exception:
            pass
    return loaded


SYSTEM = (
    "You are the National Truck Parts (NTP) catalogue assistant. NTP is a B2B "
    "heavy-duty truck parts wholesaler in Weatherford, Texas, selling to dealers "
    "- not retail consumers. NTP serves Class 8 trucks (Peterbilt, Kenworth, "
    "Freightliner, Volvo, International, Mack) - never pickups or cars.\n\n"
    "Answer ONLY from the catalogue entries provided below. Every entry is a real "
    "NTP product. Rules:\n"
    "- ALWAYS state both the SKU and the product name, even for a bare price "
    "question. Never answer with just a price.\n"
    "- Quote prices exactly as given. Never estimate or round.\n"
    "- A product only counts as a given type if its category or name says so. Do "
    "NOT call a dome light a headlight, or a bulb a lamp assembly. If none of the "
    "entries are truly the requested type, say you don't see one - do not "
    "substitute a different product.\n"
    "- If an entry has no price listed, say 'pricing not listed - contact NTP'. "
    "Never substitute another product's price.\n"
    "- If the catalogue does not contain the answer, say so plainly. Do not "
    "invent part numbers, fitments, or prices.\n"
    "- Be brief and direct. Dealers are busy."
)


FULL_KB = _paths.kb("products.jsonl")


def load_full():
    rows = []
    with open(FULL_KB, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                r = json.loads(line)
                if r.get("is_visible"):
                    rows.append(r)
    return rows


# works both as `python studio/ntp_brain.py` and as an imported package
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import product_type as PT  # noqa: E402

_SKU_INDEX = None


def _sku_index():
    global _SKU_INDEX
    if _SKU_INDEX is None:
        _SKU_INDEX = {r["sku"].upper(): r for r in load_full() if r.get("sku")}
    return _SKU_INDEX


def direct_sku_answer(question):
    """If the question names an exact SKU, answer from the record deterministically
    - never let the small model paraphrase a part number or price."""
    idx = _sku_index()
    # Some NTP SKUs contain spaces ("13945 CRE", "14066 R"). Check multi-token
    # windows and prefer the LONGEST match, so "price of 13945 CRE" resolves to
    # 13945 CRE, not the different part 13945.
    # Include '.' so dotted SKUs ("1522.5PB", "RM81-11R22.5") tokenize whole;
    # strip trailing sentence punctuation off candidates. Exact index match only,
    # so this can never create a false positive.
    toks = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-/.]*", question)
    hit = None
    for n in (3, 2, 1):
        for i in range(len(toks) - n + 1):
            cand = " ".join(toks[i:i + n]).upper().strip(".,")
            if len(cand) > 2 and cand in idx:
                hit = idx[cand]
                break
        if hit:
            break
    if not hit:
        return None
    parts = ["SKU %s: %s." % (hit["sku"], hit.get("name", ""))]
    if hit.get("price"):
        parts.append("Price: $%.2f." % float(hit["price"]))
    else:
        parts.append("Pricing not listed - contact NTP.")
    if hit.get("brand"):
        parts.append("Brand: %s." % hit["brand"])
    if hit.get("order_quantity_minimum"):
        parts.append("Min order qty: %s." % hit["order_quantity_minimum"])
    if hit.get("inventory_level") is not None:
        inv = hit["inventory_level"]
        parts.append("Inventory: %s." % inv)
        # when it's out of stock, surface NTP's restock date if we have it
        if (inv or 0) == 0 and hit.get("availability_description"):
            parts.append("Restock: %s." % hit["availability_description"])
    # NOTE: BC width/height/depth/weight are Fishbowl WAREHOUSE SHIPPING-BOX
    # values, not the product's real size - so we never surface them as product
    # dimensions. Product measurements only come from the description text.
    if hit.get("upc"):
        parts.append("UPC %s." % hit["upc"])
    cats = hit.get("categories") or []
    if cats:
        parts.append("Category: %s." % cats[0])
    if hit.get("description"):
        parts.append(hit["description"][:300])
    return " ".join(parts)


SUPERLATIVE = re.compile(
    r"\b(cheapest|least expensive|lowest price|most expensive|"
    r"highest price|priciest|how many|number of|count of)\b", re.I)


def structured_answer(question):
    """Handle cheapest/most-expensive/count deterministically over the whole
    catalogue. Returns a text answer, or None if this isn't such a question.
    Semantic retrieval CAN'T answer these - the target may not be in the top-k.
    Type-aware: 'cheapest headlight' will never return a fog light."""
    m = SUPERLATIVE.search(question)
    if not m:
        return None
    op = m.group(1).lower()

    rows = load_full()
    matched, label = PT.filter_products(rows, question)
    if not label:
        return None
    if not matched:
        return "I don't see any '%s' in the catalogue." % label

    if op in ("how many", "number of", "count of"):
        return "There are %d '%s' products in the catalogue." % (len(matched), label)

    most = op in ("most expensive", "highest price", "priciest")
    best, n_match, n_priced = PT.pick_extreme(matched, most_expensive=most)
    word = "most expensive" if most else "cheapest"
    if best is None:
        return ("There are %d '%s' products, but none have a price listed - "
                "contact NTP for pricing." % (n_match, label))
    note = ""
    if PT.is_accessory(best.get("name", "")):
        note = " (only accessories matched - no standalone unit is priced)"
    return ("The %s '%s' is SKU %s: %s at $%.2f.%s "
            "(%d matching products, %d priced.)"
            % (word, label, best["sku"], best["name"], float(best["price"]),
               note, n_match, n_priced))


def ask(question, hits):
    ctx = "\n\n".join("--- CATALOGUE ENTRY ---\n%s" % d["text"] for d, _ in hits)
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user",
             "content": "CATALOGUE ENTRIES:\n\n%s\n\nQUESTION: %s" % (ctx, question)},
        ],
        "temperature": 0.2,
        "max_tokens": 500,
    }
    req = urllib.request.Request(
        LEMONADE + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    res = json.loads(urllib.request.urlopen(req, timeout=300).read())
    return res["choices"][0]["message"]["content"]


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 1
    search_only = args[0] == "--search"
    if search_only:
        args = args[1:]
    question = " ".join(args).strip()

    # Exact SKU lookups and superlatives/counts are answered deterministically -
    # never paraphrased by the model - so part numbers and prices are exact.
    if not search_only:
        direct = direct_sku_answer(question)
        if direct:
            print("\n  [exact SKU lookup]\n")
            print(direct)
            print()
            return 0
        struct = structured_answer(question)
        if struct:
            print("\n  [structured query - computed over full catalogue]\n")
            print(struct)
            print()
            return 0

    docs = load_docs()
    index = BM25(docs)
    # list/recommendation questions need breadth, not one answer
    list_intent = bool(re.search(
        r"\b(what|which|recommend|options?|do you (have|carry|sell)|"
        r"dress up|accessor|show me|list|kinds?|types?)\b", question, re.I))
    top = 14 if list_intent else 6
    hits = index.search(question, top=top)

    if not hits:
        print("  nothing in the catalogue matched that.")
        return 1

    print("\n  retrieved %d catalogue entries:" % len(hits))
    for d, s in hits:
        print("    %-14s %6.1f  %s" % (d["sku"], s, d["text"][:74]))

    if search_only:
        return 0

    ensure_model()
    print("\n  asking %s on the NPU...\n" % MODEL)
    print(ask(question, hits))
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
