# RogueBench

**RogueBench** is an open-source, raw-PTY terminal benchmark and live web spectator arena for evaluating LLMs and VLMs on the **Classic Five** traditional roguelikes:

| Game | Version | Grid | Deterministic Seed | What It Stress-Tests |
|---|---|---:|:---:|---|
| **ADOM** (*Ancient Domains of Mystery*) | `3.3.3` (Free ASCII) | `80×25` | No | Overworld + quests, modal UI, hunger/corruption, long-horizon survival |
| **NetHack** | `3.6.7` | `80×24` | No | Emergent item interactions, pets, secret doors, permadeath |
| **Dungeon Crawl Stone Soup (DCSS)** | `0.28.0` | `80×24` | Yes | Tactical positioning, threat triage, god abilities, escape planning |
| **Brogue CE** | `1.16` (Terminal) | `100×34` | Yes | Systemic hazards (fire/gas/water), zero-XP-grind combinatorial play |
| **Angband** | `4.2.5` (ncurses) | `80×24` | No | 100-level deep dive, town prep, endurance & risk discipline |

Unlike Gym/NLE-only wrappers (such as BALROG/MiniHack), RogueBench drives the **real, unmodified game binaries** inside accurately sized PTYs (`pyte` virtual terminal with ANSI color extraction + optional rendered PNG screenshots for VLM evaluation), records full `asciinema` `.cast` files + step-by-step reasoning traces, and streams every live agent run to a real-time web spectator arena.

---

## Features

- **Any LLM / VLM Provider:** Native support for **NVIDIA Flare** (`DeepSeek-V4.1-Flash` with `chat_template_kwargs.enable_thinking` + prefix-cached rolling context), **OpenAI-compatible** endpoints (vLLM, SGLang, OpenRouter, Fireworks, OpenAI, Ollama), **Anthropic Claude**, and **Google Gemini**.
- **True Terminal Emulation:** Preserves exact grid geometry (`80×25` for ADOM, `100×34` for Brogue CE, `80×24` for NetHack/DCSS/Angband), ANSI color hints (critical for identifying monsters/items), cursor coordinates, and reverse-video menu selections.
- **Persistent Agent Scratchpad + Stuck Detection:** Agents maintain a rolling turn history alongside persistent memory notes, plus automatic detection when a modal prompt or wall freezes the screen.
- **Live Multi-Game Web Spectator Arena:** Watch multiple agents play side-by-side in real time with authentic colored terminals, agent thoughts, thinking traces, telemetry, interactive human takeover, replay scrubbing, and a cross-game leaderboard.
- **Public-Ready:** Run with `--readonly` to expose the live spectator dashboard publicly without allowing visitors to launch or interfere with runs, or run `roguebench export` to generate static JSON leaderboard & replay bundles.

---

## Quickstart (Ubuntu / Debian x86_64 — Zero `sudo` Required)

```bash
# 1. Install Python venv + all 5 game binaries into ./runtime/
bash scripts/install_games.sh

# 2. Verify installed games and configured model presets
.venv/bin/roguebench status

# 3. Start the live web spectator arena (default port 8788)
.venv/bin/roguebench serve --host 0.0.0.0 --port 8788
```

Open `http://<host>:8788` in your browser to launch single runs or a full 5-game benchmark suite.

### CLI Benchmarking

```bash
# Single run: DeepSeek-V4.1-Flash on ADOM 3.3.3
.venv/bin/roguebench run --game adom --preset ds41-flash --max-steps 250

# One locked pilot per game (unranked)
.venv/bin/roguebench bench --games all --preset openrouter --model anthropic/claude-sonnet-4.5 --max-steps 300 --seed 42

# Public read-only spectator mode
.venv/bin/roguebench serve --host 0.0.0.0 --port 8788 --readonly

# Export static leaderboard + replays for web publishing
.venv/bin/roguebench export --out ./export
```

### Screen input and memory

Both `run` and `bench` accept these options. For a vision-capable preset, try the native screenshot first.

```bash
.venv/bin/roguebench bench --games adom --preset ds41-flash --observation image --image-scale 1 --history-window 16
```

| Option | Behavior |
|---|---|
| `--observation text` | Default. Text grid with cursor, hotkeys and color hints. |
| `--observation image` | One PNG of the current terminal. No text grid, extracted hotkeys, color hints or text diffs. Instructions, recent decisions and wiki notes remain text. |
| `--observation hybrid` | Text grid and PNG. The existing `--vision` flag selects this mode. |
| `--image-scale` | 0.5–3, default 1. ADOM renders at 736×416 by default. Scaling preserves the entire terminal. |
| `--history-window` | Maximum prior decisions, default 16. Use 0 to keep only the current turn, last-action feedback and wiki. |

When the history exceeds its limit, the runner keeps the newest half of the window. This preserves a reusable prompt prefix for several steps. The replay still retains every action. The model can request full wiki pages, so a large read can still increase input size. Only the latest screenshot is sent.

The API accepts `observation`, `image_scale` and `history_window` on runs and suites. Registered comparisons separate these settings. See the [ADOM measurements](wiki/costs.md#screen-and-history-measurements) before choosing a resolution.

### Benchmark protocol

Use `bench` for registered trials. A single trial is an unranked pilot. CLI `run`, interactive server runs, web-launched suites and legacy data remain exploratory and are excluded from the benchmark leaderboard.

```bash
# Smoke test locally without any model calls. Policies include idle, random and scripted.
.venv/bin/roguebench bench --games brogue --baseline idle --trials 2 --max-steps 300

# Cold start. Each trial gets a new agent and empty wiki.
.venv/bin/roguebench bench --games all --preset ds41-flash --trials 20 --max-steps 300 --seed 42

# Continual learning. Train a fresh agent twice before each held-out evaluation.
.venv/bin/roguebench bench --games brogue,dcss --preset ds41-flash --trials 20 --training-lives 2 --seed 42

.venv/bin/roguebench leaderboard
```

Games run concurrently within a life. Trials and lives run sequentially. Budget for `games × trials × (1 + training lives) × max steps` decisions. Each life has its own decision cap. Training lives can update a shared wiki within one trial and game. Only the final life counts toward the score. Compaction, retries and training reflections can incur extra requests. Pass `--usd-per-million INPUT OUTPUT` to estimate gross cost from reported tokens, including training. This estimate ignores cache pricing and unreported usage.

- **Seeds** — Brogue and DCSS use consecutive evaluation seeds starting at `--seed`. Each training round takes a disjoint block after the evaluation block. Other games record a null seed and receive independent runs. No seed controls provider sampling.
- **Actions** — Each decision permits up to three decoded keystrokes. Invalid output consumes a decision without sending keys. Wiki-only turns also consume decisions. Manual input, extensions, replaying a saved life and empty-response recovery calls are disabled. The harness requests 1,024 output tokens in standard mode or 6,144 in thinking mode, and temperature 0.5 where supported. Inspect the actual request settings in each trial. Provider reasoning controls vary.
- **Scoring** — [Milestone curves](roguebench/games/base.py) interpolate between game-specific depth and experience anchors. Brogue uses depth alone. A victory earns 100, progress earns up to 90, and death or leaving without winning retains 80% of progress. Idle time, raw score and gold carry no points. Raw scores may be estimates. Missing turn telemetry appears as null in trial reports. These weights are provisional and require calibration against experienced players and agents.
- **Eligibility** — The suite plan is saved before play. Only sealed suites with at least two trials and every evaluation accounted for by victory, death, leaving or exhausting the budget receive a rank. Errors and interruptions leave the suite unranked. A menu-bound agent that uses its budget legitimately scores zero. Use the `unranked` section to inspect pilots, pending suites and failures. A missing game executable fails preflight.
- **Comparisons** — Compare `rank_within_protocol` only for matching `protocol_id` values. Each suite is reported separately. The identity covers source, prompt template, scoring version, executable hashes, game set, seed schedule, memory track and budgets. Version strings are adapter declarations. Binary hashes distinguish builds. The composite equally weights the selected games. The 95% percentile bootstrap uses 2,000 resamples of whole trial indices. Paired differences are only reported for seeded games with matching protocols. Small samples can give misleadingly narrow intervals. Use repeated pilots to estimate variance before making ranking claims.

### Adding New Models

Drop a `models.json` file in the repo root (or `data/models.json`):

```json
[
  {
    "id": "my-new-model",
    "label": "New Model (OpenRouter)",
    "provider": "openai_compat",
    "base_url": "https://openrouter.ai/api/v1",
    "model": "vendor/model-name",
    "api_key_env": "OPENROUTER_API_KEY",
    "supports_vision": true,
    "default_thinking": false
  }
]
```

## Research notes

The [wiki](wiki/README.md) collects what we've learned: human baselines for each game (turns to win, top players, how human games score), what runs cost on each model, prompt caching per provider, behaviour seen in live runs, and how the site is operated. The human game records and the analysis script are in [`research/humans/`](research/humans/).

## License

MIT License. Game binaries (ADOM 3.3.3, NetHack, DCSS, Brogue CE, Angband) are downloaded at install time under their own respective licenses and are not bundled in this repository.
