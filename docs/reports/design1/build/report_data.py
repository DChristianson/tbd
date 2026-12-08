"""Start the report's data file: the catalog and authorship results.
Usage: python report_data.py EXPERIMENT_DIR DATA_JSON  (EXPERIMENT_DIR is experiments/design1-all)."""
import json, sys
from pathlib import Path
base, data_path = Path(sys.argv[1]), Path(sys.argv[2])
cat = json.loads((base / "catalog/catalog.json").read_text())
auth = json.loads((base / "authorship/authorship.json").read_text())
runs = {r["name"]: r for r in auth["runs"]}
MODELS = [("claude-haiku-5-5", "Haiku 5.5", "Anthropic"), ("claude-sonnet-5-5", "Sonnet 5.5", "Anthropic"),
          ("claude-opus-5-5", "Opus 5.5", "Anthropic"), ("openai/gpt-6.2-sol", "Sol 6.2", "OpenAI"),
          ("google/gemini-4-argon", "Gemini 4 Argon", "Google"), ("x-ai/grok-4.7", "Grok 4.7", "xAI"),
          ("moonshotai/kimi-k2.7-code", "Kimi K2.7 Code", "Moonshot")]
ids = [m[0] for m in MODELS]
LABEL = {"canonical": "Person", "crab": "Crab", "frog": "Frog", "plumber": "Plumber", "robot": "Robot"}
ORDER = ["canonical", "crab", "frog", "plumber", "robot"]

def conf(run):
    lab = run["confusion"]["labels"]; m = run["confusion"]["matrix"]
    idx = [lab.index(i) for i in ids]
    return [[m[r][c] for c in idx] for r in idx]

def acc(run):
    return {"all": run["accuracy"], "chance": run["chance"],
            "per_model": [run["per_author"][i]["accuracy"] for i in ids], "confusion": conf(run),
            "folds": run["folds_used"], "samples": run["samples"], "distinct": run["distinct_designs"]}

pooled = runs["models/as_written"]
out = {"models": [{"id": i, "name": n, "maker": mk} for i, n, mk in MODELS],
       "sources": auth["sources"], "folds": auth["folds"], "seed": auth["seed"],
       "pooled": acc(pooled), "pooled_normalized": runs["models/normalized"]["accuracy"],
       "subjects": []}
by_sub = {s["variant"]: s for s in cat["subjects"]}
for v in ORDER:
    s = by_sub[v]
    own = runs[f"models/as_written/design1/{v}"]
    pooled_sub = next(x for x in pooled["per_subject"] if x["variant"] == v)
    designs = []
    for d in s["designs"]:
        designs.append({"rows": d["rows"], "n": d["count"],
                        "by": [d["by_model"].get(i, 0) for i in ids],
                        "name": {i: (d["names"].get(i) or [None])[0] for i in ids if d["names"].get(i)}})
    out["subjects"].append({
        "id": v, "label": LABEL[v], "prompt": "a " + ("person" if v == "canonical" else v),
        "samples": s["samples"], "distinct": s["distinct"], "shared": s["shared"],
        "diversity": [s["models"][i] for i in ids],
        "pooled_acc": pooled_sub["accuracy"],
        "own": acc(own),
        "own_normalized": runs[f"models/normalized/design1/{v}"]["accuracy"],
        "pooled_normalized": next(x for x in runs["models/normalized"]["per_subject"]
                                  if x["variant"] == v)["accuracy"],
        "designs": designs})
data_path.write_text(json.dumps(out, separators=(",", ":")))
print(len(json.dumps(out)) // 1024, "KB")
