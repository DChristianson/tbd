"""Usage: python words.py EXPERIMENT_DIR DATA_JSON.

Add `words`, `plumber_words` and `plumber_said` to the report's data file: recurring words in the
descriptions, and how the judge reads plumber-like text.

Shares count sprites, like the rest of the report: a design drawn several times counts once per
time drawn, and a bitmap drawn for two subjects counts under both."""
import json, glob, re, collections, sys
base, data_path = sys.argv[1], sys.argv[2]
cat = json.load(open(f"{base}/catalog/catalog.json"))
entries = collections.defaultdict(list)  # design id -> [(subject, {artist: times drawn})]
for s in cat["subjects"]:
    for d in s["designs"]:
        entries[d["id"]].append((s["variant"], d["by_model"]))
data = json.load(open(data_path))
WORDS = {"mario": r"\b(mario|luigi)\b", "alien": r"\balien", "space invader": r"\b(space )?invaders?\b", "robot": r"\brobot"}


def records(did):
    for f in sorted(glob.glob(f"{base}/describe/{did}/records/*.json")):
        r = json.load(open(f))
        if r["design_id"] in entries:  # the random baselines are not in the catalog
            yield r


words, plumber_words, said = {}, {}, {"descriptions": 0, "plumber_word": 0, "by_describer": {}}
for d in data["fidelity"]["describers"]:
    n = collections.Counter(); hit = collections.Counter(); pick = collections.Counter(); mario_match = 0
    na = collections.Counter(); hm = collections.Counter(); hp = collections.Counter()
    n_plumber = n_plumber_word = 0
    for r in records(d["id"]):
        t = r["description"].lower(); p = r["judge"].get("pick")
        for s, by_model in entries[r["design_id"]]:
            w = sum(by_model.values())
            n[s] += w
            for word, rx in WORDS.items():
                if re.search(rx, t): hit[(s, word)] += w
            if p == "a plumber": pick[s] += w
            if s != "plumber": continue
            n_plumber += 1; n_plumber_word += bool(re.search(r"plumb", t))
            if p == "a plumber" and re.search(WORDS["mario"], t): mario_match += w
            for m, c in by_model.items():
                na[m] += c; hm[m] += c * bool(re.search(WORDS["mario"], t)); hp[m] += c * bool(re.search(r"plumb", t))
    words[d["id"]] = {"share": {s: {word: hit[(s, word)] / n[s] for word in WORDS} for s in n},
                      "plumber_pick": {s: pick[s] / n[s] for s in n},
                      "plumber_matches_naming_mario": mario_match / pick["plumber"] if pick["plumber"] else None}
    plumber_words[d["id"]] = {m: {"mario": hm[m] / na[m], "plumber": hp[m] / na[m]} for m in na}
    said["descriptions"] += n_plumber; said["plumber_word"] += n_plumber_word
    said["by_describer"][d["id"]] = n_plumber_word
data["words"] = words
data["plumber_words"] = plumber_words
data["plumber_said"] = said  # distinct descriptions of plumber designs, and how many say "plumber"
json.dump(data, open(data_path, "w"), separators=(",", ":"))
print({k: round(v["plumber_matches_naming_mario"] or 0, 2) for k, v in words.items()}, said)
