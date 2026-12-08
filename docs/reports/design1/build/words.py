"""Usage: python words.py EXPERIMENT_DIR DATA_JSON.

Add `words` to report/data.json: recurring words in descriptions, and how the judge reads plumber-like text."""
import json, glob, re, collections, sys
base, data_path = sys.argv[1], sys.argv[2]
cat = json.load(open(f"{base}/catalog/catalog.json"))
subj_of = {d["id"]: s["variant"] for s in cat["subjects"] for d in s["designs"]}
data = json.load(open(data_path))
WORDS = {"mario": r"\b(mario|luigi)\b", "alien": r"\balien", "space invader": r"\b(space )?invaders?\b", "robot": r"\brobot"}
out = {}
for d in data["fidelity"]["describers"]:
    n = collections.Counter(); hit = collections.Counter(); pick = collections.Counter(); mario_match = 0
    for f in glob.glob(f"{base}/describe/{d['id']}/records/*.json"):
        r = json.load(open(f)); s = subj_of.get(r["design_id"])
        if s is None: continue
        t = r["description"].lower(); p = r["judge"].get("pick"); n[s] += 1
        for w, rx in WORDS.items():
            if re.search(rx, t): hit[(s, w)] += 1
        if p == "a plumber": pick[s] += 1
        if s == "plumber" and p == "a plumber" and re.search(WORDS["mario"], t): mario_match += 1
    out[d["id"]] = {"share": {s: {w: hit[(s, w)] / n[s] for w in WORDS} for s in n},
                    "plumber_pick": {s: pick[s] / n[s] for s in n},
                    "plumber_matches_naming_mario": mario_match / pick["plumber"] if pick["plumber"] else None}
data["words"] = out
# Plumber sprites, per describer and artist: the share of descriptions naming Mario (or Luigi), and
# the share using the word plumber. A design drawn several times counts once per time drawn.
by_model = {d["id"]: d["by_model"] for s in cat["subjects"] for d in s["designs"]}
pw = {}
for d in data["fidelity"]["describers"]:
    n = collections.Counter(); hm = collections.Counter(); hp = collections.Counter()
    for f in glob.glob(f"{base}/describe/{d['id']}/records/*.json"):
        r = json.load(open(f))
        if subj_of.get(r["design_id"]) != "plumber": continue
        t = r["description"].lower()
        for m, c in by_model[r["design_id"]].items():
            n[m] += c; hm[m] += c * bool(re.search(r"\b(mario|luigi)\b", t)); hp[m] += c * bool(re.search(r"plumb", t))
    pw[d["id"]] = {m: {"mario": hm[m] / n[m], "plumber": hp[m] / n[m]} for m in n}
data["plumber_words"] = pw
json.dump(data, open(data_path, "w"), separators=(",", ":"))
print({k: round(v["plumber_matches_naming_mario"] or 0, 2) for k, v in out.items()})
