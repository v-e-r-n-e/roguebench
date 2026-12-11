"""Registered trials. Only sealed, balanced suites contribute to a comparison."""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
import subprocess
import time
import uuid
from dataclasses import replace
from functools import lru_cache
from itertools import combinations, groupby
from pathlib import Path
from statistics import fmean
from typing import TYPE_CHECKING, Callable

from roguebench.config import ROOT_DIR, RunConfig
from roguebench.games import ADAPTERS, get_adapter
from roguebench.llm import AgentDecision, screen_pixels

if TYPE_CHECKING:
    from roguebench.runner import RunManager

SCORING_VERSION = "milestones-v2"
TERMINAL = {"dead", "left", "won"}


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def binary_identity(game: str) -> dict:
    adapter = get_adapter(game)
    binary = adapter.find_binary()
    if not binary:
        raise ValueError(f"{game} is not installed")
    data = binary.read_bytes()
    identity = {"declared_version": adapter.version, "sha256": hashlib.sha256(data).hexdigest()}
    if data.startswith(b"#!"):
        # scripts/install_games.sh launches a specific executable via a shell wrapper.
        match = re.search(rb'^exec "([^"]+)" "\$@"$', data, re.MULTILINE)
        if not match:
            raise ValueError(f"Cannot fingerprint wrapped executable for {game}")
        identity["target_sha256"] = hashlib.sha256(Path(match[1].decode()).read_bytes()).hexdigest()
    return identity


def harness_identity() -> dict:
    root = Path(__file__).parent
    sources = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in root.rglob("*.py")}
    revision = None
    if (ROOT_DIR / ".git").exists():
        try:
            revision = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT_DIR, stderr=subprocess.DEVNULL, text=True,
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            pass
    return {"commit": revision, "source_sha256": digest(sources),
            "scoring": SCORING_VERSION}


def baseline_decision(policy: str, step: int, seed: int, text: str) -> AgentDecision:
    if policy == "idle":
        keys = ""
    elif policy == "random":
        keys = random.Random(f"{seed}/{step}").choice(list("hjkl yubn.>") + ["<ENTER>", "<ESC>"])
    elif policy == "scripted":
        # A generic fixed policy for smoke testing. It gets no privileged telemetry.
        if "more" in text.lower():
            keys = "<SPACE>"
        elif "@" not in text:
            keys = "<ENTER>"
        else:
            keys = "lllljjjjhhhhkkkk>"[(step - 1) % 17]
    else:
        raise ValueError("Unknown baseline")
    return AgentDecision(keys, policy, None, None, None, "", "", 0, 0, 0, 0)


def run_suite(manager: RunManager, games: list[str], cfg: RunConfig, trials: int,
              training_lives: int = 0, baseline: str | None = None, *,
              rates: tuple[float, float] | None = None,
              progress: Callable[[str], None] | None = None) -> dict:
    """Parallelize games only. Each trial owns a fresh agent and optional training lives."""
    if not games or len(set(games)) != len(games) or not set(games) <= ADAPTERS.keys():
        raise ValueError("Specify distinct supported games")
    if trials < 1 or training_lives < 0 or cfg.max_steps < 1:
        raise ValueError("Trials and steps must be positive, training lives nonnegative")
    if cfg.agent_id or cfg.extra or cfg.auto_next_life:
        raise ValueError("Benchmark agents and launch options are managed by the suite")
    if cfg.seed is None or cfg.seed < 1 or cfg.seed + trials * (training_lives + 1) > 2**31:
        raise ValueError("Choose a positive seed range below 2^31")
    if rates is not None and any(not math.isfinite(rate) or rate < 0 for rate in rates):
        raise ValueError("Token prices must be finite and nonnegative")
    games = sorted(games)
    model = cfg.resolve_model()
    # Same requested generation budget within each reasoning track.
    model = replace(model, temperature=0.5, max_tokens=6144 if model.default_thinking else 1024)
    if baseline:
        if baseline not in ("idle", "random", "scripted") or cfg.vision or training_lives or cfg.enable_thinking:
            raise ValueError("Baselines run text-only without training or thinking")
        model = replace(model, model=baseline, provider="baseline", default_thinking=False,
                        base_url="", api_key_env="", max_tokens=0, temperature=0)
    if cfg.vision and not model.supports_vision:
        raise ValueError("This preset does not support vision")
    from roguebench.runner import game_prompt

    suite_id = "bench-" + uuid.uuid4().hex
    protocol = {
        **harness_identity(), "games": games, "binaries": {g: binary_identity(g) for g in games},
        "trials": trials, "training_lives": training_lives, "max_steps": cfg.max_steps,
        "track": "continual" if training_lives else "cold",
        "first_seed": cfg.seed, "seeded": [g for g in games if get_adapter(g).supports_seed],
        "thinking": model.default_thinking, "vision": cfg.vision, "max_keys": 3,
        "prompt_sha256": digest({g: game_prompt(replace(cfg, game=g, locked=True)) for g in games}),
        "observation": cfg.observation, "history_window": cfg.history_window,
        "image_scale": cfg.image_scale if cfg.vision else None,
        "screen_pixels": {g: screen_pixels(ADAPTERS[g].cols, ADAPTERS[g].rows, cfg.image_scale)
                          for g in games} if cfg.vision else {},
        "step_delay_ms": cfg.step_delay_ms, "character_name": cfg.character_name,
        "compaction": [cfg.compact_every_turns, cfg.compact_token_threshold, cfg.compact_keep_recent],
    }
    plan = {
        "id": suite_id, "protocol": protocol, "protocol_id": digest(protocol),
        "model_name": model.model, "provider": model.provider,
        "endpoint_sha256": digest(model.effective_base_url()), "temperature": model.temperature,
        "max_tokens": model.max_tokens, "usd_per_million": rates,
    }
    manager.storage.register_suite(plan)
    results = []
    try:
        for trial in range(trials):
            agents = {}
            failed = set()
            for life in range(training_lives + 1):
                training = life < training_lives
                # Reserve the first contiguous block for evaluation only.
                seed = cfg.seed + trial + (life + 1) * trials if training else cfg.seed + trial
                if progress:
                    progress(f"{suite_id} trial {trial + 1}/{trials}, life {life + 1}/{training_lives + 1}")
                active = []
                for game in games:
                    slot = {"game": game, "trial": trial, "life": life, "training": training,
                            "seed": seed if game in protocol["seeded"] else None}
                    results.append(slot)
                    if game in failed:
                        slot["status"] = "training_failed"
                        continue
                    try:
                        if binary_identity(game) != protocol["binaries"][game]:
                            raise ValueError("Game executable changed during suite")
                        run = replace(cfg, game=game, locked=True, suite_id=suite_id,
                                      agent_id=agents.get(game), seed=slot["seed"],
                                      extra={"training": training, "baseline": baseline, "policy_seed": seed})
                        rid = manager.start_run(run, model=model)
                        agents[game] = run.agent_id
                        slot["id"] = rid
                        active.append((slot, manager.get_handle(rid)))
                    except Exception as exc:
                        slot.update(status="error", error=str(exc)[:300])
                        failed.add(game)
                for slot, handle in active:
                    handle.thread.join()
                    row = manager.storage.get_run(slot["id"])
                    if not row or not row["locked"] or (
                        row["attempt_num"] != life + 1 or row["suite_id"] != suite_id
                        or row["game"] != slot["game"] or row["seed"] != slot["seed"]
                        or row["max_steps"] != protocol["max_steps"] or row["provider"] != model.provider
                        or row["model_name"] != model.model or row["agent_id"] != agents[slot["game"]]
                    ):
                        slot["status"] = "invalid"
                    else:
                        for key in ("status", "steps", "normalized_score", "score", "max_depth", "xp_level",
                                    "gold", "won", "keystrokes", "requests", "recoveries", "invalid_actions",
                                    "prompt_tokens", "completion_tokens", "cache_read_tokens", "cache_write_tokens",
                                    "avg_tok_per_s", "stuck_steps", "cause_of_death"):
                            slot[key] = row[key]
                        if rates is not None:
                            slot["estimated_usd"] = (
                                row["prompt_tokens"] * rates[0] + row["completion_tokens"] * rates[1]
                            ) / 1_000_000
                        if progress:
                            detail = row["error_message"] if row["status"] == "error" else row["status"]
                            progress(f"  {slot['id']} {row['steps']} steps, {detail}")
                        slot["agent_id"] = row["agent_id"]
                        slot["phase"] = (handle.last_stats or {}).get("phase")
                        slot["request_settings"] = json.loads(row["request_settings"])
                        slot["game_turns"] = row["game_turns"] or None
                        slot["wall_seconds"] = round((row["finished_at"] or time.time()) - row["created_at"], 3)
                    if not valid(slot, protocol):
                        failed.add(slot["game"])
    except KeyboardInterrupt:
        manager.shutdown_all(save_for_resume=False)
        raise
    finally:
        manager.storage.seal_suite(suite_id, results)
    return summarize(plan, results)


def valid(slot: dict, protocol: dict) -> bool:
    if not 0 < slot.get("steps", 0) <= protocol["max_steps"]:
        return False
    return slot.get("status") in TERMINAL or (
        slot.get("status") == "completed" and slot["steps"] == protocol["max_steps"]
    )


@lru_cache(maxsize=512)
def interval(values: tuple[float, ...]) -> tuple[float, float] | None:
    """Deterministic percentile bootstrap, resampling whole trial indices."""
    if len(values) < 2:
        return None
    rng = random.Random(42)
    means = sorted(fmean(rng.choices(values, k=len(values))) for _ in range(2000))
    return round(means[49], 3), round(means[1949], 3)


def summarize(plan: dict, results: list[dict] | None) -> dict:
    p = plan["protocol"]
    expected = p["trials"] * len(p["games"])
    rows = [r for r in results or [] if not r["training"] and valid(r, p)]
    failures = expected - len(rows)
    complete = results is not None and not failures
    per_game = {}
    for game in p["games"]:
        samples = sorted((r for r in rows if r["game"] == game), key=lambda r: r["trial"])
        if not samples:
            continue
        scores = tuple(r["normalized_score"] for r in samples)
        best = max(samples, key=lambda r: r["normalized_score"])
        per_game[game] = {
            "runs": len(samples), "scores": scores, "mean_norm": round(fmean(scores), 3),
            "ci95": interval(scores), "best_norm": max(scores), "best_run_id": best["id"],
            "best_score": best["score"], "best_depth": best["max_depth"], "best_xl": best["xp_level"],
            "best_turns": best["game_turns"], "wins": sum(r["won"] for r in samples),
            "failures": p["trials"] - len(samples),
        }
    combined = tuple(fmean(values) for values in zip(*(g["scores"] for g in per_game.values()))) if complete else ()
    return {
        **plan, "suite_id": plan["id"], "thinking": p["thinking"], "vision": p["vision"],
        "state": "pending" if results is None else "incomplete" if failures else "pilot" if p["trials"] == 1 else "ranked",
        "total_runs": len(rows), "expected_runs": expected, "games_covered": len(per_game),
        "failure_rate": failures / expected if results is not None else None,
        "wins": sum(r["won"] for r in rows), "per_game": per_game, "trials": results,
        "avg_tok_per_s": round(fmean(r["avg_tok_per_s"] for r in rows), 1) if rows else 0,
        "composite_score": round(fmean(combined), 3) if complete else None,
        "mean_covered_score": round(fmean(g["mean_norm"] for g in per_game.values()), 3) if rows else None,
        "ci95": interval(combined),
        "estimated_usd": (sum(r.get("estimated_usd", 0) for r in results)
                          if results and plan.get("usd_per_million") is not None else None),
    }


def leaderboard(suites: list[tuple[dict, list[dict] | None]]) -> dict:
    reports = [summarize(plan, results) for plan, results in suites]
    ranked = [r for r in reports if r["state"] == "ranked"]
    ranked.sort(key=lambda r: (r["protocol_id"], -r["composite_score"]))
    for _, group in groupby(ranked, key=lambda r: r["protocol_id"]):
        previous = None
        for position, report in enumerate(group, 1):
            if previous is None or previous["composite_score"] != report["composite_score"]:
                report["rank_within_protocol"] = position
            else:
                report["rank_within_protocol"] = previous["rank_within_protocol"]
            previous = report
    paired = []
    for a, b in combinations(ranked, 2):
        if a["protocol_id"] != b["protocol_id"]:
            continue
        for game in a["protocol"]["seeded"]:
            diffs = tuple(x - y for x, y in zip(a["per_game"][game]["scores"], b["per_game"][game]["scores"]))
            paired.append({"a": a["id"], "b": b["id"], "game": game,
                           "mean_a_minus_b": round(fmean(diffs), 3), "ci95": interval(diffs)})
    return {"games": list(ADAPTERS), "generated_at": time.time(), "entries": ranked,
            "unranked": [r for r in reports if r["state"] != "ranked"], "paired": paired}
