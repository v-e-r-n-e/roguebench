"""SQLite + JSONL persistence, replay loader, leaderboard aggregation, and static export."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from roguebench.config import DATA_DIR


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    game TEXT NOT NULL,
    model_preset TEXT NOT NULL,
    model_name TEXT NOT NULL,
    provider TEXT NOT NULL,
    thinking INTEGER NOT NULL DEFAULT 0,
    vision INTEGER NOT NULL DEFAULT 0,
    auto_next_life INTEGER NOT NULL DEFAULT 0,
    max_lives INTEGER NOT NULL DEFAULT 0,
    config_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    agent_id TEXT,
    attempt_num INTEGER NOT NULL DEFAULT 1,
    suite_id TEXT,
    game TEXT NOT NULL,
    game_version TEXT NOT NULL,
    model_preset TEXT NOT NULL,
    model_name TEXT NOT NULL,
    provider TEXT NOT NULL,
    thinking INTEGER NOT NULL DEFAULT 0,
    vision INTEGER NOT NULL DEFAULT 0,
    seed INTEGER,
    status TEXT NOT NULL DEFAULT 'starting',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL,
    steps INTEGER NOT NULL DEFAULT 0,
    max_steps INTEGER NOT NULL DEFAULT 250,
    score INTEGER NOT NULL DEFAULT 0,
    normalized_score REAL NOT NULL DEFAULT 0.0,
    max_depth INTEGER NOT NULL DEFAULT 0,
    xp_level INTEGER NOT NULL DEFAULT 1,
    gold INTEGER NOT NULL DEFAULT 0,
    game_turns INTEGER NOT NULL DEFAULT 0,
    hp INTEGER,
    max_hp INTEGER,
    location TEXT NOT NULL DEFAULT '',
    cause_of_death TEXT NOT NULL DEFAULT '',
    won INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    avg_latency_ms REAL NOT NULL DEFAULT 0.0,
    avg_tok_per_s REAL NOT NULL DEFAULT 0.0,
    stuck_steps INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_model_game ON runs(model_name, game);
CREATE INDEX IF NOT EXISTS idx_agents_created ON agents(created_at DESC);
"""


class Storage:
    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or DATA_DIR
        self.runs_dir = self.data_dir / "runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.agents_dir = self.data_dir / "agents"
        self.agents_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "roguebench.db"
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            # Lightweight migrations for existing databases created before Agent support
            cols = {row[1] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "agent_id" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN agent_id TEXT")
            if "attempt_num" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN attempt_num INTEGER NOT NULL DEFAULT 1")
            # Prompt-cache totals (input tokens read from / written to the provider's cache)
            for col in ("cache_read_tokens", "cache_write_tokens"):
                if col not in cols:
                    conn.execute(f"ALTER TABLE runs ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_agent ON runs(agent_id, attempt_num)")
            # Mark any orphaned 'running' runs from a prior crash as stopped
            conn.execute(
                "UPDATE runs SET status='stopped', updated_at=? WHERE status IN ('starting', 'running', 'paused')",
                (time.time(),),
            )

    def run_dir(self, run_id: str) -> Path:
        p = self.runs_dir / run_id
        p.mkdir(parents=True, exist_ok=True)
        return p

    def agent_dir(self, agent_id: str) -> Path:
        p = self.agents_dir / agent_id
        p.mkdir(parents=True, exist_ok=True)
        return p

    def wiki_base_dir(self, run_id: str, agent_id: str | None = None) -> Path:
        """Return the directory that owns wiki/ for a run (the Agent dir if linked, else run dir)."""
        if agent_id:
            return self.agent_dir(agent_id)
        row = self.get_run(run_id)
        if row and row.get("agent_id"):
            return self.agent_dir(row["agent_id"])
        return self.run_dir(run_id)

    def create_agent(self, row: dict[str, Any]) -> None:
        now = time.time()
        row.setdefault("created_at", now)
        row.setdefault("updated_at", now)
        cols = list(row.keys())
        placeholders = ",".join("?" for _ in cols)
        sql = f"INSERT INTO agents ({','.join(cols)}) VALUES ({placeholders})"
        with self._lock, self._connect() as conn:
            conn.execute(sql, [row[c] for c in cols])
        self.agent_dir(row["id"])

    def update_agent(self, agent_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        assignments = ", ".join(f"{k}=?" for k in fields)
        values = list(fields.values()) + [agent_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE agents SET {assignments} WHERE id=?", values)

    def _enrich_agent(self, conn: sqlite3.Connection, agent: dict[str, Any]) -> dict[str, Any]:
        aid = agent["id"]
        runs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM runs WHERE agent_id=? ORDER BY attempt_num ASC, created_at ASC",
                (aid,),
            ).fetchall()
        ]
        active = next((r for r in runs if r["status"] in ("starting", "running", "paused")), None)
        latest = runs[-1] if runs else None
        best = max(runs, key=lambda r: (r["normalized_score"], r["score"], r["max_depth"], r["game_turns"])) if runs else None
        first = runs[0] if runs else None
        wiki_dir = self.agents_dir / aid / "wiki"
        wiki_pages = sum(1 for p in wiki_dir.rglob("*.md") if p.is_file()) if wiki_dir.is_dir() else 0
        agent["lives"] = len(runs)
        agent["active_run_id"] = active["id"] if active else None
        agent["latest_run_id"] = latest["id"] if latest else None
        agent["latest_status"] = latest["status"] if latest else "idle"
        agent["attempt1_score"] = round(float(first["normalized_score"]), 1) if first else 0.0
        agent["best_score"] = round(float(best["normalized_score"]), 1) if best else 0.0
        agent["best_depth"] = int(best["max_depth"]) if best else 0
        agent["best_xl"] = int(best["xp_level"]) if best else 1
        agent["best_run_id"] = best["id"] if best else None
        agent["wins"] = sum(1 for r in runs if r["won"])
        agent["total_steps"] = sum(int(r["steps"] or 0) for r in runs)
        agent["wiki_pages"] = wiki_pages
        agent["progression"] = [
            {
                "run_id": r["id"],
                "attempt_num": int(r.get("attempt_num") or (idx + 1)),
                "status": r["status"],
                "score": round(float(r["normalized_score"] or 0.0), 1),
                "depth": int(r["max_depth"] or 0),
                "xp_level": int(r["xp_level"] or 1),
                "steps": int(r["steps"] or 0),
                "cause_of_death": r.get("cause_of_death") or "",
            }
            for idx, r in enumerate(runs)
        ]
        return agent

    def get_agent(self, agent_id: str) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
            if not row:
                return None
            return self._enrich_agent(conn, dict(row))

    def list_agents(self, game: str | None = None, limit: int = 100) -> list[dict]:
        clauses = []
        params: list[Any] = []
        if game:
            clauses.append("game=?")
            params.append(game)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM agents {where} ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._enrich_agent(conn, dict(r)) for r in rows]

    def list_agent_runs(self, agent_id: str) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs WHERE agent_id=? ORDER BY attempt_num ASC, created_at ASC",
                (agent_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def next_attempt_num(self, agent_id: str) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(attempt_num), 0) FROM runs WHERE agent_id=?",
                (agent_id,),
            ).fetchone()
            return int(row[0] or 0) + 1

    def delete_agent(self, agent_id: str) -> bool:
        import shutil

        with self._lock, self._connect() as conn:
            run_ids = [r[0] for r in conn.execute("SELECT id FROM runs WHERE agent_id=?", (agent_id,)).fetchall()]
            conn.execute("DELETE FROM runs WHERE agent_id=?", (agent_id,))
            cur = conn.execute("DELETE FROM agents WHERE id=?", (agent_id,))
            deleted = cur.rowcount > 0
        for rid in run_ids:
            rdir = self.runs_dir / rid
            if rdir.exists():
                shutil.rmtree(rdir, ignore_errors=True)
        adir = self.agents_dir / agent_id
        if adir.exists():
            shutil.rmtree(adir, ignore_errors=True)
        return deleted

    def trace_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "trace.jsonl"

    def create_run(self, row: dict[str, Any]) -> None:
        now = time.time()
        row.setdefault("created_at", now)
        row.setdefault("updated_at", now)
        cols = list(row.keys())
        placeholders = ",".join("?" for _ in cols)
        sql = f"INSERT INTO runs ({','.join(cols)}) VALUES ({placeholders})"
        with self._lock, self._connect() as conn:
            conn.execute(sql, [row[c] for c in cols])

    def update_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        assignments = ", ".join(f"{k}=?" for k in fields)
        values = list(fields.values()) + [run_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE runs SET {assignments} WHERE id=?", values)

    def append_trace(self, run_id: str, event: dict[str, Any]) -> None:
        tp = self.trace_path(run_id)
        with tp.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(event, separators=(",", ":")) + "\n")

    def get_run(self, run_id: str) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            return dict(row) if row else None

    def delete_run(self, run_id: str) -> bool:
        import shutil

        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
            deleted = cur.rowcount > 0
        rdir = self.runs_dir / run_id
        if rdir.exists():
            shutil.rmtree(rdir, ignore_errors=True)
        return deleted

    def list_runs(self, game: str | None = None, model: str | None = None, limit: int = 100) -> list[dict]:
        clauses = []
        params: list[Any] = []
        if game:
            clauses.append("game=?")
            params.append(game)
        if model:
            clauses.append("model_name=?")
            params.append(model)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM runs {where} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def list_suspended_runs(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs WHERE status='suspended' ORDER BY created_at ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def load_trace(self, run_id: str, offset: int = 0, limit: int = 2000) -> list[dict]:
        tp = self.trace_path(run_id)
        if not tp.exists():
            return []
        items: list[dict] = []
        with tp.open("r", encoding="utf-8") as fp:
            for idx, line in enumerate(fp):
                if idx < offset:
                    continue
                if len(items) >= limit:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    items.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return items

    def get_leaderboard(self) -> dict:
        """Aggregate cross-game leaderboard grouped by (model_name, thinking, vision)."""
        with self._lock, self._connect() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM runs WHERE steps > 0 ORDER BY created_at DESC").fetchall()]

        games_order = ["adom", "nethack", "dcss", "brogue", "angband"]
        grouped: dict[tuple[str, int, int], dict] = {}

        for r in rows:
            key = (r["model_name"], int(r["thinking"]), int(r["vision"]))
            entry = grouped.setdefault(
                key,
                {
                    "model_name": r["model_name"],
                    "provider": r["provider"],
                    "thinking": bool(r["thinking"]),
                    "vision": bool(r["vision"]),
                    "total_runs": 0,
                    "wins": 0,
                    "avg_tok_per_s": [],
                    "games": {},
                },
            )
            entry["total_runs"] += 1
            if r["won"]:
                entry["wins"] += 1
            if r["avg_tok_per_s"] > 0:
                entry["avg_tok_per_s"].append(r["avg_tok_per_s"])

            g = r["game"]
            glist = entry["games"].setdefault(g, [])
            glist.append(r)

        leaderboard_rows = []
        for entry in grouped.values():
            per_game: dict[str, dict] = {}
            norm_scores = []
            for g in games_order:
                gruns = entry["games"].get(g, [])
                if not gruns:
                    continue
                best = max(gruns, key=lambda x: (x["normalized_score"], x["score"], x["max_depth"], x["game_turns"]))
                mean_norm = round(sum(x["normalized_score"] for x in gruns) / len(gruns), 2)
                norm_scores.append(mean_norm)
                per_game[g] = {
                    "runs": len(gruns),
                    "mean_norm": mean_norm,
                    "best_norm": best["normalized_score"],
                    "best_score": best["score"],
                    "best_depth": best["max_depth"],
                    "best_xl": best["xp_level"],
                    "best_turns": best["game_turns"],
                    "best_run_id": best["id"],
                    "wins": sum(1 for x in gruns if x["won"]),
                }

            composite = round(sum(norm_scores) / len(games_order), 2) if norm_scores else 0.0
            mean_covered = round(sum(norm_scores) / len(norm_scores), 2) if norm_scores else 0.0
            tps_list = entry["avg_tok_per_s"]
            leaderboard_rows.append(
                {
                    "model_name": entry["model_name"],
                    "provider": entry["provider"],
                    "thinking": entry["thinking"],
                    "vision": entry["vision"],
                    "games_covered": len(per_game),
                    "total_runs": entry["total_runs"],
                    "wins": entry["wins"],
                    "composite_score": composite,
                    "mean_covered_score": mean_covered,
                    "avg_tok_per_s": round(sum(tps_list) / len(tps_list), 1) if tps_list else 0.0,
                    "per_game": per_game,
                }
            )

        leaderboard_rows.sort(key=lambda x: (x["composite_score"], x["mean_covered_score"], x["total_runs"]), reverse=True)
        return {
            "games": games_order,
            "generated_at": time.time(),
            "entries": leaderboard_rows,
        }

    def export_static_bundle(self, out_dir: Path, max_runs: int = 50) -> Path:
        """Export leaderboard + run metadata + traces as static JSON for publishing online."""
        out_dir.mkdir(parents=True, exist_ok=True)
        runs_out = out_dir / "runs"
        runs_out.mkdir(exist_ok=True)

        lb = self.get_leaderboard()
        runs = self.list_runs(limit=max_runs)
        (out_dir / "leaderboard.json").write_text(json.dumps(lb, indent=2), encoding="utf-8")
        (out_dir / "runs.json").write_text(json.dumps(runs, indent=2), encoding="utf-8")

        for r in runs:
            trace = self.load_trace(r["id"])
            (runs_out / f"{r['id']}.json").write_text(
                json.dumps({"run": r, "trace": trace}, separators=(",", ":")),
                encoding="utf-8",
            )
        return out_dir
