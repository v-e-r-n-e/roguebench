"""Command-line interface for RogueBench."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from roguebench.benchmark import run_suite
from roguebench.config import RunConfig, load_custom_models
from roguebench.games import ADAPTERS, list_adapters
from roguebench.runner import RunManager
from roguebench.storage import Storage


def cmd_serve(args: argparse.Namespace) -> None:
    import os
    import uvicorn
    from roguebench import server as rb_server

    if args.readonly:
        os.environ["ROGUEBENCH_READONLY"] = "1"

    class _GracefulServer(uvicorn.Server):
        def handle_exit(self, sig: int, frame) -> None:
            # Close WebSockets and abort in-flight LLM calls immediately on SIGTERM/SIGINT
            # so live runs get the full Railway shutdown window to save their games cleanly.
            rb_server.begin_graceful_shutdown()
            super().handle_exit(sig, frame)

    config = uvicorn.Config(
        rb_server.app,
        host=args.host,
        port=args.port,
        log_level="info",
        timeout_graceful_shutdown=3,
    )
    _GracefulServer(config).run()


def cmd_run(args: argparse.Namespace) -> None:
    storage = Storage()
    mgr = RunManager(storage)
    cfg = RunConfig(
        game=args.game,
        model_preset=args.preset,
        model_override=args.model,
        base_url_override=args.base_url,
        provider_override=args.provider,
        enable_thinking=args.thinking,
        vision=args.vision, observation=args.observation, image_scale=args.image_scale,
        history_window=args.history_window,
        max_steps=args.max_steps,
        seed=args.seed,
        step_delay_ms=args.delay_ms,
    )
    run_id = mgr.start_run(cfg)
    print(f"[roguebench] Started run {run_id} ({cfg.game} | {cfg.resolve_model().model})")
    handle = mgr.get_handle(run_id)
    last_step = -1
    try:
        while handle and handle.thread and handle.thread.is_alive():
            if handle.last_frame and handle.last_frame["step"] != last_step:
                f = handle.last_frame
                last_step = f["step"]
                st = f["stats"]
                print(
                    f"  step={last_step:03d} keys={f['keys']!r:<10} "
                    f"hp={st['hp']}/{st['max_hp']} xl={st['xp_level']} depth={st['depth']} "
                    f"loc={st['location'] or st['phase']:<15} {f['latency_ms']}ms ({f['tok_per_s']} tok/s) | {f['thought'][:90]}"
                )
            time.sleep(0.25)
    except KeyboardInterrupt:
        print("\n[roguebench] Stopping run...")
        mgr.stop_run(run_id)
        if handle and handle.thread:
            handle.thread.join(timeout=3.0)

    final = storage.get_run(run_id)
    print("\n=== Final Summary ===")
    print(json.dumps(final, indent=2))


def cmd_bench(args: argparse.Namespace) -> None:
    storage = Storage()
    mgr = RunManager(storage)
    games = list(ADAPTERS.keys()) if args.games == "all" else [g.strip() for g in args.games.split(",") if g.strip()]

    cfg = RunConfig(
        game=games[0] if games else "", model_preset=args.preset,
        model_override=args.model, base_url_override=args.base_url,
        provider_override=args.provider, enable_thinking=args.thinking,
        vision=args.vision, observation=args.observation, image_scale=args.image_scale,
        history_window=args.history_window, max_steps=args.max_steps, seed=args.seed,
    )
    try:
        result = run_suite(
            mgr, games, cfg, args.trials, args.training_lives, args.baseline,
            rates=tuple(args.usd_per_million) if args.usd_per_million else None,
            progress=lambda msg: print(msg, file=sys.stderr, flush=True),
        )
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(result, indent=2))
    if result["state"] == "incomplete":
        raise SystemExit(1)


def cmd_leaderboard(_args: argparse.Namespace) -> None:
    storage = Storage()
    lb = storage.get_leaderboard()
    print(json.dumps(lb, indent=2))


def cmd_export(args: argparse.Namespace) -> None:
    storage = Storage()
    out = storage.export_static_bundle(Path(args.out), max_runs=args.max_runs)
    print(f"Exported static RogueBench bundle to {out}")


def cmd_status(_args: argparse.Namespace) -> None:
    print("=== Installed Games ===")
    for g in list_adapters():
        mark = "OK" if g["installed"] else "MISSING"
        print(f"  [{mark:7}] {g['id']:<10} {g['name']} {g['version']} ({g['cols']}x{g['rows']}) -> {g['binary']}")
    print("\n=== Model Presets ===")
    for m in load_custom_models().values():
        d = m.to_public_dict()
        mark = "READY" if d["available"] else "KEY?"
        print(f"  [{mark:5}] {d['id']:<18} {d['model']} ({d['provider']})")


def add_context_options(parser: argparse.ArgumentParser) -> None:
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--vision", action="store_true", help="Legacy alias for --observation hybrid")
    mode.add_argument("--observation", choices=("text", "image", "hybrid"),
                      help="Current terminal as text (default), PNG only, or both")
    parser.add_argument("--image-scale", type=float, default=1.0, help="PNG scale 0.5 to 3 (native 1)")
    parser.add_argument("--history-window", type=int, default=16,
                        help="Maximum prior decisions in the prompt (0 disables history)")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="roguebench", description="RogueBench: Classic Roguelike LLM Benchmark & Live Arena")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="Start the live web spectator & benchmark server")
    p_serve.add_argument("--host", default="0.0.0.0")
    p_serve.add_argument("--port", type=int, default=8788)
    p_serve.add_argument("--readonly", action="store_true", help="Public spectator mode (disables launching/controlling runs)")
    p_serve.set_defaults(func=cmd_serve)

    p_run = sub.add_parser("run", help="Run a single agent game from the CLI")
    p_run.add_argument("--game", required=True, choices=list(ADAPTERS.keys()))
    p_run.add_argument("--preset", default="ds41-flash")
    p_run.add_argument("--model", default=None)
    p_run.add_argument("--base-url", default=None)
    p_run.add_argument("--provider", default=None)
    p_run.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=None)
    add_context_options(p_run)
    p_run.add_argument("--max-steps", type=int, default=200)
    p_run.add_argument("--seed", type=int, default=None)
    p_run.add_argument("--delay-ms", type=int, default=50)
    p_run.set_defaults(func=cmd_run)

    p_bench = sub.add_parser("bench", help="Run a standardized multi-game benchmark suite")
    p_bench.add_argument("--games", default="all", help="Comma-separated games or 'all'")
    p_bench.add_argument("--preset", default="ds41-flash")
    p_bench.add_argument("--model", default=None)
    p_bench.add_argument("--base-url", default=None)
    p_bench.add_argument("--provider", default=None)
    p_bench.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=None)
    add_context_options(p_bench)
    p_bench.add_argument("--max-steps", type=int, default=300)
    p_bench.add_argument("--seed", type=int, default=42)
    p_bench.add_argument("--trials", type=int, default=1, help="Independent trials per game (1 is a pilot)")
    p_bench.add_argument("--training-lives", type=int, default=0, help="Prior lives per evaluation, on separate seeds")
    p_bench.add_argument("--baseline", choices=("idle", "random", "scripted"), help="Local policy without API calls")
    p_bench.add_argument("--usd-per-million", nargs=2, type=float, metavar=("INPUT", "OUTPUT"),
                         help="Estimate gross token cost before cache discounts")
    p_bench.set_defaults(func=cmd_bench)

    p_lb = sub.add_parser("leaderboard", help="Print JSON leaderboard")
    p_lb.set_defaults(func=cmd_leaderboard)

    p_exp = sub.add_parser("export", help="Export static JSON leaderboard & replays")
    p_exp.add_argument("--out", default="./export")
    p_exp.add_argument("--max-runs", type=int, default=50)
    p_exp.set_defaults(func=cmd_export)

    p_st = sub.add_parser("status", help="Check installed games and model presets")
    p_st.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    try:
        args.func(args)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main(sys.argv[1:])
