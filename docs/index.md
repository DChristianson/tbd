# TBD: the TIA Benchmark Dojo

TBD asks AI models to write Atari 2600 programs, then runs each program in a cycle-accurate simulator to check what it draws. The 2600 can't store a picture: a program draws each line of the screen as the TV shows it, so a program either holds a steady picture on every frame or it doesn't.

## Reports

- **[Leaderboard](leaderboard/):** how far each model has got through the technical tiers, with every saved attempt regraded under today's checks.
- **[Tier 1 results](results.md):** can a model hold a steady frame and fill it with the colors asked for? Scores for frontier and open models, with and without reference notes and retries.
- **[Design report](reports/design1/):** seven models each drew 50 sprites of five subjects. Can a classifier tell which model drew a sprite, and can another model tell what it shows?

The code, the tasks and every saved run's method are in the [repository](https://github.com/DChristianson/tbd).

## Credits

TBD stands on other people's work, and we thank them: DASM, the assembler every program is built with; racer and its contributors, for racer-check, which checks every frame; Stella, the reference emulator; 6502.ts and its Stellerator emulator; the Atari 2600 homebrew community and the AtariAge forums, whose documents taught everyone who writes for this machine; and Metergraph and other independent testers, whose model comparisons helped choose the models we run.

## Privacy

These pages count visits with Google Analytics. When you open a page here, your browser loads Google's tag, which sends Google the page's address (without any query or hash), its title, the page you came from, and what the tag collects about any visit: browser, device, screen size, language, and a rough location that Google works out from your IP address. Google sets two first-party cookies, `_ga` and `_ga_<id>`, which hold a random ID that tells repeat visits apart and last up to two years.

Advertising is turned off: the tag's ad storage, ad user data and ad personalization settings are denied, and Google signals are off. The pages have no other trackers, and nothing on them asks for your data. The tag is in [`js/analytics.js`](https://github.com/DChristianson/tbd/blob/main/docs/js/analytics.js), and Google's own policy covers what Google does with a visit: <https://policies.google.com/privacy>.

To opt out, block `googletagmanager.com` or `google-analytics.com` (most content blockers do), or use Google's opt-out add-on: <https://tools.google.com/dlpage/gaoptout>. The pages work the same without it.
