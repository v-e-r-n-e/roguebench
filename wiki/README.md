# RogueBench wiki

Notes on what we've learned building and running RogueBench: research, measurements, live-run
diagnoses and how the site is operated. The code and the main [README](../README.md) say how
RogueBench works. These pages say what we found out and why things are the way they are.

Unless a page says otherwise, everything here was checked on 2026-12-11. Prices and model
availability change often, so check them again before relying on them.

| Page | What's in it |
|---|---|
| [Human baselines](human-baselines.md) | How many turns humans take to win each game, the strongest players, how human games score on RogueBench's scale, and where the data came from |
| [Costs](costs.md) | What a run costs on each model, what longer runs would cost, how other benchmarks compare, and the cheapest way to buy Claude tokens |
| [Providers](providers.md) | Prompt caching on each provider (measured), and each provider's API quirks |
| [Agent behaviour](agent-behaviour.md) | What we saw models do in live runs, and the harness bugs those runs exposed |
| [ADOM loop audit](adom-loops.md) | Which decisions went to menus, revisiting the cave and paging through combat messages |
| [Operations](operations.md) | Deploying, restarts, the key proxy, backups and streaming capacity |

The human-game data and the analysis script live in [`research/humans/`](../research/humans/).
