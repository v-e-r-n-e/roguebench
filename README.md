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

# Full 5-game parallel suite on any newly released model
.venv/bin/roguebench bench --games all --preset openrouter --model anthropic/claude-sonnet-4.5 --max-steps 300 --seed 42

# Public read-only spectator mode
.venv/bin/roguebench serve --host 0.0.0.0 --port 8788 --readonly

# Export static leaderboard + replays for web publishing
.venv/bin/roguebench export --out ./export
```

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

## License

MIT License. Game binaries (ADOM 3.3.3, NetHack, DCSS, Brogue CE, Angband) are downloaded at install time under their own respective licenses and are not bundled in this repository.
