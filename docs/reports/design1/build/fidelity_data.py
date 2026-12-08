"""Add the fidelity results (EXPERIMENT_DIR/describe) to the report's data file.
Usage: python fidelity_data.py EXPERIMENT_DIR DATA_JSON  (EXPERIMENT_DIR is experiments/design1-all)."""
import json, glob, sys
from collections import Counter, defaultdict
from pathlib import Path
base, data_path = Path(sys.argv[1]), Path(sys.argv[2])
data = json.loads(data_path.read_text())
ids = [m["id"] for m in data["models"]]
cat = json.loads((base / "catalog/catalog.json").read_text())
subj_of = {d["id"]: s["variant"] for s in cat["subjects"] for d in s["designs"]}
D = base / "describe"
DESCR = [("anthropic-claude-haiku-5-5", "Claude Haiku 5.5", "Anthropic"),
         ("openai-compat-google-gemini-3.1-flash-lite", "Gemini 3.1 Flash Lite", "Google"),
         ("ollama-mistral-small3.2", "Mistral Small 3.2", "Mistral")]
SUBJ = [s["id"] for s in data["subjects"]]
TEXT = {"canonical": "a person", "crab": "a crab", "frog": "a frog", "plumber": "a plumber", "robot": "a robot"}
fid = {"describers": [], "options": None, "judge": "phi4 (Microsoft), via Ollama", "embed": "nomic-embed-text",
       "repeats": 3}
records = {}
for did, name, maker in DESCR:
    s = json.loads((D / did / "summary.json").read_text())
    fid["options"] = s["options"]
    authors = s["authors"]
    entry = {"id": did, "name": name, "maker": maker,
             "artists": {}, "random": {k: authors["random"][k] for k in ("judge_correct", "judge_correct_ci95", "cosine")}}
    for a in ids:
        v = authors[a]
        entry["artists"][a] = {
            "judge": v["judge_correct"], "ci": v["judge_correct_ci95"], "cosine": v["cosine"],
            "subjects": {k.split("/")[1]: {"judge": x["judge_correct"], "cosine": x["cosine"]} for k, x in v["subjects"].items()}}
    # how the judge read each subject, over the model artists' sprites (sample x repeat)
    conf = {sid: Counter() for sid in SUBJ}
    for a in ids:
        for subj_text, picks in authors[a]["confusion"].items():
            sid = next(k for k, t in TEXT.items() if t == subj_text)
            conf[sid].update(picks)
    entry["confusion"] = {sid: dict(c) for sid, c in conf.items()}
    fid["describers"].append(entry)
    recs = defaultdict(list)
    for f in sorted(glob.glob(str(D / did / "records" / "*.json"))):
        r = json.loads(Path(f).read_text())
        recs[r["design_id"]].append(r)
    records[did] = recs
# examples: each artist's three most-drawn designs per subject, every describer's three descriptions
ex = {}
for s in data["subjects"]:
    sid = s["id"]
    rows = []
    designs = s["designs"]
    for mi, a in enumerate(ids):
        mine = sorted([d for d in designs if d["by"][mi]], key=lambda d: -d["by"][mi])[:3]
        for d in mine:
            key = "/".join(d["rows"])
            from tbd.eval.catalog import design_id
            i = design_id(key)
            out = {"artist": mi, "rows": d["rows"], "n": d["by"][mi], "id": i, "by": {}}
            for did, _, _ in DESCR:
                rs = sorted(records[did].get(i, []), key=lambda r: r["repeat"])
                out["by"][did] = [{"text": r["description"], "pick": r["judge"]["pick"],
                                   "cos": round(r["embed"]["cosine"][TEXT[sid]], 3),
                                   "best": max(r["embed"]["cosine"], key=r["embed"]["cosine"].get)} for r in rs]
            rows.append(out)
    ex[sid] = rows
fid["examples"] = ex
fid["path"] = "experiments/design1-all/describe/<describer>/records/<design-id>.r<repeat>.json"
data["fidelity"] = fid
data_path.write_text(json.dumps(data, separators=(",", ":")))
print(len(json.dumps(data)) // 1024, "KB;", sum(len(v) for v in ex.values()), "example designs")
