# Costs

What RogueBench runs cost, how other benchmarks compare, and where to get cheaper tokens. The
prices are list prices checked on 2026-12-11.

## Screen and history measurements

The local DeepSeek V4.1 Flash service reported the following prompt counts for eight saved ADOM 3.3.3 screens from run `adom-1211-150516-98dbb158fcc5`. The task was to read current HP, maximum HP, level and XP. A match required all four numbers. The counts include the same short question in each mode. One additional sampled screen lacked a visible status line and was skipped.

| Screen input | Mean input tokens | Exact matches |
|---|---:|---:|
| Text | 474 | 8/8 |
| PNG 368×208 | 242 | 6/8 |
| PNG 552×312 | 242 | 4/8 |
| PNG 736×416 | 242 | 8/8 |
| PNG 1104×624 | 472 | 8/8 |
| Text and PNG 736×416 | 666 | 8/8 |

Native resolution worked best for this small reading test at the lowest observed image token count. Gameplay quality and other providers need separate evaluation.

The original decision 300 used 40,865 input tokens. Reconstructing that decision with the saved actions and wiki, a 16-turn cap, and shorter prompts took 2,015 tokens in text mode or 1,342 in native image mode. The block eviction policy left 11 prior turns at that point. With an eight-turn cap the counts were 1,337 and 849. These are single-prompt measurements. A separate live 24-decision image pilot reached the overworld and used 20,348 input tokens in total.

## Where the money goes

The context sent again on every step is almost the whole bill. Output and step count matter
much less.

**The reference run.** The 956-step DeepSeek ADOM run `adom-1211-063421-c93f` sent 63.6M input
tokens and got back 98K output tokens. That's about 66K tokens of input per step, because the
compaction threshold (500K tokens) was never reached and the whole history went with every
step. Earlier runs compacted every 24 turns and sent about 2–3K tokens per step.

**Controls for longer runs**

The default history now holds at most 16 decisions. Larger windows trade more context for higher input counts. The following historical estimates describe runs before the window was enforced.

- **Prompt caching.** Between history evictions or compactions the history only grows, so nearly all of each prompt
  can be billed as a cache read, at 5–10% of the input price. RogueBench has cached on every
  provider that supports it since `3661f27`; see [Providers](providers.md).
- **The compaction threshold.** A lower threshold is cheaper but changes the benchmark: a model
  that keeps 500K tokens of history remembers more than one that keeps 32K. Use the same
  threshold for every model.

## What a run costs

These are estimates for the reference run's token counts (63.6M in, 98K out, thinking off) at
list prices, without and with caching:

| Model | Without caching | With caching |
|---|---|---|
| GPT-6.2 Astra | ~$530 | ~$49 |
| Grok 4.7 | ~$128 | ~$36 |
| Opus 5.5 | ~$256 | ~$25 |
| Gemini 3.8 Flash | ~$48 | ~$10–20 (doubles on 2027-01-01) |
| Sonnet 5.5 / GPT-6.2 Sol | ~$128 | ~$12 |
| DeepSeek V4 Flash (own API) | ~$19 | ~$1 |
| GPT-6 Luna | ~$6 | ~$1 |

Notes:
- **Thinking** adds output tokens: about $5–10 per run on Sonnet-priced models, more on Astra.
- **A suite of 8 models**, with 5 runs each of 1,000 steps, comes to about $800. Roguelikes are
  very random, so each model needs several runs before its ranking means much.
- **Long-context price tiers.** A 500K threshold lets prompts cross them: OpenAI Astra charges
  more above 272K tokens, and Grok bills the whole request at double rates above 200K. A
  threshold of about 200K for every model avoids both.

### Winning-length runs

[Human wins take 18k–122k turns](human-baselines.md), so a run that could win is tens of
thousands of steps. With caching, the cost per step depends mostly on how big the history gets
before compaction.

Estimated cost per 10,000 steps, thinking off:

| Compaction threshold | Sonnet 5.5 | Opus 5.5 |
|---|---|---|
| 500K tokens (historical unbounded history) | ~$320 | ~$650 |
| 100K | ~$125 | ~$250 |
| 32K | ~$90 | ~$180 |

The model behind these numbers:
- Each step adds about 3K new tokens (the screen and notes), billed at the input price.
- The cached history averages half the threshold, billed at the cache-read price.
- Thinking on adds roughly $50–100 per 10,000 steps on Sonnet.

Time is the other cost. At 3–9 seconds a step, 50,000 steps take 2–5 days.

## Other benchmarks

What a full evaluation of one model costs elsewhere:

| Benchmark | Cost |
|---|---|
| **RogueBench**, one 1,000-step run (cached) | **~$1–50** |
| SWE-bench Verified, full run | ~$18 for GPT-5-mini; capped at $3 a task |
| Terminal-Bench 2.1, full run (89 tasks) | ~$30–140 |
| HAL τ-bench Airline, 50 tasks | $0.31 (Gemini 2.0 Flash) to $180 (Opus 4.1) |
| Vending-Bench 2, one run (no caching) | median ~$147; ~$6 to ~$1,500 |
| ARC-AGI-3, 55 games | ~$230 (GPT-6 Luna) to $29,500 (GPT-6.2 Astra) |
| GAIA / MLE-bench / PaperBench, one frontier run | ~$2,800 / ~$5,500 / ~$9,500 |
| HAL, 9 models × 9 benchmarks | ~$40,000 total |

A single RogueBench run is cheap by these standards. The cost comes from needing several runs
per model, and from long runs. BALROG, Claude Plays Pokémon, Gemini Plays Pokémon and METR
publish no cost figures. The BALROG paper only says its NetHack runs were limited "due to
budget constraints".

### How long-running benchmarks get paid for

- **The labs.** Anthropic runs Claude Plays Pokémon itself. Labs also give research credits,
  or free access to benchmarks they want to appear on, since a public leaderboard or stream
  advertises the model.
- **Sponsors and donations**, for public leaderboards and streams.
- **Research grants.** Budgets are small, so researchers run each model a few times, cap the
  steps and report the cost per run.
- **Keeping steps cheap:** summaries that cap the context, prompt caching, and cheap or
  self-hosted open models for most runs. Batch discounts don't help, because each step needs
  the previous answer.

## Model prices

USD per million tokens:

| Model | Input | Cache read | Output | Notes |
|---|---|---|---|---|
| Claude Opus 5.5 | $4.00 | $0.20 | $20.00 | Cache write $5.00 |
| Claude Sonnet 5.5 | $2.00 | $0.10 | $10.00 | Cache write $2.50 |
| GPT-6.2 Astra | $8 | $0.40 | $40 | $16 / $0.80 / $60 above 272K input |
| GPT-6.2 Sol | $2 | $0.10 | $10 | |
| GPT-6 Luna | $0.10 | $0.01 | $0.50 | |
| GPT-5.4 mini | $0.75 | $0.075 | $4.50 | |
| Gemini 3.8 Flash | $0.75 | $0.075 | $3.75 | Doubles on 2027-01-01 |
| Gemini 4 Carbon / Neon / Hydrogen | $4 / $3 / $1.50 | 5% of input | $20 / $15 / $7.50 | |
| DeepSeek V4 Pro (peak) | $1.32 | $0.044 | $3.96 | Off-peak half price |
| DeepSeek V4 Flash (peak) | $0.30 | $0.006 | $1.20 | Off-peak half price |
| Grok 4.7 | $2 | $0.50 | $6 | Whole request ×2 at 200K+ tokens |
| Kimi K3.1 Pro | $2 | $0.20 | $10 | Fireworks spot: $1 / $0.10 / $5 |
| GLM-5.4 | $1.40 | $0.26 | $4.40 | |

On OpenAI's gpt-5.6 and later, cache writes cost 1.25× input, so caching there is no longer
free.

## The cheapest Claude tokens

Nobody sells Opus 5.5 or Sonnet 5.5 below list price through legitimate channels. These all
charge the same rates, cache prices included:
- Anthropic;
- Amazon Bedrock;
- Google Vertex;
- Microsoft Foundry;
- Claude Platform on AWS;
- OpenRouter.

Avoid sites selling "Claude API" access below list: they usually resell stolen keys or abused
accounts.

The only real discounts:

| Option | Discount | Usable for live play? |
|---|---|---|
| Batch (Anthropic, Bedrock) | 50% | No. Answers arrive asynchronously, usually within hours |
| Bedrock Flex tier | 50% | Would be, since it answers directly. But the Bedrock model cards for recent Claude models (Opus 5, Sonnet 5, Fable 5.2) list Flex as unsupported. The 5.5 cards weren't checked |
| Bedrock Priority tier | costs 75% more | Yes |
| AWS Activate credits | up to $100,000 free | Yes. Since 2026-05-11, credits can be spent on third-party models on Bedrock, Claude included. The Founders package is $1,000 |

**Credits are the practical way to cheaper Claude tokens.** Using them would mean adding a
provider:
- **Bedrock** needs AWS request signing (SigV4), its own `anthropic.`-prefixed model IDs, and
  its InvokeModel or Converse API.
- **Claude Platform on AWS** is run by Anthropic and uses the normal Anthropic API at
  `https://aws-external-anthropic.{region}.api.aws/v1`, with SigV4 or short-term keys, billed
  through AWS Marketplace. Whether Activate credits cover it is unknown.

## Sources

- [ARC Prize leaderboard](https://arcprize.org/leaderboard)
- [Vending-Bench 2](https://andonlabs.com/evals/vending-bench-2)
- [SWE-bench GPT-5 bash-only post](https://swebench.com/post-250808-gpt5.html)
- [Vals.ai Terminal-Bench 2.1](https://vals.ai/benchmarks/terminal-bench-2-1)
- [HAL paper](https://arxiv.org/abs/2510.11977) and [HAL τ-bench Airline](https://hal.cs.princeton.edu/taubench_airline)
- [Eval costs as a bottleneck (Hugging Face)](https://huggingface.co/blog/evaleval/eval-costs-bottleneck)
- [OpenAI pricing](https://developers.openai.com/api/docs/pricing) and [prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching)
- [Gemini pricing](https://aistudio.google.com/docs/pricing)
- [DeepSeek pricing](https://api-docs.deepseek.com/quick_start/pricing)
- [Grok models](https://docs.grok.com/docs/models)
- [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) and [service tiers](https://docs.aws.amazon.com/bedrock/latest/userguide/service-tiers-inference.html)
- [Four Bedrock inference choices that affect cost](https://aws.amazon.com/blogs/machine-learning/four-amazon-bedrock-inference-choices-that-affect-cost/)
- [Claude Fable 5.2 Bedrock model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-fable-5-2.html)
- [AWS Activate credits for third-party models on Bedrock](https://aws.amazon.com/blogs/startups/aws-activate-credits-now-accepted-for-third-party-models-on-amazon-bedrock) and [AWS Activate](https://aws.amazon.com/startups/lp/aws-activate-credits)
