"""The curriculum page: the roster and standings as one static HTML page.

    python -m tbd.curriculum.site [--out docs/leaderboard]

Reads only committed files (curriculum/models.toml, external.toml,
policy.toml and standings.json), never experiments/. It writes the page into
docs/leaderboard/, which is committed and served by GitHub Pages with the rest
of docs/. Rebuild it whenever the files it reads change; a test fails if the
committed page is out of date. The page holds scores, condition labels and
experiment names. It holds no prompts, replies, endpoints or keys, because
standings.json has none.
"""

from __future__ import annotations

import argparse
import json
from html import escape
from pathlib import Path

from tbd.curriculum import roster
from tbd.curriculum.standings import best_condition
from tbd.paths import CURRICULUM, ROOT

REPO = "https://github.com/DChristianson/tbd"
LEADERBOARD = ROOT / "docs" / "leaderboard"

CSS = """
:root { --ink:#1d1d1f; --muted:#5f6368; --line:#d9dce1; --bg:#fbfbfa; --card:#fff;
        --pass:#1a7f37; --part:#9a6700; --fail:#b42318; --none:#8c959f; }
@media (prefers-color-scheme: dark) {
  :root { --ink:#e8e8e6; --muted:#a3a7ad; --line:#3a3d42; --bg:#151618; --card:#1e2023;
          --pass:#4ac26b; --part:#d4a72c; --fail:#f47067; --none:#768390; } }
* { box-sizing: border-box; }
body { margin:0; font:15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
       color:var(--ink); background:var(--bg); }
main { max-width: 1080px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 28px; margin: 0 0 4px; }
h2 { font-size: 20px; margin: 40px 0 8px; }
h3 { font-size: 16px; margin: 24px 0 6px; }
p { max-width: 72ch; }
.muted { color: var(--muted); }
.wrap { overflow-x: auto; background: var(--card); border: 1px solid var(--line);
        border-radius: 8px; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
th, td { padding: 7px 10px; text-align: left; border-bottom: 1px solid var(--line);
         white-space: nowrap; }
th { font-weight: 600; font-size: 13px; color: var(--muted); }
tr:last-child td { border-bottom: 0; }
td.num { text-align: right; }
.tag { display:inline-block; padding: 1px 8px; border-radius: 10px; font-size: 12px;
       border: 1px solid var(--line); }
.yes { color: var(--pass); font-weight: 600; }
.s-all { color: var(--pass); font-weight: 600; }
.s-some { color: var(--part); font-weight: 600; }
.s-none { color: var(--fail); }
.s-untried { color: var(--none); }
footer { margin-top: 48px; font-size: 13px; color: var(--muted); }
"""


EMPTY = {"conditions": [], "highest_tier_met": 0}


def _model_data(data: dict, model_id: str) -> dict:
    """A model's standings; empty for one added to the roster since they were built."""
    return data["models"].get(model_id, EMPTY)


def _score(passed: int, samples: int) -> str:
    cls = "s-all" if passed == samples else "s-some" if passed else "s-none"
    return f'<span class="{cls}">{passed}&thinsp;/&thinsp;{samples}</span>'


def _table(head: list[str], rows: list[list[str]], num: set[int] = frozenset()) -> str:
    th = "".join(f"<th>{h}</th>" for h in head)
    body = "".join("<tr>" + "".join(f'<td{" class=num" if i in num else ""}>{c}</td>'
                                    for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f'<div class="wrap"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def roster_rows(cur: roster.Curriculum, data: dict) -> list[list[str]]:
    order = {s: i for i, s in enumerate(("graduated", "student", "candidate", "stopped"))}
    rows = []
    for m in sorted(cur.models, key=lambda m: (order[m.status],
                                               -_model_data(data, m.id)["highest_tier_met"],
                                               -m.tier, m.name)):
        conds = _model_data(data, m.id)["conditions"]
        best = best_condition(conds, m.tier)
        if best:
            s = best["tiers"][str(m.tier)]
            result = [f"{s['passed']} / {s['challenges']}",
                      _score(s["samples_passed"], s["samples"]), escape(best["label"]),
                      '<span class="yes">yes</span>' if s["meets_promotion"] else "no"]
        else:
            result = ['<span class="s-untried">not run</span>', "", "", ""]
        rows.append([f"<strong>{escape(m.name)}</strong>"
                     + (f'<br><span class="muted">{escape(m.note)}</span>' if m.note else ""),
                     f'<span class="tag">{m.status}</span>', str(m.tier),
                     "yes" if m.open_weights else "no", *result])
    return rows


def model_section(m: roster.Model, data: dict) -> str:
    conds = _model_data(data, m.id)["conditions"]
    if not conds:
        return ""
    out = [f'<h3 id="{escape(m.id)}">{escape(m.name)}</h3>']
    for tier in sorted({t for c in conds for t in c["tiers"]}, key=int):
        names = data["tiers"][tier]
        on = [c for c in conds if tier in c["tiers"]]
        head = ["Condition", "Tier score"] + [escape(n) for n in names]
        rows = []
        for c in on:
            s = c["tiers"][tier]
            cells = []
            for n in names:
                cell = c["challenges"].get(f"tier{tier}/{n}")
                cells.append(_score(cell["passed"], cell["samples"]) if cell
                             else '<span class="s-untried">–</span>')
            rows.append([escape(c["label"]), f"{s['passed']} / {s['challenges']}", *cells])
        out.append(f'<p class="muted">Tier {tier}: samples passed per challenge.</p>')
        out.append(_table(head, rows, num=set(range(1, len(head)))))
    return "\n".join(out)


def external_rows(cur: roster.Curriculum) -> list[list[str]]:
    names = {m.id: m.name for m in cur.models}
    return [[escape(names[e.model]), escape(e.source), e.date, str(e.tier),
             f"{e.challenges_passed} / {e.challenges}",
             f"{e.samples_per_challenge} × up to {e.attempts_per_sample}",
             "" if e.cost_usd is None else f"${e.cost_usd:.2f}", escape(e.note)]
            for e in cur.external]


def render(cur: roster.Curriculum, data: dict) -> str:
    share = f"{cur.policy['promotion']['min_share']:.0%}"
    sections = "\n".join(s for s in (model_section(m, data) for m in cur.models) if s)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TBD leaderboard: model roster and standings</title>
<script src="../js/analytics.js"></script>
<style>{CSS}</style>
</head>
<body><main>
<p class="muted"><a href="../">TBD: the TIA Benchmark Dojo</a></p>
<h1>Leaderboard: model roster and standings</h1>
<p class="muted">How far each model has got through the technical tiers of
<a href="{REPO}">tbd</a>, an evaluation of language models writing Atari 2600
programs. Updated {escape(data['generated'])}.</p>

<h2>Roster</h2>
<p>A model trains on one tier at a time. A <em>candidate</em> is waiting for
approval to train. A <em>student</em> is training. A model moves up a tier
when it passes the tier's canonical challenge and at least {share} of the
tier's challenges, where a challenge counts as passed when any of its samples
passed. The scores are from the model's best condition on its current tier.
Every saved attempt is regraded under today's checks, so older runs and newer
runs are scored by the same rules.</p>
{_table(["Model", "Status", "Tier", "Open weights", "Challenges passed",
         "Samples passed", "Best condition", "Meets promotion bar"],
        roster_rows(cur, data), num={2, 4, 5})}

<h2>By challenge</h2>
<p>Every condition a model has been run under. <em>First try</em> means one
attempt with no help. <em>Retries</em> means the model sees the checker's error
and tries again. <em>Notes</em> are short pieces of 2600 knowledge given in the
prompt, identified by the snapshot of the notes used.</p>
{sections}

<h2>Results from others</h2>
<p>Measured by others, with their own setup. They are shown for comparison and
never pooled with ours.</p>
{_table(["Model", "Source", "Date", "Tier", "Challenges passed", "Samples",
         "Cost", "Note"], external_rows(cur), num={3, 4, 6})}

<footer>
<p>Built from <a href="{REPO}/tree/main/curriculum">curriculum/</a> by
<code>python -m tbd.curriculum.site</code>. Graded by racer-check
{escape(data['toolchain']['racer_check'])} and DASM
{escape(str(data['toolchain']['dasm']))}.</p>
<p><strong>Credits.</strong> Thanks to the Atari 2600 homebrew community, whose
knowledge this work builds on; to DASM, Stella and batari Basic; to the racer
project and its contributors, whose checker grades every attempt; and to
Metergraph for independent testing.</p>
</footer>
</main></body>
</html>
"""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--curriculum", type=Path, default=CURRICULUM)
    p.add_argument("--out", type=Path, default=LEADERBOARD)
    args = p.parse_args(argv)
    cur = roster.load(args.curriculum)
    data = json.loads((args.curriculum / "standings.json").read_text())
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "index.html").write_text(render(cur, data))
    (args.out / "standings.json").write_text(json.dumps(data, indent=1) + "\n")
    print(f"wrote {args.out}/index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
