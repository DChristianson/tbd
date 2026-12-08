"""Add the featured example designs, with every description, to the report's data file.
Usage: python featured.py EXPERIMENT_DIR DATA_JSON  (EXPERIMENT_DIR is experiments/design1-all)."""
import json, glob, sys
from pathlib import Path
from tbd.eval.catalog import design_id
base, data_path = Path(sys.argv[1]), Path(sys.argv[2])
data = json.loads(data_path.read_text())
cat = json.loads((base / "catalog/catalog.json").read_text())
info = {d["id"]: (s["variant"], d) for s in cat["subjects"] for d in s["designs"]}
DS = [d["id"] for d in data["fidelity"]["describers"]]
FEATURE = {"opus_person": "dc1e726b979f", "sonnet_frog": "a1a58da46693",
           "opus_crab": "705b8776ac8d", "grok_plumber": "c75a3127f84a"}
feat = {}
for name, i in FEATURE.items():
    subj, d = info[i]
    by = {}
    for did in DS:
        recs = sorted((json.loads(Path(f).read_text()) for f in glob.glob(str(base / "describe" / did / "records" / f"{i}.r*.json"))), key=lambda r: r["repeat"])
        by[did] = [{"text": r["description"], "pick": r["judge"]["pick"]} for r in recs]
    feat[name] = {"id": i, "subject": subj, "rows": d["rows"], "count": d["count"], "by_model": d["by_model"],
                  "names": d["names"], "descriptions": by}
data["featured"] = feat
data_path.write_text(json.dumps(data, separators=(",", ":")))
print({k: (v["subject"], v["count"], {d.split("-")[0]: sum(x["pick"] == {"canonical": "a person"}.get(v["subject"], "a " + v["subject"]) for x in v["descriptions"][d]) for d in DS}) for k, v in feat.items()})
