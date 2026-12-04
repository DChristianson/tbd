# Tier 1 references

Two of Tier 1's references come from [racer](https://github.com/DChristianson/racer)
(private, same author), commit `b54543df61765b81d5e3fb5acf0e5eca3d2fad90`:

| Variant | From |
|---|---|
| `sweep/reference.asm` | `reference/sweep-1c.asm` |
| `sweep-bar/reference.asm` | `reference/background-1e.asm` |

The code is unchanged; the header comments were rewritten. The check files
start from racer's `.check.toml` for each, with the red-screen challenge's run settings and
VSYNC properties, and the COLUBK write timing reported but not graded.

They were written in Claude Code sessions with racer's checker available and
a person steering. They show the task can be passed; they are not eval data.

`sweep/`, `bands/` and `sweep-bar/` were copied from `tasks/archive/2026-12/t2/`, where
`sweep/` was named `canonical/`. The other six challenges were copied from
`tasks/archive/2026-12/t1/` and were written for tbd. Only comments that name a file's path
changed.
