"""Live concurrent agent runner and event fan-out manager for RogueBench."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from roguebench.config import RunConfig
from roguebench.games import GameStats, get_adapter
from roguebench.llm import LLMClient, render_screen_png_b64
from roguebench.pty_term import PtyTerminal, ScreenSnapshot
from roguebench.storage import Storage


# The only instructions a model gets. Identical for every game: no per-game guides,
# keybinding lists or parsed stats, so the benchmark measures reading and playing the game.
SYSTEM_PROMPT = """
You are playing the roguelike {name} {version} in a text terminal {cols} columns wide and {rows} rows tall.
Each turn you see the whole screen as text and choose the keys to press.

GOAL: Start a new game and play it as well as you can: survive, gain experience, and get as deep as possible.
Work out the game's menus, prompts and controls from what is on screen and from what you know about the game.
"""

AGENT_PROTOCOL = """
OUTPUT FORMAT (STRICT JSON ONLY — NO EXTRA PROSE OUTSIDE JSON):
Respond with a single JSON object:
{
  "thought": "1-2 concise sentences on what the screen shows and what you are doing next.",
  "keys": "<keystrokes to send>",
  "notes": "Optional updated persistent memory for yourself. Omit or null if unchanged."
}

KEYSTROKE RULES:
- Printable keys are sent as literal characters: letters (case-sensitive), digits and punctuation.
- Special keys use tokens: <ENTER>, <SPACE>, <ESC>, <TAB>, <BS>, <UP>, <DOWN>, <LEFT>, <RIGHT>, <CTRL-X> (any letter), <F1>-<F8>.
- Prefer one key per turn, or a short sequence (2-3 keys) when you are certain of every step. Never send long blind chains.
- If the screen is asking for something (a menu choice, more text to page through, a yes/no question, a direction, a name), answer that first.
- Menus mark each option's key with a highlighted letter. Plain text hides the highlight, so the observation lists them under MENU HOTKEYS (e.g. 'O = Options'): send exactly that letter, matching its case.
- If the system tells you a key did nothing, do not send it again on that screen: read the screen and try something different.
"""


@dataclass
class LiveRunHandle:
    run_id: str
    config: RunConfig
    stop_event: threading.Event = field(default_factory=threading.Event)
    pause_event: threading.Event = field(default_factory=threading.Event)
    manual_queue: list[str] = field(default_factory=list)
    manual_lock: threading.Lock = field(default_factory=threading.Lock)
    thread: threading.Thread | None = None
    last_frame: dict | None = None
    last_stats: dict | None = None
    status: str = "starting"

    def request_stop(self) -> None:
        self.stop_event.set()
        self.pause_event.clear()

    def set_paused(self, paused: bool) -> None:
        if paused:
            self.pause_event.set()
        else:
            self.pause_event.clear()

    def enqueue_manual_keys(self, keys: str) -> None:
        with self.manual_lock:
            self.manual_queue.append(keys)

    def pop_manual_keys(self) -> str | None:
        with self.manual_lock:
            if self.manual_queue:
                return self.manual_queue.pop(0)
            return None


class RunManager:
    """Manages active and historical runs and broadcasts live frames to WebSocket subscribers."""

    def __init__(self, storage: Storage, on_run_finished=None) -> None:
        self.storage = storage
        self.on_run_finished = on_run_finished
        self._handles: dict[str, LiveRunHandle] = {}
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue] = set()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def broadcast(self, event: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        # Encode once, here on the runner thread, and hand every viewer the same text.
        # Encoding per viewer on the event loop made CPU grow with the audience.
        # Same encoding as Starlette's send_json, so clients see identical bytes.
        text = json.dumps(event, separators=(",", ":"), ensure_ascii=False)

        def _dispatch() -> None:
            for q in list(self._subscribers):
                try:
                    q.put_nowait(text)
                except asyncio.QueueFull:
                    try:
                        q.get_nowait()
                        q.put_nowait(text)
                    except Exception:
                        pass

        try:
            loop.call_soon_threadsafe(_dispatch)
        except RuntimeError:
            pass

    def get_handle(self, run_id: str) -> LiveRunHandle | None:
        with self._lock:
            return self._handles.get(run_id)

    def active_runs(self) -> list[dict]:
        with self._lock:
            active_ids = [rid for rid, h in self._handles.items() if h.status in ("starting", "running", "paused")]
        out = []
        for rid in active_ids:
            row = self.storage.get_run(rid)
            if row:
                h = self.get_handle(rid)
                if h and h.last_frame:
                    row["last_frame"] = h.last_frame
                out.append(row)
        return out

    def start_run(self, config: RunConfig) -> str:
        adapter = get_adapter(config.game)
        if not adapter.is_installed():
            raise RuntimeError(f"Game '{adapter.id}' is not installed on this host.")

        model = config.resolve_model()
        run_id = f"{adapter.id}-{time.strftime('%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"

        self.storage.create_run(
            {
                "id": run_id,
                "suite_id": config.suite_id,
                "game": adapter.id,
                "game_version": adapter.version,
                "model_preset": config.model_preset,
                "model_name": model.model,
                "provider": model.provider,
                "thinking": int(model.default_thinking),
                "vision": int(config.vision),
                "seed": config.seed,
                "status": "starting",
                "max_steps": config.max_steps,
                "config_json": json.dumps(
                    {
                        "game": config.game,
                        "model_preset": config.model_preset,
                        "model": model.model,
                        "provider": model.provider,
                        "base_url": model.base_url,
                        "thinking": model.default_thinking,
                        "vision": config.vision,
                        "max_steps": config.max_steps,
                        "seed": config.seed,
                        "extra": config.extra,
                    }
                ),
            }
        )

        handle = LiveRunHandle(run_id=run_id, config=config)
        t = threading.Thread(target=self._run_worker, args=(handle,), name=f"run-{run_id}", daemon=True)
        handle.thread = t
        with self._lock:
            self._handles[run_id] = handle
        t.start()
        return run_id

    def launch_suite(
        self,
        games: list[str],
        model_preset: str = "ds41-flash",
        model_override: str | None = None,
        base_url_override: str | None = None,
        provider_override: str | None = None,
        enable_thinking: bool | None = None,
        vision: bool = False,
        max_steps: int = 250,
        seed: int | None = 42,
    ) -> dict:
        suite_id = f"suite-{time.strftime('%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
        run_ids: list[str] = []
        errors: dict[str, str] = {}
        for g in games:
            try:
                cfg = RunConfig(
                    game=g,
                    model_preset=model_preset,
                    model_override=model_override,
                    base_url_override=base_url_override,
                    provider_override=provider_override,
                    enable_thinking=enable_thinking,
                    vision=vision,
                    max_steps=max_steps,
                    seed=seed,
                    suite_id=suite_id,
                )
                rid = self.start_run(cfg)
                run_ids.append(rid)
            except Exception as exc:
                errors[g] = str(exc)
        return {"suite_id": suite_id, "run_ids": run_ids, "errors": errors}

    def stop_run(self, run_id: str) -> bool:
        h = self.get_handle(run_id)
        if not h:
            return False
        h.request_stop()
        return True

    def pause_run(self, run_id: str, paused: bool) -> bool:
        h = self.get_handle(run_id)
        if not h:
            return False
        h.set_paused(paused)
        h.status = "paused" if paused else "running"
        self.storage.update_run(run_id, status=h.status)
        self.broadcast({"type": "run_status", "run_id": run_id, "status": h.status})
        return True

    def send_manual_keys(self, run_id: str, keys: str) -> bool:
        h = self.get_handle(run_id)
        if not h:
            return False
        h.enqueue_manual_keys(keys)
        return True

    def shutdown_all(self) -> None:
        with self._lock:
            handles = list(self._handles.values())
        for h in handles:
            h.request_stop()

    def _run_worker(self, handle: LiveRunHandle) -> None:
        run_id = handle.run_id
        cfg = handle.config
        adapter = get_adapter(cfg.game)
        model = cfg.resolve_model()
        run_dir = self.storage.run_dir(run_id)
        term: PtyTerminal | None = None
        llm: LLMClient | None = None

        try:
            launch = adapter.prepare_launch(
                run_dir=run_dir,
                character_name=cfg.character_name,
                seed=cfg.seed,
                extra=cfg.extra,
            )
            term = PtyTerminal(
                cmd=launch.cmd,
                cols=launch.cols,
                rows=launch.rows,
                cwd=launch.cwd,
                env=launch.env,
                cast_path=run_dir / "session.cast",
            )
            term.start()
            # Initial boot settle
            time.sleep(0.35)
            term.drain(idle_timeout=0.25, max_wait=2.0)

            llm = LLMClient(model)
            system_prompt = (
                SYSTEM_PROMPT.format(
                    name=adapter.name, version=adapter.version, cols=launch.cols, rows=launch.rows
                ).strip()
                + "\n\n"
                + AGENT_PROTOCOL.strip()
            )

            handle.status = "running"
            self.storage.update_run(run_id, status="running")
            self.broadcast({"type": "run_status", "run_id": run_id, "status": "running"})

            history: list[dict] = []
            agent_notes = ""
            prev_stats: GameStats | None = None
            last_hash = ""
            same_hash_streak = 0
            stuck_steps = 0
            # Keys sent while this exact screen stayed unchanged, so the model stops cycling them.
            no_effect_keys: list[str] = []
            total_prompt_tok = 0
            total_comp_tok = 0
            latencies: list[int] = []
            tps_samples: list[float] = []
            last_action_summary = "Game started."

            # Record initial frame (step 0)
            snap = term.snapshot()
            stats = adapter.parse_screen(snap, prev_stats)
            prev_stats = stats
            self._emit_step(
                handle=handle,
                step=0,
                snap=snap,
                stats=stats,
                thought="Session booted.",
                reasoning="",
                keys="",
                notes="",
                latency_ms=0,
                tok_per_s=0.0,
                source="system",
            )

            for step in range(1, cfg.max_steps + 1):
                if handle.stop_event.is_set():
                    break

                # Wait while paused (still honoring manual key injections!)
                while handle.pause_event.is_set() and not handle.stop_event.is_set():
                    manual = handle.pop_manual_keys()
                    if manual and term.is_alive():
                        term.send_keys(manual)
                        snap = term.snapshot()
                        stats = adapter.parse_screen(snap, prev_stats)
                        prev_stats = stats
                        self._emit_step(
                            handle, step, snap, stats, "Manual human input", "", manual, agent_notes, 0, 0.0, "human"
                        )
                    time.sleep(0.1)

                if handle.stop_event.is_set():
                    break

                # Check manual key takeover first
                manual = handle.pop_manual_keys()
                if manual is not None:
                    term.send_keys(manual)
                    snap = term.snapshot()
                    stats = adapter.parse_screen(snap, prev_stats)
                    prev_stats = stats
                    last_action_summary = f"Human sent keys: {manual!r}"
                    no_effect_keys = []
                    self._emit_step(
                        handle, step, snap, stats, "Manual human input", "", manual, agent_notes, 0, 0.0, "human"
                    )
                    if not term.is_alive() or not stats.alive or stats.won:
                        break
                    continue

                if not term.is_alive():
                    break

                snap = term.snapshot()
                stats = adapter.parse_screen(snap, prev_stats)
                prev_stats = stats

                if not stats.alive or stats.won:
                    break

                # Track repeated identical screens
                if snap.screen_hash == last_hash:
                    same_hash_streak += 1
                    stuck_steps += 1
                else:
                    same_hash_streak = 0
                last_hash = snap.screen_hash

                # Build user observation for this turn
                obs_parts = [
                    f"STEP {step}/{cfg.max_steps} | LAST ACTION: {last_action_summary}",
                ]
                if agent_notes:
                    obs_parts.append(f"YOUR SAVED NOTES:\n{agent_notes}")
                if no_effect_keys:
                    tried = ", ".join(repr(k) for k in no_effect_keys)
                    obs_parts.append(
                        f"WARNING: These keys did NOTHING on this exact screen: {tried}. "
                        "Do not send any of them again here. Read the screen for the key it actually asks for "
                        "(see MENU HOTKEYS below if present) and send a different key."
                    )
                elif same_hash_streak >= 2:
                    obs_parts.append(
                        f"WARNING: Screen has been IDENTICAL for {same_hash_streak} consecutive turns! "
                        "Do NOT repeat the same key. Check for [more]/(y/n)/menu prompts, cursor position, or pick another direction/key."
                    )
                obs_parts.append(snap.to_llm_observation())
                user_text = "\n\n".join(obs_parts)

                if cfg.vision and model.supports_vision:
                    b64_png = render_screen_png_b64(snap)
                    user_msg = {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": user_text},
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_png}"}},
                        ],
                    }
                else:
                    user_msg = {"role": "user", "content": user_text}

                # Keep rolling window of recent turns for prefix-cache-friendly bounded context
                max_msgs = max(4, cfg.history_window * 2)
                if len(history) > max_msgs:
                    history = history[-max_msgs:]

                call_messages = history + [user_msg]

                decision = llm.complete(
                    system_prompt=system_prompt,
                    messages=call_messages,
                    enable_thinking=model.default_thinking,
                )

                total_prompt_tok += decision.prompt_tokens
                total_comp_tok += decision.completion_tokens
                latencies.append(decision.latency_ms)
                if decision.tok_per_s > 0:
                    tps_samples.append(decision.tok_per_s)
                if decision.notes is not None:
                    agent_notes = decision.notes[:1200]

                # Append compact text turn to history (strip image payloads from older turns)
                history.append({"role": "user", "content": f"Step {step} | {last_action_summary}"})
                history.append(
                    {
                        "role": "assistant",
                        "content": json.dumps(
                            {"thought": decision.thought, "keys": decision.keys},
                            separators=(",", ":"),
                        ),
                    }
                )

                # Execute keys on PTY
                keys_to_send = decision.keys if decision.keys else "<SPACE>"
                term.send_keys(keys_to_send)
                if cfg.step_delay_ms > 0:
                    time.sleep(cfg.step_delay_ms / 1000.0)
                term.drain(idle_timeout=0.06, max_wait=0.25)

                post_snap = term.snapshot()
                post_stats = adapter.parse_screen(post_snap, prev_stats)
                prev_stats = post_stats
                if post_snap.screen_hash == snap.screen_hash:
                    if keys_to_send not in no_effect_keys:
                        no_effect_keys.append(keys_to_send)
                    last_action_summary = f"Sent keys {keys_to_send!r}; the screen did not change"
                else:
                    no_effect_keys = []
                    last_action_summary = f"Sent keys {keys_to_send!r}"

                norm = adapter.normalized_score(post_stats)
                self._emit_step(
                    handle=handle,
                    step=step,
                    snap=post_snap,
                    stats=post_stats,
                    thought=decision.thought,
                    reasoning=decision.reasoning,
                    keys=keys_to_send,
                    notes=agent_notes,
                    latency_ms=decision.latency_ms,
                    tok_per_s=decision.tok_per_s,
                    source="agent",
                )

                self.storage.update_run(
                    run_id,
                    steps=step,
                    score=post_stats.score,
                    normalized_score=norm,
                    max_depth=post_stats.depth,
                    xp_level=post_stats.xp_level or 1,
                    gold=post_stats.gold,
                    game_turns=post_stats.game_turns,
                    hp=post_stats.hp,
                    max_hp=post_stats.max_hp,
                    location=post_stats.location,
                    cause_of_death=post_stats.cause_of_death,
                    won=int(post_stats.won),
                    prompt_tokens=total_prompt_tok,
                    completion_tokens=total_comp_tok,
                    avg_latency_ms=round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
                    avg_tok_per_s=round(sum(tps_samples) / len(tps_samples), 1) if tps_samples else 0.0,
                    stuck_steps=stuck_steps,
                )

                if not term.is_alive() or not post_stats.alive or post_stats.won:
                    break

            # Finalize & parse postmortem
            final_stats = prev_stats or GameStats()
            final_stats = adapter.parse_postmortem(run_dir, final_stats)
            final_norm = adapter.normalized_score(final_stats)

            if final_stats.won:
                final_status = "won"
            elif not final_stats.alive or final_stats.phase == "dead":
                final_status = "dead"
            elif handle.stop_event.is_set():
                final_status = "stopped"
            else:
                final_status = "completed"

            handle.status = final_status
            self.storage.update_run(
                run_id,
                status=final_status,
                finished_at=time.time(),
                score=final_stats.score,
                normalized_score=final_norm,
                max_depth=final_stats.depth,
                xp_level=final_stats.xp_level or 1,
                gold=final_stats.gold,
                game_turns=final_stats.game_turns,
                hp=final_stats.hp,
                max_hp=final_stats.max_hp,
                location=final_stats.location,
                cause_of_death=final_stats.cause_of_death,
                won=int(final_stats.won),
            )
            self.broadcast(
                {
                    "type": "run_finished",
                    "run_id": run_id,
                    "status": final_status,
                    "stats": final_stats.to_dict(),
                    "normalized_score": final_norm,
                }
            )
            if self.on_run_finished:
                try:
                    self.on_run_finished(run_id, final_status)
                except Exception:
                    pass

        except Exception as exc:
            handle.status = "error"
            self.storage.update_run(
                run_id,
                status="error",
                finished_at=time.time(),
                error_message=str(exc)[:500],
            )
            self.broadcast({"type": "run_error", "run_id": run_id, "error": str(exc)})
        finally:
            if llm is not None:
                llm.close()
            if term is not None:
                term.close()

    def _emit_step(
        self,
        handle: LiveRunHandle,
        step: int,
        snap: ScreenSnapshot,
        stats: GameStats,
        thought: str,
        reasoning: str,
        keys: str,
        notes: str,
        latency_ms: int,
        tok_per_s: float,
        source: str,
    ) -> None:
        event = {
            "type": "step",
            "run_id": handle.run_id,
            "game": handle.config.game,
            "step": step,
            "ts": round(time.time(), 3),
            "source": source,
            "keys": keys,
            "thought": thought,
            "reasoning": reasoning,
            "notes": notes,
            "latency_ms": latency_ms,
            "tok_per_s": tok_per_s,
            "stats": stats.to_dict(),
            "screen": snap.to_wire_dict(),
        }
        handle.last_frame = event
        handle.last_stats = stats.to_dict()
        self.storage.append_trace(handle.run_id, event)
        self.broadcast(event)
