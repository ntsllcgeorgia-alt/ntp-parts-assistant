"""Semantic half of the brain's hybrid retrieval.

BGE embeddings for meaning-based matching, loaded from the prebuilt index.
Kept separate from ntp_brain so the keyword path still works if embeddings
are missing (graceful fallback to pure BM25).
"""
import json
import os

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import paths as _paths
KB = _paths.kb()
_EMB = None
_META = None
_MODEL = None
_TOK = None
_TORCH = None
_NP = None


def available():
    return (os.path.exists(os.path.join(KB, "embeddings.npy"))
            and os.path.exists(os.path.join(KB, "embeddings_meta.json")))


def _load():
    """Lazy-load vectors + model on first query. ~1s for the model."""
    global _EMB, _META, _MODEL, _TOK, _TORCH, _NP
    if _EMB is not None:
        return
    import numpy as np
    import torch
    from transformers import AutoModel, AutoTokenizer
    _NP, _TORCH = np, torch
    _EMB = np.load(os.path.join(KB, "embeddings.npy"))
    with open(os.path.join(KB, "embeddings_meta.json"), encoding="utf-8") as fh:
        _META = json.load(fh)
    name = _META["model"]
    _TOK = AutoTokenizer.from_pretrained(name)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    _MODEL = AutoModel.from_pretrained(name).to(dev).eval()


def rank(query, docs_by_sku):
    """Return {doc_index_in_bm25_order: semantic_score} is awkward; instead
    return a dict sku -> cosine similarity in [0,1]. Caller fuses with BM25."""
    if not available():
        return {}
    _load()
    # BGE wants an instruction prefix on the QUERY side only
    q = "Represent this sentence for searching relevant passages: " + query
    with _TORCH.no_grad():
        enc = _TOK([q], padding=True, truncation=True, max_length=512,
                   return_tensors="pt").to(_MODEL.device)
        v = _MODEL(**enc).last_hidden_state[:, 0]
        v = _TORCH.nn.functional.normalize(v, p=2, dim=1).cpu().numpy()[0]
    sims = _EMB @ v          # cosine (both already normalized)
    skus = _META["skus"]
    return {skus[i]: float(sims[i]) for i in range(len(skus))}
