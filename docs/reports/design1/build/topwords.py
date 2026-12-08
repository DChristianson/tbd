"""Usage: python topwords.py EXPERIMENT_DIR DATA_JSON.

Add `topwords` to report/data.json: per describer and subject, the words most descriptions use.

A word counts once per description. Function words and the describers' boilerplate are dropped:
the boilerplate is any word in at least 25% of a describer's descriptions of every subject."""
import json, glob, re, collections, sys
base, data_path = sys.argv[1], sys.argv[2]
cat = json.load(open(f"{base}/catalog/catalog.json"))
entries = collections.defaultdict(list)  # design id -> [(subject, {artist: times drawn})]; a bitmap drawn for two subjects is in both
for s in cat["subjects"]:
    for d in s["designs"]:
        entries[d["id"]].append((s["variant"], d["by_model"]))
data = json.load(open(data_path))
STOP = set("""a an the and or of with in on to it its is this that be as at by for from into like
looks look resembling resembles possibly perhaps likely appears appear seems which has have two one
there are its it's sprite pixel pixelated art image depicts depicting shows showing shown represents
simple tiny small single color colour black white figure character sprite's s
found those similar""".split())
NORM = {"space-invaders": "space invader", "space-invader": "space invader", "space-invader-style": "space invader", "invader": "space invader", "invaders": "space invader", "eye": "eyes", "antenna": "antennae", "antenna-like": "antennae"}
def ranked(counter):
    """Most frequent first; ties alphabetically, so a rebuild gives the same order."""
    return sorted(counter.items(), key=lambda wc: (-wc[1], wc[0]))

out = {}
for d in data["fidelity"]["describers"]:
    n = collections.Counter(); df = collections.defaultdict(collections.Counter)
    na = collections.Counter(); dfa = collections.defaultdict(collections.Counter)  # per (subject, artist), weighted by times drawn
    for f in sorted(glob.glob(f"{base}/describe/{d['id']}/records/*.json")):
        r = json.load(open(f))
        words = set(re.findall(r"[a-z][a-z'-]+", r["description"].lower().replace("space invader", "space-invader")))
        ws = {NORM.get(w, w) for w in words} - STOP
        for s, by_model in entries.get(r["design_id"], []):  # the random baselines are not in the catalog
            n[s] += 1
            for w in ws: df[s][w] += 1
            for m, c in by_model.items():
                na[(s, m)] += c
                for w in ws: dfa[(s, m)][w] += c
    boiler = {w for w in df[next(iter(n))] if all(df[s][w] / n[s] >= 0.25 for s in n)}
    out[d["id"]] = {"boilerplate": sorted(boiler),
                    "subjects": {s: [[w, c / n[s]] for w, c in ranked(df[s]) if w not in boiler][:12] for s in n},
                    "artists": {s: {m: [[w, c / na[(s, m)]] for w, c in ranked(dfa[(s, m)]) if w not in boiler][:5] for (s2, m) in na if s2 == s} for s in n}}
data["topwords"] = out
json.dump(data, open(data_path, "w"), separators=(",", ":"))
for k, v in out.items():
    print("==", k, "boilerplate:", v["boilerplate"])
    for s, ws in v["subjects"].items(): print(f"  {s:9s}", ", ".join(f"{w} {100*x:.0f}" for w, x in ws))
