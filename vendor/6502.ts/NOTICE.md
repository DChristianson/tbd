# 6502.ts (Stellerator)

The Atari 2600 emulator that plays generated games in the demo's game
inspector (`src/tbd/demo/static/`), in the browser. The demo server serves
this folder at `/emulator/`.

| File | What it is |
|---|---|
| `stellerator-embedded.js` | The embeddable front end. It defines `$6502.Stellerator`, which draws to a canvas and reads the keyboard. |
| `stellerator.js` | The emulation itself, loaded by the front end as a web worker. |
| `stellerator.js.LICENSE.txt` | The license notices of the libraries bundled into `stellerator.js`. |
| `LICENSE.md` | 6502.ts's license (MIT). |

## Where the files come from

6502.ts is by Christian Speckner and contributors:
<https://github.com/6502ts/6502.ts>, MIT license, version 1.1.4 in its
`package.json`.

The two scripts are built bundles. They were copied unchanged on 2026-12-06
from <https://github.com/DChristianson/vcs-lisp> at commit
`afcba255064388d0b39d92d47c49421dd6203a68`, folder `js/`, where the same
author embeds them in a web page. <https://github.com/DChristianson/tiamat>
holds identical copies. Their git blob ids, which `git hash-object` prints:

    76225c2fc2c14679cb5d4d7199fa17c927c61735  stellerator-embedded.js
    e7ba89867dd67d9bef3ca26dd27ba78972d64e18  stellerator.js

`LICENSE.md` is from the fork <https://github.com/DChristianson/6502.ts> at
commit `9c59f7d01e316a290480dd432a41cbab4e0238a9`.

Which 6502.ts commit the bundles were built from is not recorded in
vcs-lisp, so it is not known here. Before a page claims that this emulator's
picture matches the grader's (the gallery site, bead tbd-7f9.4), rebuild the
bundles from a pinned commit of the fork and run that commit through racer's
cross-check. The demo makes no such claim: its screenshots come from the
grader's own simulator, and the emulator is only for playing.

## Credits

Thanks to Christian Speckner and the 6502.ts contributors for the emulator,
and for publishing an embeddable build of it.
