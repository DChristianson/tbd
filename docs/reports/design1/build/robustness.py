"""Usage: python robustness.py EXPERIMENT_DIR DATA_JSON.

Add `robust` to the report's data file: three checks on how far the headline scores hold.

1. Held-out subject (authorship). Train on four subjects and test on the fifth, so the classifier
   names the artist of a subject it has never seen. The classifier is the authorship tool's: a
   logistic regression on the 128 pixels as written.
2. Humanlike (fidelity). Person, plumber and robot are all humanlike figures, and a description
   such as "a small humanoid figure with a cap" does not say which one is meant. Here a sprite of
   any of the three counts as recognised when the judge picks any of the three. Crabs and frogs
   still need their own subject.
3. Per distinct design (fidelity). The headline counts every sprite, so a design an artist drew
   many times counts many times. Here each distinct design counts once per artist.
"""
import collections, glob, json, sys, warnings
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

from tbd.eval.authorship import features
from tbd.eval.catalog import load_designs

warnings.simplefilter("ignore")
base, data_path = Path(sys.argv[1]), Path(sys.argv[2])
data = json.loads(data_path.read_text())
ids = [m["id"] for m in data["models"]]

# 1. Held-out subject
ds = load_designs(data["sources"])
y = np.array([d.model for d in ds]); subj = np.array([d.variant for d in ds])
X = np.array([features(d.rows) for d in ds], dtype=float)
held = {}
correct = collections.Counter(); total = collections.Counter()
for s in sorted(set(subj)):
    tr, te = subj != s, subj == s
    pred = LogisticRegression(max_iter=2000).fit(X[tr], y[tr]).predict(X[te])
    held[str(s)] = float((pred == y[te]).mean())
    for m, p in zip(y[te], pred):
        total[str(m)] += 1; correct[str(m)] += bool(p == m)
heldout = {"subjects": held, "mean": float(np.mean(list(held.values()))),
           "per_model": [correct[m] / total[m] for m in ids], "chance": 1 / len(ids)}

# 2 and 3. Fidelity, re-scored from the saved records
TEXT = {"canonical": "a person", "crab": "a crab", "frog": "a frog", "plumber": "a plumber", "robot": "a robot"}
HUMAN = {"canonical", "plumber", "robot"}
HUMAN_PICKS = {TEXT[s] for s in HUMAN}
cat = json.loads((base / "catalog/catalog.json").read_text())
entries = collections.defaultdict(list)  # design id -> [(subject, {artist: times drawn})]
for s in cat["subjects"]:
    for d in s["designs"]:
        entries[d["id"]].append((s["variant"], d["by_model"]))

fid = {}
for d in data["fidelity"]["describers"]:
    # [numerator, denominator] per artist, for each way of counting
    acc = {k: collections.defaultdict(lambda: [0, 0]) for k in ("exact", "humanlike", "exact_design", "humanlike_design")}
    for f in sorted(glob.glob(str(base / "describe" / d["id"] / "records" / "*.json"))):
        r = json.loads(Path(f).read_text())
        pick = r["judge"].get("pick")
        for s, by_model in entries.get(r["design_id"], []):  # the random baselines are not in the catalog
            exact = pick == TEXT[s]
            human = exact or (s in HUMAN and pick in HUMAN_PICKS)
            for m, c in by_model.items():
                for key, ok, w in (("exact", exact, c), ("humanlike", human, c),
                                   ("exact_design", exact, 1), ("humanlike_design", human, 1)):
                    acc[key][m][0] += w * ok; acc[key][m][1] += w
    fid[d["id"]] = {k: [v[m][0] / v[m][1] for m in ids] for k, v in acc.items()}
    # The per-sprite exact score must reproduce the describe tool's own summary (rounded to 6 places).
    for m, x in zip(ids, fid[d["id"]]["exact"]):
        assert abs(x - d["artists"][m]["judge"]) < 1e-5, (d["id"], m, x, d["artists"][m]["judge"])

data["robust"] = {"heldout": heldout, "fidelity": fid}
data_path.write_text(json.dumps(data, separators=(",", ":")))
print("held-out subject:", {k: round(v, 3) for k, v in held.items()}, "mean", round(heldout["mean"], 3))
for did, v in fid.items():
    print(did)
    for m, *xs in zip(ids, *(v[k] for k in ("exact", "humanlike", "exact_design", "humanlike_design"))):
        print(f"  {m:28s}", "  ".join(f"{x:.3f}" for x in xs))
