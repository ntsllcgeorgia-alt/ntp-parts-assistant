"""Embed every catalogue document with BGE-small so the brain can match on
MEANING, not just words. Runs on the RTX 5080 via transformers (no
sentence-transformers dependency, so ComfyUI's packages stay untouched).

Output: knowledge/embeddings.npy (float32 N x 384) + embeddings_meta.json
(sku order). One-time build; re-run when the catalogue changes.
"""
import json
import os
import sys
import time

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

_KBDIR = os.environ.get("NTP_KB", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "knowledge"))
KB = os.path.join(_KBDIR, "documents.jsonl")
OUT = _KBDIR
MODEL = "BAAI/bge-small-en-v1.5"

docs = [json.loads(l) for l in open(KB, encoding="utf-8") if l.strip()]
print("documents: %d" % len(docs))

dev = "cuda" if torch.cuda.is_available() else "cpu"
print("device: %s" % dev)
print("loading %s ..." % MODEL)
tok = AutoTokenizer.from_pretrained(MODEL)
model = AutoModel.from_pretrained(MODEL).to(dev).eval()


@torch.no_grad()
def embed(texts, batch=64):
    out = []
    for i in range(0, len(texts), batch):
        chunk = texts[i:i + batch]
        enc = tok(chunk, padding=True, truncation=True, max_length=512,
                  return_tensors="pt").to(dev)
        hidden = model(**enc).last_hidden_state[:, 0]      # BGE uses CLS pooling
        hidden = torch.nn.functional.normalize(hidden, p=2, dim=1)
        out.append(hidden.cpu().numpy().astype("float32"))
        sys.stdout.write("\r  embedded %d/%d" % (min(i + batch, len(texts)), len(texts)))
        sys.stdout.flush()
    print()
    return np.vstack(out)


t0 = time.time()
vecs = embed([d["text"] for d in docs])
print("embedded %d docs in %.1fs -> %s" % (len(docs), time.time() - t0, str(vecs.shape)))

np.save(os.path.join(OUT, "embeddings.npy"), vecs)
with open(os.path.join(OUT, "embeddings_meta.json"), "w", encoding="utf-8") as fh:
    json.dump({"model": MODEL, "skus": [d["sku"] for d in docs],
               "ids": [d["id"] for d in docs]}, fh)
print("saved embeddings.npy (%.1f MB) + meta" %
      (os.path.getsize(os.path.join(OUT, "embeddings.npy")) / 1024 / 1024))
