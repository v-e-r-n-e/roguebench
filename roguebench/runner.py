"""Live concurrent agent runner, unbounded agent wiki, auto-compaction, checkpointing, and graceful resume."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from roguebench.benchmark import baseline_decision
from roguebench.config import ModelSpec, RunConfig
from roguebench.games import GameStats, get_adapter
from roguebench.llm import LLMClient, _extract_wiki_ops, parse_json_object, render_screen_png_b64
from roguebench.pty_term import PtyTerminal, ScreenSnapshot
from roguebench.storage import Storage
from roguebench.wiki import AgentWiki


SCRATCHPAD_SECTIONS = ("goals", "controls", "map", "inventory", "journal")
MAX_SCRATCHPAD_SECTION_CHARS = 900


def merge_scratchpad(
    current: dict[str, str],
    patch: dict[str, str] | None,
    legacy_notes: str | None = None,
) -> dict[str, str]:
    """Merge partial scratchpad updates without wiping untouched sections."""
    updated = dict(current)
    if patch:
        for k, v in patch.items():
            key = k if k in SCRATCHPAD_SECTIONS else "journal"
            text = v.strip()[:MAX_SCRATCHPAD_SECTION_CHARS]
            if text:
                updated[key] = text
            else:
                updated.pop(key, None)
    if legacy_notes and not patch:
        updated["journal"] = legacy_notes.strip()[:MAX_SCRATCHPAD_SECTION_CHARS]
    return updated


def format_scratchpad(sp: dict[str, str]) -> str:
    """Format persistent scratchpad sections into compact Markdown for the agent and UI."""
    if not sp:
        return ""
    lines: list[str] = []
    for sec in SCRATCHPAD_SECTIONS:
        val = (sp.get(sec) or "").strip()
        if val:
            lines.append(f"[{sec}] {val}")
    for k, val in sp.items():
        if k not in SCRATCHPAD_SECTIONS and (val or "").strip():
            lines.append(f"[{k}] {val.strip()}")
    return "\n".join(lines)


def save_scratchpad_files(run_dir: Path, sp: dict[str, str]) -> None:
    try:
        (run_dir / "scratchpad.json").write_text(json.dumps(sp, indent=2), encoding="utf-8")
        md_parts = []
        for sec in SCRATCHPAD_SECTIONS:
            val = (sp.get(sec) or "").strip()
            if val:
                md_parts.append(f"## {sec}\n{val}\n")
        (run_dir / "scratchpad.md").write_text("\n".join(md_parts), encoding="utf-8")
    except OSError:
        pass


def load_scratchpad_file(run_dir: Path) -> dict[str, str]:
    p = run_dir / "scratchpad.json"
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if v}
    except Exception:
        pass
    return {}


def save_checkpoint(run_dir: Path, state: dict[str, Any]) -> None:
    tmp = run_dir / "checkpoint.json.tmp"
    dst = run_dir / "checkpoint.json"
    try:
        tmp.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
        tmp.replace(dst)
    except OSError:
        pass


def load_checkpoint(run_dir: Path) -> dict[str, Any] | None:
    p = run_dir / "checkpoint.json"
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


# The only instructions a model gets. Identical for every game: no per-game guides,
# keybinding lists or parsed stats, so the benchmark measures reading and playing the game.
SYSTEM_PROMPT = """
You are playing the roguelike {name} {version} in a text terminal {cols} columns wide and {rows} rows tall.
Start a new game. Survive, gain experience and explore as deeply as possible.
Infer controls from the terminal and what you know about the game. Answer active prompts first.
"""

AGENT_PROTOCOL = """
Return only valid JSON, for example {"thought":"Opening the menu.","keys":"m"}.
Use one short sentence. Send one literal case-sensitive key or a short, certain sequence.
Special keys: <ENTER> <SPACE> <ESC> <TAB> <BS> <UP> <DOWN> <LEFT> <RIGHT> <CTRL-X> (any letter) <F1>-<F8>.
Check highlighted letters and prompts before repeating keys. An unchanged screen can hide progress.

Only recent decisions are kept. Save durable notes in your persistent Markdown wiki.
Optional JSON field "wiki": {"write":{"index":"See [[places]]"},"append":{"places":"Town"},"read":["places"],"delete":["old"]}.
Use actual page names and omit unused operations. The index is pinned. Requested pages appear next turn.
You may use empty keys with wiki operations for up to two consecutive decisions.
"""

LOCKED_PROTOCOL = (
    "At most three decoded keys per decision. Invalid decisions consume a step without input. "
    "A special key such as <RIGHT> counts as one key."
)


def game_prompt(cfg: RunConfig) -> str:
    adapter = get_adapter(cfg.game)
    intro = SYSTEM_PROMPT.format(name=adapter.name, version=adapter.version,
                                 cols=adapter.cols, rows=adapter.rows)
    view = {
        "text": "Read the text grid and MENU HOTKEYS when present.",
        "image": "Read the terminal screenshot. The yellow underline marks the cursor.",
        "hybrid": "Use the text grid, MENU HOTKEYS and matching terminal screenshot.",
    }[cfg.observation]
    return "\n".join(part for part in (
        intro.strip(), view, AGENT_PROTOCOL.strip(), LOCKED_PROTOCOL if cfg.locked else "",
    ) if part)


def screen_message(cfg: RunConfig, snap: ScreenSnapshot, context: str) -> dict:
    """Send exactly one current screen, never images from earlier decisions."""
    if cfg.observation != "image":
        context += "\n\n" + snap.to_llm_observation()
    if not cfg.vision:
        return {"role": "user", "content": context}
    png = render_screen_png_b64(snap, cfg.image_scale)
    return {"role": "user", "content": [
        {"type": "text", "text": context},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}},
    ]}


def trim_history(history: list[dict], window: int) -> None:
    """Evict whole turns in blocks so the prompt prefix stays cacheable between evictions."""
    if window == 0:
        history.clear()
    elif len(history) > 2 * window:
        keep_turns = (window + 1) // 2
        del history[:-2 * keep_turns]


COMPACTION_SYSTEM_PROMPT = """
You are compacting older conversation history for an agent playing a terminal roguelike.
Your job is two-fold:
1. Produce a concise, factual rolling "summary" of what happened so far (goals, current location/situation, key discoveries, confirmed controls, mistakes to avoid).
2. Consolidate any durable long-term knowledge from the compacted turns into the agent's unbounded Markdown wiki using "wiki" ops (write / append / delete), respecting whatever page structure the agent has already chosen (or starting a clean structure with "index" + topic pages if empty). Each key in "write"/"append" MUST be the real page name (never "page_name" or "content").

Respond with STRICT JSON ONLY:
{
  "summary": "Concise updated episode summary integrating the prior summary and the newly compacted turns.",
  "wiki": {
    "write": {"index": "# Index\\n- [[journal]]"},
    "append": {"journal": "- key milestone..."},
    "delete": ["obsolete_page"]
  }
}
Omit "wiki" (or unused subkeys) if no wiki update is needed.
"""

POSTMORTEM_SYSTEM_PROMPT = """
Your current life in this roguelike just ended. Before starting your next life, update your persistent Markdown wiki with what you learned:
- What worked well (confirmed controls, menus, survival tactics, routes, items)
- What ended this life and how to avoid or handle it better next time
- Any updates to your wiki structure (respecting pages you already created).

Respond with STRICT JSON ONLY:
{
  "thought": "1-3 concise sentences reflecting on how this life ended and what you will do differently next life.",
  "wiki": {
    "write": {"index": "..."},
    "append": {"journal": "- Life #N postmortem: ..."},
    "delete": []
  }
}
Each key in "write"/"append" MUST be the real page name (never "page_name" or "content"). Omit unused subkeys.
"""


def reflect_on_life(
    llm: LLMClient,
    wiki: AgentWiki,
    final_stats: GameStats,
    final_status: str,
    attempt_num: int,
    step: int,
    final_snap: ScreenSnapshot | None,
    cfg: RunConfig | None = None,
) -> dict[str, Any]:
    """Give the agent one postmortem reflection turn to consolidate lessons into its wiki."""
    summary_lines = [
        f"LIFE #{attempt_num} ENDED — OUTCOME: {final_status.upper()}",
        f"Steps: {step} | Depth: {final_stats.depth} | XP Level: {final_stats.xp_level or 1} | "
        f"Game turns: {final_stats.game_turns} | Score: {final_stats.score} | Location: {final_stats.location or 'unknown'}",
    ]
    if final_stats.cause_of_death:
        summary_lines.append(f"Cause of death: {final_stats.cause_of_death}")
    prompt_parts = ["\n".join(summary_lines), wiki.build_prompt_context()]
    try:
        context = "\n\n".join(prompt_parts)
        msg = {"role": "user", "content": context}
        if final_snap is not None:
            if cfg:
                msg = screen_message(cfg, final_snap, context)
            else:
                msg["content"] += "\n\n" + final_snap.to_llm_observation()
        raw, p_tok, c_tok = llm.complete_raw(
            system_prompt=POSTMORTEM_SYSTEM_PROMPT.strip(),
            messages=[msg],
            enable_thinking=False,
            max_tokens=2048,
        )
        obj = parse_json_object(raw)
        if obj is None:
            return {"ok": False, "thought": "", "wiki": {}, "prompt_tokens": p_tok, "completion_tokens": c_tok}
        thought = str(obj.get("thought") or "").strip()
        ops = _extract_wiki_ops(obj)
        wres: dict[str, Any] = {"written": [], "appended": [], "deleted": []}
        if ops:
            safe_ops = {k: ops[k] for k in ("write", "append", "delete") if k in ops}
            if safe_ops:
                wres = wiki.apply_ops(safe_ops)
        return {
            "ok": True,
            "thought": thought,
            "wiki": wres,
            "prompt_tokens": p_tok,
            "completion_tokens": c_tok,
        }
    except Exception:
        return {"ok": False, "thought": "", "wiki": {}, "prompt_tokens": 0, "completion_tokens": 0}


def _summarize_screen_diff(before: ScreenSnapshot, after: ScreenSnapshot) -> str:
    """Compact, 100% generic terminal diff between two snapshots for turn history."""
    if before.screen_hash == after.screen_hash:
        return f"screen unchanged; cursor stayed ({after.cursor_x},{after.cursor_y})"

    parts: list[str] = []
    if (before.cursor_x, before.cursor_y) != (after.cursor_x, after.cursor_y):
        parts.append(f"cursor ({before.cursor_x},{before.cursor_y})->({after.cursor_x},{after.cursor_y})")
    else:
        parts.append(f"cursor stayed ({after.cursor_x},{after.cursor_y})")

    changed_texts: list[str] = []
    max_rows = max(len(before.lines), len(after.lines))
    for y in range(max_rows):
        b_ln = before.lines[y].strip() if y < len(before.lines) else ""
        a_ln = after.lines[y].strip() if y < len(after.lines) else ""
        if a_ln != b_ln and a_ln:
            # Prefer readable message/prompt lines (contain at least one letter)
            if any(ch.isalpha() for ch in a_ln):
                changed_texts.append(a_ln[:110])
                if len(changed_texts) >= 2:
                    break
    if changed_texts:
        parts.append("screen: " + " | ".join(changed_texts))
    return "; ".join(parts)


def _format_turns_for_compaction(messages: list[dict]) -> str:
    lines: list[str] = []
    for msg in messages:
        role = msg.get("role", "?")
        content = msg.get("content", "")
        if isinstance(content, list):
            parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
            content = " ".join(parts)
        lines.append(f"{role.upper()}: {str(content).strip()}")
    return "\n".join(lines)


def compact_history(
    llm: LLMClient,
    wiki: AgentWiki,
    history: list[dict],
    compacted_summary: str,
    keep_recent: int,
    run_dir: Path,
    step: int,
) -> tuple[list[dict], str, dict[str, Any]]:
    """Compress older rolling turns via LLM into compacted_summary + durable wiki updates."""
    keep_msgs = max(2, keep_recent * 2)
    if len(history) <= keep_msgs:
        return history, compacted_summary, {"compacted": False}

    older = history[:-keep_msgs]
    recent = history[-keep_msgs:]
    turns_compacted = max(1, len(older) // 2)

    prompt_parts = [
        f"CURRENT STEP: {step}",
        f"PRIOR EPISODE SUMMARY:\n{compacted_summary or '(none yet)'}",
        wiki.build_prompt_context(),
        f"OLDER TURNS TO COMPACT ({turns_compacted} turns):\n{_format_turns_for_compaction(older)}",
    ]
    user_prompt = "\n\n".join(prompt_parts)

    p_tok = 0
    c_tok = 0
    fallback = False
    wiki_res: dict[str, Any] = {"written": [], "appended": [], "deleted": []}
    new_summary = ""

    try:
        raw, p_tok, c_tok = llm.complete_raw(
            system_prompt=COMPACTION_SYSTEM_PROMPT.strip(),
            messages=[{"role": "user", "content": user_prompt}],
            enable_thinking=False,
            max_tokens=2048,
        )
        obj = parse_json_object(raw)
        if obj is not None:
            new_summary = str(obj.get("summary") or "").strip()
            ops = _extract_wiki_ops(obj)
            if ops:
                # Only apply write/append/delete during compaction
                safe_ops = {k: ops[k] for k in ("write", "append", "delete") if k in ops}
                if safe_ops:
                    wiki_res = wiki.apply_ops(safe_ops)
        if not new_summary:
            fallback = True
    except Exception:
        fallback = True

    if fallback:
        # Deterministic fallback so compaction never breaks a live run
        digest = _format_turns_for_compaction(older[-12:])[:1400]
        base = (compacted_summary + "\n" if compacted_summary else "") + f"[Steps up to {step}]\n{digest}"
        new_summary = base[-3500:].strip()

    entry = {
        "ts": round(time.time(), 3),
        "step": step,
        "turns_compacted": turns_compacted,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "fallback": fallback,
        "summary_chars": len(new_summary),
        "wiki_written": wiki_res.get("written", []),
        "wiki_appended": wiki_res.get("appended", []),
        "wiki_deleted": wiki_res.get("deleted", []),
    }
    try:
        with (run_dir / "compaction_log.jsonl").open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(entry, separators=(",", ":")) + "\n")
    except OSError:
        pass

    return recent, new_summary, {"compacted": True, **entry}


@dataclass
class LiveRunHandle:
    run_id: str
    config: RunConfig
    agent_id: str | None = None
    attempt_num: int = 1
    resume: bool = False
    model: ModelSpec | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)
    suspend_event: threading.Event = field(default_factory=threading.Event)
    pause_event: threading.Event = field(default_factory=threading.Event)
    manual_queue: list[str] = field(default_factory=list)
    manual_lock: threading.Lock = field(default_factory=threading.Lock)
    thread: threading.Thread | None = None
    active_llm: LLMClient | None = None
    last_frame: dict | None = None
    last_stats: dict | None = None
    status: str = "starting"
    budget_lock: threading.Lock = field(default_factory=threading.Lock)
    budget_closed: bool = False
    reserved_step: int = 0

    def reserve_step(self, completed: int) -> bool:
        """Check the latest limit at every decision boundary, including after an edit."""
        with self.budget_lock:
            if completed >= self.config.max_steps:
                self.budget_closed = True
                return False
            self.reserved_step = completed + 1
            return True

    def _abort_llm(self) -> None:
        llm = self.active_llm
        if llm is not None:
            try:
                llm.close()
            except Exception:
                pass

    def request_stop(self) -> None:
        self.stop_event.set()
        self.pause_event.clear()
        self._abort_llm()

    def request_suspend(self) -> None:
        """Gracefully save the game to disk so the run can resume after restart/redeploy."""
        self.suspend_event.set()
        self.stop_event.set()
        self.pause_event.clear()
        self._abort_llm()

    def set_paused(self, paused: bool) -> None:
        if paused:
            self.pause_event.set()
        else:
            self.pause_event.clear()

    def enqueue_manual_keys(self, keys: str) -> None:
        if not self.config.locked:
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

    @property
    def spectator_connections(self) -> int:
        return len(self._subscribers)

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

    def is_resumable(self, run_id: str) -> bool:
        row = self.storage.get_run(run_id)
        if not row:
            return False
        if row["locked"] or row["status"] in ("starting", "running", "paused", "dead", "won", "left"):
            return False
        try:
            adapter = get_adapter(row["game"])
        except ValueError:
            return False
        run_dir = self.storage.run_dir(run_id)
        return adapter.has_save_file(run_dir)

    def create_agent(self, config: RunConfig, model: ModelSpec | None = None) -> dict:
        """Create a persistent Agent entity that owns a lifelong wiki across attempts/lives."""
        adapter = get_adapter(config.game)
        model = model or config.resolve_model()
        slug = "".join(ch if ch.isalnum() else "-" for ch in model.model.lower()).strip("-")[:18] or "model"
        agent_id = f"agt-{adapter.id}-{slug}-{uuid.uuid4().hex[:12]}"
        mode_tag = " ".join(
            p for p in ("think" if model.default_thinking else "", "vision" if config.vision else "") if p
        )
        default_name = f"{model.model}" + (f" ({mode_tag})" if mode_tag else "")
        name = (config.agent_name or "").strip() or default_name

        cfg_payload = {
            "locked": config.locked,
            "game": config.game,
            "model_preset": config.model_preset,
            "model": model.model,
            "model_override": config.model_override,
            "provider": model.provider,
            "provider_override": config.provider_override,
            "base_url": model.base_url,
            "base_url_override": config.base_url_override,
            "thinking": model.default_thinking,
            "vision": config.vision,
            "max_steps": config.max_steps,
            "seed": config.seed,
            "character_name": config.character_name,
            "step_delay_ms": config.step_delay_ms,
            "observation": config.observation,
            "image_scale": config.image_scale,
            "history_window": config.history_window,
            "compact_every_turns": config.compact_every_turns,
            "compact_keep_recent": config.compact_keep_recent,
            "compact_token_threshold": config.compact_token_threshold,
            "extra": config.extra,
        }
        self.storage.create_agent(
            {
                "id": agent_id,
                "name": name,
                "game": adapter.id,
                "model_preset": config.model_preset,
                "model_name": model.model,
                "provider": model.provider,
                "thinking": int(model.default_thinking),
                "vision": int(config.vision),
                "auto_next_life": int(bool(config.auto_next_life)),
                "max_lives": max(0, int(config.max_lives or 0)),
                "config_json": json.dumps(cfg_payload),
            }
        )
        return self.storage.get_agent(agent_id) or {"id": agent_id, "name": name}

    def start_agent_life(
        self,
        agent_id: str,
        max_steps: int | None = None,
        seed: int | None = None,
    ) -> str:
        """Start the next life (attempt) for an existing persistent Agent."""
        agent = self.storage.get_agent(agent_id)
        if not agent:
            raise RuntimeError(f"Agent '{agent_id}' not found.")
        if agent.get("active_run_id"):
            active_h = self.get_handle(agent["active_run_id"])
            if active_h and active_h.thread and active_h.thread.is_alive():
                raise RuntimeError(f"Agent '{agent_id}' already has an active life ({agent['active_run_id']}).")

        raw_cfg = {}
        try:
            raw_cfg = json.loads(agent.get("config_json") or "{}")
        except Exception:
            pass

        if raw_cfg.get("locked"):
            raise RuntimeError("Benchmark lives are scheduled by their registered suite")
        cfg = RunConfig(
            game=agent["game"],
            model_preset=agent.get("model_preset") or raw_cfg.get("model_preset") or "llm-hub",
            model_override=raw_cfg.get("model_override") or agent.get("model_name"),
            base_url_override=raw_cfg.get("base_url_override"),
            provider_override=raw_cfg.get("provider_override"),
            enable_thinking=bool(agent.get("thinking")),
            vision=bool(agent.get("vision")),
            max_steps=max_steps if max_steps is not None else int(raw_cfg.get("max_steps") or 250),
            seed=seed if seed is not None else raw_cfg.get("seed"),
            character_name=raw_cfg.get("character_name") or "RogueBot",
            step_delay_ms=int(raw_cfg.get("step_delay_ms") or 60),
            observation=raw_cfg.get("observation"),
            image_scale=float(raw_cfg.get("image_scale", 1.0)),
            history_window=int(raw_cfg.get("history_window", 16)),
            compact_every_turns=int(raw_cfg.get("compact_every_turns", 0)),
            compact_keep_recent=int(raw_cfg.get("compact_keep_recent", 32)),
            compact_token_threshold=int(raw_cfg.get("compact_token_threshold", 500_000)),
            agent_id=agent_id,
            agent_name=agent.get("name"),
            auto_next_life=bool(agent.get("auto_next_life")),
            max_lives=int(agent.get("max_lives") or 0),
            extra=raw_cfg.get("extra") or {},
        )
        return self.start_run(cfg)

    def start_run(self, config: RunConfig, *, model: ModelSpec | None = None) -> str:
        adapter = get_adapter(config.game)
        model = model or config.resolve_model()
        if config.vision and not model.supports_vision:
            raise ValueError("Vision requested for a text-only model preset")
        if not adapter.supports_seed:
            config.seed = None
        if not adapter.is_installed():
            raise RuntimeError(f"Game '{adapter.id}' is not installed on this host.")

        # Every run belongs to a persistent Agent (create one automatically if none specified)
        agent_id = config.agent_id
        if agent_id:
            agent = self.storage.get_agent(agent_id)
            if not agent:
                raise RuntimeError(f"Agent '{agent_id}' not found.")
            if bool(json.loads(agent["config_json"]).get("locked")) != config.locked:
                raise RuntimeError("Benchmark memory is isolated from exploratory runs")
        else:
            agent = self.create_agent(config, model)
            agent_id = agent["id"]
            config.agent_id = agent_id

        attempt_num = self.storage.next_attempt_num(agent_id)
        run_id = f"{adapter.id}-{time.strftime('%m%d-%H%M%S')}-{uuid.uuid4().hex[:12]}"

        self.storage.create_run(
            {
                "id": run_id,
                "agent_id": agent_id,
                "attempt_num": attempt_num,
                "suite_id": config.suite_id,
                "locked": int(config.locked),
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
                        "agent_id": agent_id,
                        "attempt_num": attempt_num,
                        "model_preset": config.model_preset,
                        "model": model.model,
                        "model_override": config.model_override,
                        "provider": model.provider,
                        "temperature": model.temperature,
                        "max_tokens": model.max_tokens,
                        "base_url": model.base_url,
                        "base_url_override": config.base_url_override,
                        "thinking": model.default_thinking,
                        "vision": config.vision,
                        "max_steps": config.max_steps,
                        "seed": config.seed,
                        "character_name": config.character_name,
                        "step_delay_ms": config.step_delay_ms,
                        "observation": config.observation,
                        "image_scale": config.image_scale,
                        "history_window": config.history_window,
                        "compact_every_turns": config.compact_every_turns,
                        "compact_keep_recent": config.compact_keep_recent,
                        "compact_token_threshold": config.compact_token_threshold,
                        "extra": config.extra,
                    }
                ),
            }
        )
        self.storage.update_agent(agent_id)

        handle = LiveRunHandle(
            run_id=run_id,
            config=config,
            model=model,
            agent_id=agent_id,
            attempt_num=attempt_num,
            resume=False,
        )
        t = threading.Thread(target=self._run_worker, args=(handle,), name=f"run-{run_id}", daemon=True)
        handle.thread = t
        with self._lock:
            self._handles[run_id] = handle
        t.start()
        return run_id

    def resume_run(self, run_id: str, extra_steps: int = 0) -> str:
        """Resume a suspended/stopped/completed run from its saved game + checkpoint.json."""
        existing = self.get_handle(run_id)
        if existing and existing.thread and existing.thread.is_alive():
            raise RuntimeError(f"Run '{run_id}' is already running.")

        row = self.storage.get_run(run_id)
        if not row:
            raise RuntimeError(f"Run '{run_id}' not found.")
        if row["locked"]:
            raise RuntimeError("Benchmark runs cannot be resumed or extended")
        if row["status"] in ("dead", "won", "left"):
            raise RuntimeError(f"Run '{run_id}' has already ended ({row['status']}).")

        adapter = get_adapter(row["game"])
        if not adapter.is_installed():
            raise RuntimeError(f"Game '{adapter.id}' is not installed on this host.")
        run_dir = self.storage.run_dir(run_id)
        if not adapter.has_save_file(run_dir):
            raise RuntimeError(f"No native save file found for '{run_id}' — cannot resume.")

        raw_cfg = {}
        try:
            raw_cfg = json.loads(row.get("config_json") or "{}")
        except Exception:
            pass

        cur_steps = int(row.get("steps") or 0)
        new_max_steps = max(int(row.get("max_steps") or 250), cur_steps + max(0, extra_steps))
        if new_max_steps <= cur_steps:
            new_max_steps = cur_steps + 250

        cfg = RunConfig(
            game=row["game"],
            model_preset=row.get("model_preset") or raw_cfg.get("model_preset") or "llm-hub",
            model_override=raw_cfg.get("model_override") or row.get("model_name"),
            base_url_override=raw_cfg.get("base_url_override"),
            enable_thinking=bool(row.get("thinking")),
            vision=bool(row.get("vision")),
            max_steps=new_max_steps,
            seed=row.get("seed"),
            character_name=raw_cfg.get("character_name") or "RogueBot",
            step_delay_ms=int(raw_cfg.get("step_delay_ms") or 60),
            observation=raw_cfg.get("observation"),
            image_scale=float(raw_cfg.get("image_scale", 1.0)),
            history_window=int(raw_cfg.get("history_window", 16)),
            compact_every_turns=int(raw_cfg.get("compact_every_turns", 0)),
            compact_keep_recent=int(raw_cfg.get("compact_keep_recent", 32)),
            compact_token_threshold=int(raw_cfg.get("compact_token_threshold", 500_000)),
            agent_id=row.get("agent_id"),
            suite_id=row.get("suite_id"),
            extra=raw_cfg.get("extra") or {},
        )

        self.storage.update_run(
            run_id,
            status="starting",
            max_steps=new_max_steps,
            finished_at=None,
            error_message="",
        )
        handle = LiveRunHandle(
            run_id=run_id,
            config=cfg,
            agent_id=row.get("agent_id"),
            attempt_num=int(row.get("attempt_num") or 1),
            resume=True,
        )
        t = threading.Thread(target=self._run_worker, args=(handle,), name=f"run-{run_id}", daemon=True)
        handle.thread = t
        with self._lock:
            self._handles[run_id] = handle
        t.start()
        return run_id

    def resume_suspended_runs(self) -> list[str]:
        """Auto-resume runs cleanly suspended across a server restart/redeploy."""
        resumed: list[str] = []
        for row in self.storage.list_suspended_runs():
            rid = row["id"]
            try:
                if self.is_resumable(rid):
                    self.resume_run(rid)
                    resumed.append(rid)
                else:
                    self.storage.update_run(rid, status="stopped")
            except Exception:
                self.storage.update_run(rid, status="stopped")
        return resumed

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
        agent_name: str | None = None,
        auto_next_life: bool = False,
        max_lives: int = 0,
        observation: str | None = None,
        image_scale: float = 1.0,
        history_window: int = 16,
    ) -> dict:
        suite_id = f"suite-{time.strftime('%m%d-%H%M%S')}-{uuid.uuid4().hex[:12]}"
        run_ids: list[str] = []
        agent_ids: list[str] = []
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
                    observation=observation,
                    image_scale=image_scale,
                    history_window=history_window,
                    max_steps=max_steps,
                    seed=seed,
                    agent_name=agent_name,
                    auto_next_life=auto_next_life,
                    max_lives=max_lives,
                    suite_id=suite_id,
                )
                rid = self.start_run(cfg)
                run_ids.append(rid)
                if cfg.agent_id:
                    agent_ids.append(cfg.agent_id)
            except Exception as exc:
                errors[g] = str(exc)
        return {"suite_id": suite_id, "run_ids": run_ids, "agent_ids": agent_ids, "errors": errors}

    def stop_run(self, run_id: str) -> bool:
        h = self.get_handle(run_id)
        if not h:
            return False
        h.request_stop()
        return True

    def suspend_run(self, run_id: str) -> bool:
        h = self.get_handle(run_id)
        if not h or h.config.locked:
            return False
        h.request_suspend()
        return True

    def pause_run(self, run_id: str, paused: bool) -> bool:
        h = self.get_handle(run_id)
        if not h or h.config.locked:
            return False
        h.set_paused(paused)
        h.status = "paused" if paused else "running"
        self.storage.update_run(run_id, status=h.status)
        self.broadcast({"type": "run_status", "run_id": run_id, "status": h.status})
        return True

    def set_step_budget(self, run_id: str, max_steps: int) -> None:
        """Change this life only. Never restart a run or alter an ongoing decision."""
        handle = self.get_handle(run_id)
        if not handle:
            raise ValueError("No active run with that ID.")
        with handle.budget_lock:
            row = self.storage.get_run(run_id)
            if not row or handle.budget_closed or handle.stop_event.is_set() or row["status"] not in (
                "starting", "running", "paused",
            ):
                raise ValueError("This run is no longer active.")
            if handle.config.locked or row["locked"]:
                raise ValueError("Registered benchmark budgets are fixed.")
            minimum = max(row["steps"] + 1, handle.reserved_step)
            if not minimum <= max_steps <= 5000:
                raise ValueError(f"Choose a total between {minimum} and 5000 steps.")
            config = json.loads(row["config_json"])
            config["max_steps"] = max_steps
            self.storage.update_run(run_id, max_steps=max_steps, config_json=json.dumps(config))
            handle.config.max_steps = max_steps
            self.broadcast({"type": "run_budget", "run_id": run_id, "max_steps": max_steps})

    def send_manual_keys(self, run_id: str, keys: str) -> bool:
        h = self.get_handle(run_id)
        if not h or h.config.locked:
            return False
        h.enqueue_manual_keys(keys)
        return True

    def request_suspend_all(self) -> None:
        """Immediately signal all live runs to abort in-flight LLM calls and save to disk."""
        with self._lock:
            handles = list(self._handles.values())
        for h in handles:
            if h.thread and h.thread.is_alive():
                h.request_suspend()

    def shutdown_all(self, save_for_resume: bool = True, join_timeout: float = 8.0) -> None:
        with self._lock:
            handles = list(self._handles.values())
        live = [h for h in handles if h.thread and h.thread.is_alive()]
        for h in live:
            if save_for_resume:
                h.request_suspend()
            else:
                h.request_stop()
        deadline = time.monotonic() + join_timeout
        for h in live:
            rem = max(0.1, deadline - time.monotonic())
            if h.thread:
                h.thread.join(timeout=rem)

    def _run_worker(self, handle: LiveRunHandle) -> None:
        run_id = handle.run_id
        cfg = handle.config
        adapter = get_adapter(cfg.game)
        model = handle.model or cfg.resolve_model()
        run_dir = self.storage.run_dir(run_id)
        term: PtyTerminal | None = None
        llm: LLMClient | None = None

        try:
            ckpt = load_checkpoint(run_dir) if handle.resume else None
            launch = adapter.prepare_launch(
                run_dir=run_dir,
                character_name=cfg.character_name,
                seed=cfg.seed,
                extra=cfg.extra,
                resume=handle.resume,
            )
            term = PtyTerminal(
                cmd=launch.cmd,
                cols=launch.cols,
                rows=launch.rows,
                cwd=launch.cwd,
                env=launch.env,
                cast_path=run_dir / "session.cast",
                append_cast=handle.resume,
            )
            term.start()
            time.sleep(0.35)
            term.drain(idle_timeout=0.25, max_wait=2.0)

            if handle.resume:
                adapter.restore_on_launch(term, run_dir)
                term.drain(idle_timeout=0.15, max_wait=1.0)

            llm = LLMClient(model)
            llm.cache_key = run_id
            llm.locked = cfg.locked
            handle.active_llm = llm
            system_prompt = game_prompt(cfg)
            handle.status = "running"
            self.storage.update_run(run_id, status="running")
            self.broadcast({"type": "run_status", "run_id": run_id, "status": "running"})

            wiki = AgentWiki(self.storage.wiki_base_dir(run_id, handle.agent_id))

            # Restore agent state from checkpoint if resuming
            if ckpt:
                start_step = int(ckpt.get("step", 0))
                history: list[dict] = list(ckpt.get("history") or [])
                compacted_summary = str(ckpt.get("compacted_summary") or "")
                compaction_count = int(ckpt.get("compaction_count") or 0)
                opened_pages: dict[str, str] = dict(ckpt.get("opened_pages") or {})
                missing_pages: list[str] = []
                last_prompt_tokens = int(ckpt.get("last_prompt_tokens") or 0)
                wiki_only_streak = int(ckpt.get("wiki_only_streak") or 0)
                last_turn_was_wiki_only = False
                # Migrate any legacy pre-wiki scratchpad into wiki/index.md on first resume
                if not wiki.list_pages():
                    legacy_sp = dict(ckpt.get("scratchpad") or load_scratchpad_file(run_dir))
                    if legacy_sp:
                        wiki.write_page("index", format_scratchpad(legacy_sp))
                prev_raw = ckpt.get("prev_stats") or {}
                prev_stats: GameStats | None = GameStats(**{k: prev_raw[k] for k in prev_raw if hasattr(GameStats, k)}) if prev_raw else None
                last_hash = str(ckpt.get("last_hash") or "")
                same_hash_streak = int(ckpt.get("same_hash_streak") or 0)
                stuck_steps = int(ckpt.get("stuck_steps") or 0)
                no_effect_keys: list[str] = list(ckpt.get("no_effect_keys") or [])
                total_prompt_tok = int(ckpt.get("total_prompt_tok") or 0)
                total_comp_tok = int(ckpt.get("total_comp_tok") or 0)
                # Cache totals from before this session; llm counts this session's own
                llm.cache_read_tokens = int(ckpt.get("total_cache_read_tok") or 0)
                llm.cache_write_tokens = int(ckpt.get("total_cache_write_tok") or 0)
                latencies: list[int] = list(ckpt.get("latencies") or [])
                tps_samples: list[float] = list(ckpt.get("tps_samples") or [])
                last_action_summary = "Session resumed from saved game after restart."
            else:
                start_step = 0
                history = []
                compacted_summary = ""
                compaction_count = 0
                opened_pages = {}
                missing_pages = []
                last_prompt_tokens = 0
                wiki_only_streak = 0
                last_turn_was_wiki_only = False
                prev_stats = None
                last_hash = ""
                same_hash_streak = 0
                stuck_steps = 0
                no_effect_keys = []
                total_prompt_tok = 0
                total_comp_tok = 0
                latencies = []
                tps_samples = []
                last_action_summary = "Game started."

            agent_notes = wiki.render_ui_snapshot()

            trim_history(history, cfg.history_window)

            # Record initial / resumed frame
            snap = term.snapshot()
            stats = adapter.parse_screen(snap, prev_stats)
            prev_stats = stats
            self._emit_step(
                handle=handle,
                step=start_step,
                snap=snap,
                stats=stats,
                thought="Session resumed from save." if handle.resume else "Session booted.",
                reasoning="",
                keys="",
                notes=agent_notes,
                latency_ms=0,
                tok_per_s=0.0,
                source="system",
            )

            prior = self.storage.get_run(run_id) if handle.resume else {}
            invalid_actions = prior.get("invalid_actions", 0)
            current_step = start_step
            while handle.reserve_step(current_step):
                current_step += 1
                step = current_step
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

                # Track repeated identical screens (don't penalize wiki-only read turns)
                if last_turn_was_wiki_only:
                    last_turn_was_wiki_only = False
                elif snap.screen_hash == last_hash:
                    same_hash_streak += 1
                    stuck_steps += 1
                else:
                    same_hash_streak = 0
                last_hash = snap.screen_hash

                # Auto-compact older rolling history once prompt tokens hit threshold (default 500k)
                # or if an explicit turn-count trigger (compact_every_turns > 0) was configured.
                keep_recent = min(cfg.compact_keep_recent, max(1, cfg.history_window // 2))
                keep_msgs = max(2, keep_recent * 2)
                turn_trigger = (
                    cfg.compact_every_turns > 0
                    and len(history) >= max(keep_msgs + 4, cfg.compact_every_turns * 2)
                )
                token_trigger = (
                    cfg.compact_token_threshold > 0
                    and last_prompt_tokens >= cfg.compact_token_threshold
                    and len(history) > keep_msgs
                )
                if model.provider != "baseline" and (turn_trigger or token_trigger):
                    history, compacted_summary, cinfo = compact_history(
                        llm=llm,
                        wiki=wiki,
                        history=history,
                        compacted_summary=compacted_summary,
                        keep_recent=keep_recent,
                        run_dir=run_dir,
                        step=step,
                    )
                    if cinfo.get("compacted"):
                        compaction_count += 1
                        total_prompt_tok += int(cinfo.get("prompt_tokens") or 0)
                        total_comp_tok += int(cinfo.get("completion_tokens") or 0)
                        last_prompt_tokens = 0
                        agent_notes = wiki.render_ui_snapshot()
                        touched = list(cinfo.get("wiki_written") or []) + list(cinfo.get("wiki_appended") or [])
                        wt_note = f"; updated wiki pages: {', '.join(touched)}" if touched else ""
                        self._emit_step(
                            handle=handle,
                            step=step,
                            snap=snap,
                            stats=stats,
                            thought=f"Auto-compacted {cinfo['turns_compacted']} older turns (#{compaction_count}){wt_note}.",
                            reasoning="",
                            keys="",
                            notes=agent_notes,
                            latency_ms=0,
                            tok_per_s=0.0,
                            source="system",
                            wiki_activity={
                                "written": list(cinfo.get("wiki_written") or []),
                                "appended": list(cinfo.get("wiki_appended") or []),
                                "deleted": list(cinfo.get("wiki_deleted") or []),
                                "read": [],
                                "compacted": True,
                            },
                        )

                # Build user observation for this turn
                step_hdr = f"STEP {step}/{cfg.max_steps} | LAST ACTION: {last_action_summary}"
                if handle.attempt_num > 1:
                    step_hdr = (
                        f"AGENT LIFE #{handle.attempt_num} (your persistent wiki from earlier lives is below) | "
                        + step_hdr
                    )
                obs_parts = [step_hdr]
                if compacted_summary:
                    obs_parts.append(f"EPISODE SUMMARY SO FAR (auto-compacted earlier turns):\n{compacted_summary}")
                obs_parts.append(wiki.build_prompt_context(opened_pages, missing_pages))
                if no_effect_keys:
                    tried = ", ".join(repr(k) for k in no_effect_keys[-8:])
                    obs_parts.append(
                        f"No visible change after these keys: {tried}. "
                        "Check the current prompt and consider alternatives."
                    )
                elif same_hash_streak >= 2:
                    obs_parts.append(
                        f"WARNING: Screen has been IDENTICAL for {same_hash_streak} consecutive turns! "
                        "Do NOT repeat the same key. Check for [more]/(y/n)/menu prompts, cursor position, or pick another direction/key."
                    )
                user_msg = screen_message(cfg, snap, "\n\n".join(obs_parts))
                call_messages = history + [user_msg]

                try:
                    if model.provider == "baseline":
                        decision = baseline_decision(model.model, step, cfg.extra["policy_seed"], snap.text)
                    else:
                        decision = llm.complete(
                            system_prompt=system_prompt,
                            messages=call_messages,
                            enable_thinking=model.default_thinking,
                        )
                except Exception:
                    if handle.stop_event.is_set():
                        current_step = step - 1
                        break
                    raise

                # Check if suspend/stop arrived while waiting on the LLM HTTP response
                if handle.stop_event.is_set():
                    current_step = step - 1
                    break

                total_prompt_tok += decision.prompt_tokens
                total_comp_tok += decision.completion_tokens
                last_prompt_tokens = decision.prompt_tokens
                latencies.append(decision.latency_ms)
                if decision.tok_per_s > 0:
                    tps_samples.append(decision.tok_per_s)

                # Reject a third consecutive wiki-only decision before applying its edits.
                if not decision.keys and wiki_only_streak >= 2:
                    decision.wiki_ops = None
                wres = wiki.apply_ops(decision.wiki_ops)
                if not decision.wiki_ops:
                    if decision.scratchpad_patch:
                        for sec, body in decision.scratchpad_patch.items():
                            if body:
                                saved = wiki.write_page(sec, body)
                                if saved:
                                    wres["written"].append(saved)
                    elif decision.notes:
                        saved = wiki.append_page("notes", decision.notes)
                        if saved:
                            wres["appended"].append(saved)
                opened_pages = wres["opened"]
                missing_pages = wres["missing"]
                agent_notes = wiki.render_ui_snapshot()

                history.append({"role": "user", "content": f"{step} | {last_action_summary[:112]}"})
                history.append(
                    {
                        "role": "assistant",
                        "content": json.dumps(
                            {"thought": decision.thought[:160], "keys": decision.keys},
                            separators=(",", ":"),
                        ),
                    }
                )

                trim_history(history, cfg.history_window)

                # Allow up to 2 consecutive wiki-only turns (keys == "") so the agent can read pages before acting
                is_wiki_only = (not decision.keys) and bool(decision.wiki_ops) and wiki_only_streak < 2
                if not decision.keys and not is_wiki_only:
                    invalid_actions += int(model.provider != "baseline")
                    keys_to_send = ""
                    post_snap, post_stats = snap, stats
                    last_action_summary = "No keys sent. Send a valid keystroke."
                elif is_wiki_only:
                    wiki_only_streak += 1
                    last_turn_was_wiki_only = True
                    post_snap = snap
                    post_stats = stats
                    keys_to_send = ""
                    touched = wres["written"] + wres["appended"]
                    read_list = list(opened_pages.keys())
                    last_action_summary = f"Wiki turn (read={read_list}, updated={touched})"
                else:
                    wiki_only_streak = 0
                    keys_to_send = decision.keys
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
                        if cfg.observation != "image":
                            last_action_summary += " -> " + _summarize_screen_diff(snap, post_snap)

                wiki_activity = None
                if wres["written"] or wres["appended"] or wres["deleted"] or opened_pages:
                    wiki_activity = {
                        "written": wres["written"],
                        "appended": wres["appended"],
                        "deleted": wres["deleted"],
                        "read": list(opened_pages.keys()),
                    }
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
                    wiki_activity=wiki_activity,
                )

                self.storage.update_run(
                    run_id,
                    steps=step,
                    keystrokes=prior.get("keystrokes", 0) + term.keys_sent,
                    requests=prior.get("requests", 0) + llm.requests,
                    recoveries=prior.get("recoveries", 0) + llm.recoveries,
                    invalid_actions=invalid_actions,
                    request_settings=json.dumps(llm.request_settings),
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
                    cache_read_tokens=llm.cache_read_tokens,
                    cache_write_tokens=llm.cache_write_tokens,
                    avg_latency_ms=round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
                    avg_tok_per_s=round(sum(tps_samples) / len(tps_samples), 1) if tps_samples else 0.0,
                    stuck_steps=stuck_steps,
                )

                # Persist lightweight checkpoint every turn so we can resume anytime
                save_checkpoint(
                    run_dir,
                    {
                        "step": step,
                        "history": history,
                        "compacted_summary": compacted_summary,
                        "compaction_count": compaction_count,
                        "opened_pages": opened_pages,
                        "last_prompt_tokens": last_prompt_tokens,
                        "wiki_only_streak": wiki_only_streak,
                        "prev_stats": post_stats.to_dict(),
                        "last_hash": post_snap.screen_hash,
                        "same_hash_streak": same_hash_streak,
                        "stuck_steps": stuck_steps,
                        "no_effect_keys": no_effect_keys,
                        "total_prompt_tok": total_prompt_tok,
                        "total_comp_tok": total_comp_tok,
                        "total_cache_read_tok": llm.cache_read_tokens,
                        "total_cache_write_tok": llm.cache_write_tokens,
                        "latencies": latencies[-200:],
                        "tps_samples": tps_samples[-200:],
                    },
                )

                if not term.is_alive() or not post_stats.alive or post_stats.won:
                    break

            with handle.budget_lock:
                handle.budget_closed = True

            # Graceful save on suspend (e.g. Railway redeploy or admin Save & Suspend)
            saved_cleanly = False
            if cfg.locked:
                # Save macros send additional, unbudgeted input and can alter the result.
                if prev_stats and prev_stats.phase == "left":
                    term.drain(idle_timeout=0.2, max_wait=1.0)
            elif handle.suspend_event.is_set() and term is not None and term.is_alive():
                try:
                    saved_cleanly = adapter.save_and_quit(term, run_dir)
                except Exception:
                    saved_cleanly = adapter.has_save_file(run_dir)
            elif handle.stop_event.is_set() and term is not None and term.is_alive():
                # Even on manual Stop, attempt a clean native save so the admin can resume later!
                try:
                    adapter.save_and_quit(term, run_dir)
                except Exception:
                    pass
            elif not handle.stop_event.is_set() and term is not None and term.is_alive() and (prev_stats and prev_stats.alive and not prev_stats.won):
                # Reached step budget while still alive: save cleanly so user can extend & resume!
                try:
                    adapter.save_and_quit(term, run_dir)
                except Exception:
                    pass

            # Finalize & parse postmortem
            final_stats = prev_stats or GameStats()
            final_stats = adapter.parse_postmortem(run_dir, final_stats)
            final_norm = adapter.normalized_score(final_stats)

            if final_stats.won:
                final_status = "won"
            elif final_stats.phase == "left":
                final_status = "left"
            elif not final_stats.alive or final_stats.phase == "dead":
                final_status = "dead"
            elif handle.suspend_event.is_set() and saved_cleanly:
                final_status = "suspended"
            elif handle.stop_event.is_set():
                final_status = "stopped"
            elif not term.is_alive() and (cfg.locked or current_step < cfg.max_steps):
                raise RuntimeError(f"Unclassified game exit (code {term.returncode()})")
            else:
                final_status = "completed"

            # Give the agent one postmortem reflection turn to update its persistent wiki on death/win
            reflect = not cfg.locked or cfg.extra.get("training")
            if reflect and final_status in ("dead", "won") and not handle.stop_event.is_set() and llm is not None:
                try:
                    final_snap = term.snapshot() if term is not None else snap
                    refl = reflect_on_life(
                        llm=llm,
                        wiki=wiki,
                        final_stats=final_stats,
                        final_status=final_status,
                        attempt_num=handle.attempt_num,
                        step=current_step,
                        final_snap=final_snap,
                        cfg=cfg,
                    )
                    total_prompt_tok += int(refl.get("prompt_tokens") or 0)
                    total_comp_tok += int(refl.get("completion_tokens") or 0)
                    if refl.get("ok"):
                        wmap = refl.get("wiki") or {}
                        agent_notes = wiki.render_ui_snapshot()
                        wa = None
                        if wmap.get("written") or wmap.get("appended") or wmap.get("deleted"):
                            wa = {
                                "written": wmap.get("written", []),
                                "appended": wmap.get("appended", []),
                                "deleted": wmap.get("deleted", []),
                                "read": [],
                                "postmortem": True,
                            }
                        self._emit_step(
                            handle=handle,
                            step=current_step,
                            snap=final_snap,
                            stats=final_stats,
                            thought=f"[Postmortem] {refl.get('thought') or 'Updated wiki with lessons from this life.'}",
                            reasoning="",
                            keys="",
                            notes=agent_notes,
                            latency_ms=0,
                            tok_per_s=0.0,
                            source="agent",
                            wiki_activity=wa,
                        )
                except Exception:
                    pass

            handle.last_stats = final_stats.to_dict()
            handle.status = final_status
            self.storage.update_run(
                run_id,
                status=final_status,
                requests=prior.get("requests", 0) + llm.requests,
                request_settings=json.dumps(llm.request_settings),
                finished_at=None if final_status == "suspended" else time.time(),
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
                prompt_tokens=total_prompt_tok,
                completion_tokens=total_comp_tok,
                **(
                    {"cache_read_tokens": llm.cache_read_tokens, "cache_write_tokens": llm.cache_write_tokens}
                    if llm is not None
                    else {}
                ),
            )
            if handle.agent_id:
                self.storage.update_agent(handle.agent_id)
            self.broadcast(
                {
                    "type": "run_finished",
                    "run_id": run_id,
                    "agent_id": handle.agent_id,
                    "attempt_num": handle.attempt_num,
                    "status": final_status,
                    "stats": final_stats.to_dict(),
                    "normalized_score": final_norm,
                }
            )
            if self.on_run_finished and final_status != "suspended":
                try:
                    self.on_run_finished(run_id, final_status)
                except Exception:
                    pass

            # Optional auto-respawn: if the agent died and auto_next_life is enabled within budget
            if final_status == "dead" and handle.agent_id and not handle.stop_event.is_set():
                agent = self.storage.get_agent(handle.agent_id)
                if not cfg.locked and agent and agent.get("auto_next_life"):
                    ml = int(agent.get("max_lives") or 0)
                    if ml == 0 or handle.attempt_num < ml:
                        aid = handle.agent_id

                        def _spawn_next() -> None:
                            try:
                                self.start_agent_life(aid)
                            except Exception:
                                pass

                        threading.Timer(1.5, _spawn_next).start()

        except Exception as exc:
            handle.status = "error"
            self.storage.update_run(
                run_id,
                status="error",
                finished_at=time.time(),
                error_message=str(exc)[:500],
                **({"requests": llm.requests, "request_settings": json.dumps(llm.request_settings)}
                   if cfg.locked and llm is not None else {}),
            )
            self.broadcast({"type": "run_error", "run_id": run_id, "error": str(exc)})
        finally:
            handle.active_llm = None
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
        wiki_activity: dict[str, Any] | None = None,
    ) -> None:
        event = {
            "type": "step",
            "run_id": handle.run_id,
            "agent_id": handle.agent_id,
            "attempt_num": handle.attempt_num,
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
        if wiki_activity:
            event["wiki_activity"] = wiki_activity
        handle.last_frame = event
        handle.last_stats = stats.to_dict()
        self.storage.append_trace(handle.run_id, event)
        self.broadcast(event)
