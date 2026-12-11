# Providers

How each model provider handles prompt caching, measured against the real APIs, and the API
quirks that broke presets. Checked 2026-12-11.

## Prompt caching

Every step's prompt has three parts:
1. **The system prompt.** It never changes.
2. **The history.** One short user and assistant pair per recent step. It grows until
   compaction or a window eviction changes the prefix. The default window keeps at most 16 pairs.
3. **The new turn.** The step header, notes, warnings and the current screen. It changes every
   step.

So everything up to the end of the history can be a cache hit. The new turn never can. The
code is `_cache_history` and the provider calls in [`roguebench/llm.py`](../roguebench/llm.py).
Each run passes its run ID as the cache key.

### Measured

Each model played three game-shaped steps against the live APIs. The figure is the share of
each later step's prompt that was read from cache.

| Provider and model | Read from cache | How |
|---|---|---|
| Anthropic (direct), Sonnet 5.5 | 97% | `cache_control` on the system prompt and on the last history message |
| OpenRouter, `anthropic/` models | 97% | Same marks; OpenRouter passes them through |
| OpenAI gpt-5.6 and later (gpt-6.2-sol, gpt-5.6-terra) | 97% | Explicit breakpoints, below |
| OpenAI gpt-5.5, gpt-5.4-mini | 88% | Automatic; `prompt_cache_key` helps routing |
| Gemini 3.8 Flash | 64% | Implicit caching, automatic (minimum 4,096 tokens) |
| DeepSeek (own API, llm-hub) | automatic | Reported as `prompt_cache_hit_tokens` |
| OpenRouter, `deepseek/deepseek-chat` | 0% | The host OpenRouter picked doesn't cache |

### Things that weren't obvious

- **OpenAI gpt-5.6+ never hit the cache by default.**
  - On these models, the implicit breakpoint sits at the end of the latest user message,
    which here is the new screen, so nothing was ever reused.
  - Anthropic-style `cache_control` is accepted and ignored.
  - What works is `prompt_cache_options: {"mode": "explicit"}`, with
    `prompt_cache_breakpoint: {"mode": "explicit"}` on the system prompt and on the last
    content part of messages −2 and −4.
  - Both history marks are needed. OpenAI only looks for a cached prefix at marked points:
    −2 marks this step's history end (written now), and −4 marks last step's (read now).
    With only −2 it wrote every step and never read.
  - These models charge 1.25× input for cache writes. Reads cost 0.05× on gpt-6.1 and
    gpt-6.2, and 0.1× on other 5.6+ models. Writes are reported as
    `prompt_tokens_details.cache_write_tokens`.
- **Anthropic leaves cached tokens out of `input_tokens`.** Prompt size is `input_tokens +
  cache_read_input_tokens + cache_creation_input_tokens`. Before this was added back,
  compaction (which triggers on prompt size) would never have fired once caching was on.
- **One Anthropic history mark is enough,** because Anthropic looks back up to 20 blocks from a
  breakpoint for an earlier cached prefix.
- **Run records keep cache reads and writes** (`cache_read_tokens`, `cache_write_tokens`), so
  a run's real cost can be worked out afterwards.

The live check is three steps per model through the key proxy. It was a scratch script, and
its method is described in [Operations](operations.md#calling-the-real-apis-from-a-laptop).

## Provider quirks

### OpenAI

- **gpt-5 is shut down** and returns 404 "deprecated". The preset now uses gpt-6.2-sol, which is
  priced like Sonnet 5.5.
- **Newer models reject the old request fields.** They want `max_completion_tokens` instead of
  `max_tokens`, and reject `temperature`.
- **The lowest `reasoning_effort` differs by model:**

  | Models | Lowest effort |
  |---|---|
  | gpt-5, gpt-5-mini | `minimal` |
  | gpt-5.1 to gpt-5.x | `none` |
  | gpt-6 and the o-series | `low` |

  An unknown model that rejects the value gets one retry with the first value listed in the
  400 error's "Supported values are: …", and that value is remembered for the rest of the run.

### Anthropic

- **`claude-sonnet-4-5` was retired on 2026-11-30.** The preset moved to `claude-sonnet-5-5`.
- **Sonnet 5.5 rejects `thinking: {type: "disabled"}`.** It turns thinking off only with
  `{type: "between_tools"}`.
- **With thinking off, Sonnet 5.5 blocked every step.** It flagged the reply format's
  `"thought"` field as an attempt to extract its reasoning (`stop_reason: "refusal"`), and the
  game got a silent `<SPACE>` each time. The `between_tools` fix stopped this in testing.
  - A blocked step now shows in the trace with its reason, and is retried with thinking off.
  - It could still happen with thinking on. Renaming the field for every model would remove
    the risk, but that changes the shared harness and hasn't been done.

### Google

- **`gemini-2.5-flash` is no longer offered to new users.** The preset uses `gemini-3.8-flash`,
  whose price doubles on 2027-01-01.

### Accounts, as of 2026-12-11

- **Venice** has no credit (`402 Insufficient balance`). It's the admin form's default, so runs
  started with the default fail until it's topped up.
- **Fireworks** reports the account as suspended, possibly over the monthly spending limit.
- **llm-hub** (the self-hosted DeepSeek gateway) is on a private Tailscale host, so the key
  proxy can't reach it. It returned 502s for a while on 2026-12-11, which ended a run and led
  to the retry policy below.

## Retries

Model calls retry instead of ending the run:
- **Retried:** 408, 425, 429, 500, 502, 503, 504, 520–524 and 529, timeouts, and dropped
  connections.
- **Backoff:** waits of 2, 4, 8, 16, then 30 seconds, for up to 5 minutes, honouring
  `Retry-After`.
- **Not retried:** a bad key, no credit or a missing model fails at once.
- **Stopping:** stopping or suspending a run ends a wait, and abandons a call already in flight
  (`fd54d91`). See [Operations](operations.md#restarts-and-resuming-runs).
