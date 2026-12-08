"""Can the artist be told from a sprite's dimensions alone? Same grouped CV as tbd.eval.authorship.

Also: among sprites of one cropped height, how well do the pixels alone name the artist?
Adds `dims` to the report's data file.
Usage: python dims.py EXPERIMENT_DIR DATA_JSON  (EXPERIMENT_DIR is experiments/design1-all)."""
import json, sys
from pathlib import Path
from collections import Counter, defaultdict
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.pipeline import make_pipeline
from tbd.eval.catalog import load_designs, normalize
from tbd.eval.authorship import fold_assignments, features

base, data_path = Path(sys.argv[1]), Path(sys.argv[2])
data = json.loads(data_path.read_text())
ds = load_designs(data["sources"])  # the folders the authorship score read, relative to the repository root
models = sorted({d.model for d in ds})

def dims(d):
    c = normalize(d.rows)
    return {"h_written": len(d.rows), "h": len(c), "w": len(c[0]), "px": sum(r.count("1") for r in c),
            "top": next(i for i, r in enumerate(d.rows) if "1" in r)}

def cv(dsub, make_X, model_fn, folds=5, seed=42):
    y = np.array([d.model for d in dsub]); X = make_X(dsub)
    fold = np.array(fold_assignments(dsub, folds, seed)); pred = np.empty(len(dsub), dtype=object)
    for k in range(folds):
        te, tr = fold == k, fold != k
        if not te.any(): continue
        m = model_fn(); m.fit(X[tr], y[tr]); pred[te] = m.predict(X[te])
    return float(np.mean(pred == y))

def lr(): return LogisticRegression(max_iter=3000)
def onehot(cols):
    def f(dsub): return np.array([[dims(d)[c] for c in cols] for d in dsub])
    return f
def X_height(dsub): return np.array([[dims(d)["h"]] for d in dsub])
def X_hw(dsub): return np.array([[dims(d)["h"], dims(d)["w"]] for d in dsub])
def X_all(dsub): return np.array([[dims(d)[k] for k in ("h_written", "h", "w", "px", "top")] for d in dsub])
def X_pix(dsub): return np.array([features(d.rows) for d in dsub], dtype=float)

cat_lr = lambda: make_pipeline(OneHotEncoder(handle_unknown="ignore"), LogisticRegression(max_iter=3000))
num_lr = lambda: make_pipeline(StandardScaler(), LogisticRegression(max_iter=3000))

out = {"models": models, "pooled": {}, "subjects": {}, "height": {}}
out["pooled"] = {"height": cv(ds, X_height, cat_lr), "height_width": cv(ds, X_hw, cat_lr),
                 "dims": cv(ds, X_all, num_lr), "chance": 1 / len(models)}
for subj in sorted({d.variant for d in ds}):
    sub = [d for d in ds if d.variant == subj]
    out["subjects"][subj] = {"height": cv(sub, X_height, cat_lr), "height_width": cv(sub, X_hw, cat_lr),
                             "dims": cv(sub, X_all, num_lr)}
    out["height"][subj] = {m: dict(sorted(Counter(dims(d)["h"] for d in sub if d.model == m).items())) for m in models}
out["height_all"] = {m: dict(sorted(Counter(dims(d)["h"] for d in ds if d.model == m).items())) for m in models}
out["written_all"] = {m: dict(sorted(Counter(dims(d)["h_written"] for d in ds if d.model == m).items())) for m in models}
# The most common cropped height: there, height can't help, so this tests the pixels alone.
SAME = 12
same = [d for d in ds if dims(d)["h"] == SAME]
authors = sorted({d.model for d in same})
counts = Counter(d.model for d in same)
major = max(counts, key=counts.get)
out["same_height"] = {"height": SAME, "samples": len(same), "accuracy": round(cv(same, X_pix, lr), 4),
                      "chance": round(1 / len(authors), 4), "authors": authors, "excluded": {},
                      "majority": {"author": major, "accuracy": round(counts[major] / len(same), 4)}}
data["dims"] = out
data_path.write_text(json.dumps(data, separators=(",", ":")))
print(json.dumps(out["pooled"]), "\n", {k: {kk: round(vv, 3) for kk, vv in v.items()} for k, v in out["subjects"].items()})
for m in models:
    h = out["height_all"][m]; n = sum(h.values()); mean = sum(k * v for k, v in h.items()) / n
    top = max(h, key=h.get)
    print(f"{m:28s} mean cropped height {mean:5.2f}, most common {top} ({h[top]/n:.0%}), written heights {out['written_all'][m]}")
