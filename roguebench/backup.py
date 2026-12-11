"""Consistent SQLite VACUUM INTO + trace/cast backup engine with Cloudflare R2 sync."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from roguebench.config import key_proxy
from roguebench.storage import Storage


def _r2_config() -> tuple[str, str, str]:
    acct = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    bucket = os.environ.get("ROGUEBENCH_R2_BUCKET", "roguebench-backups").strip()
    return acct, token, bucket


def r2_configured() -> bool:
    # The key proxy writes to the bucket itself, so it needs no Cloudflare credentials here.
    if key_proxy():
        return True
    acct, token, bucket = _r2_config()
    return bool(acct and token and bucket)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_backup_archive(storage: Storage, out_path: Path) -> dict[str, Any]:
    """Create a consistent .tar.gz archive using SQLite VACUUM INTO + integrity verification."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="rb_backup_") as td:
        tmp_dir = Path(td)
        snap_db = tmp_dir / "roguebench.db"

        # 1. Atomic consistent SQLite snapshot via VACUUM INTO (never byte-copy live WAL DB)
        with storage._lock, storage._connect() as conn:
            conn.execute("VACUUM INTO ?", (str(snap_db),))

        # 2. Verify snapshot integrity strictly before archiving
        vconn = sqlite3.connect(str(snap_db))
        try:
            row = vconn.execute("PRAGMA integrity_check").fetchone()
            if not row or row[0] != "ok":
                raise RuntimeError(f"SQLite snapshot integrity check failed: {row}")
            run_count = vconn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        finally:
            vconn.close()

        db_sha = _sha256_file(snap_db)

        # 3. Collect trace/cast/postmortem artifacts (skip symlinks & temporary game state)
        included_files: list[tuple[Path, str]] = []
        runs_root = storage.runs_dir
        if runs_root.exists():
            for run_dir in sorted(runs_root.iterdir()):
                if not run_dir.is_dir():
                    continue
                rid = run_dir.name
                for fname in (
                    "trace.jsonl",
                    "session.cast",
                    "checkpoint.json",
                    "compaction_log.jsonl",
                    "scratchpad.json",
                    "scratchpad.md",
                ):
                    p = run_dir / fname
                    if p.is_file() and not p.is_symlink():
                        included_files.append((p, f"runs/{rid}/{fname}"))
                # Unbounded agent wiki pages (preserve nested folder structure)
                wiki_root = run_dir / "wiki"
                if wiki_root.is_dir():
                    for p in sorted(wiki_root.rglob("*.md")):
                        if p.is_file() and not p.is_symlink():
                            rel = p.relative_to(run_dir)
                            included_files.append((p, f"runs/{rid}/{rel.as_posix()}"))
                # Postmortems and native game save files (for resuming runs after restore)
                for pattern in (
                    "home/.adom.data/*.flg",
                    "home/.adom.data/savedg/*.svg",
                    "nhdir/xlogfile",
                    "nhdir/logfile",
                    "nhdir/save/*",
                    "morgue/*.txt",
                    "saves/*.cs",
                    "*.broguesave",
                    "var_angband/save/*",
                ):
                    for p in run_dir.glob(pattern):
                        if p.is_file() and not p.is_symlink():
                            rel = p.relative_to(run_dir)
                            included_files.append((p, f"runs/{rid}/{rel.as_posix()}"))

        # Persistent Agent wikis (data/agents/<agent_id>/wiki/**/*.md)
        agents_root = storage.agents_dir
        if agents_root.exists():
            for agent_dir in sorted(agents_root.iterdir()):
                if not agent_dir.is_dir():
                    continue
                aid = agent_dir.name
                wiki_root = agent_dir / "wiki"
                if wiki_root.is_dir():
                    for p in sorted(wiki_root.rglob("*.md")):
                        if p.is_file() and not p.is_symlink():
                            rel = p.relative_to(agent_dir)
                            included_files.append((p, f"agents/{aid}/{rel.as_posix()}"))

        manifest = {
            "version": 1,
            "created_at": time.time(),
            "created_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "run_count": int(run_count),
            "db_sha256": db_sha,
            "artifact_count": len(included_files),
        }
        manifest_path = tmp_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        # 4. Write compressed tar.gz atomically
        tmp_tar = tmp_dir / "backup.tar.gz"
        with tarfile.open(tmp_tar, "w:gz", compresslevel=6) as tf:
            tf.add(snap_db, arcname="roguebench.db")
            tf.add(manifest_path, arcname="manifest.json")
            for src, arc in included_files:
                try:
                    tf.add(src, arcname=arc)
                except OSError:
                    pass

        out_path.write_bytes(tmp_tar.read_bytes())
        manifest["archive_bytes"] = out_path.stat().st_size
        manifest["archive_sha256"] = _sha256_file(out_path)
        return manifest


def upload_to_r2(archive_path: Path, key: str) -> dict[str, Any]:
    proxy = key_proxy()
    if proxy:
        data = archive_path.read_bytes()
        with httpx.Client(timeout=180.0) as client:
            resp = client.put(
                f"{proxy[0]}/backups/{key}",
                headers={"Authorization": f"Bearer {proxy[1]}", "Content-Type": "application/gzip"},
                content=data,
            )
            resp.raise_for_status()
            return resp.json()

    acct, token, bucket = _r2_config()
    if not (acct and token and bucket):
        raise RuntimeError("Cloudflare R2 backup is not configured (set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN).")

    url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/r2/buckets/{bucket}/objects/{key}"
    data = archive_path.read_bytes()
    with httpx.Client(timeout=180.0) as client:
        resp = client.put(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/gzip",
            },
            content=data,
        )
        resp.raise_for_status()
        body = resp.json()
        if not body.get("success"):
            raise RuntimeError(f"R2 upload failed: {body}")
        return body.get("result") or {"key": key, "size": len(data)}


def list_r2_backups(limit: int = 100) -> list[dict[str, Any]]:
    proxy = key_proxy()
    acct, token, bucket = _r2_config()
    if proxy:
        with httpx.Client(timeout=30.0) as client:
            resp = client.get(
                f"{proxy[0]}/backups",
                headers={"Authorization": f"Bearer {proxy[1]}"},
                params={"limit": limit},
            )
            resp.raise_for_status()
            objs = resp.json().get("objects") or []
    elif acct and token and bucket:
        url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/r2/buckets/{bucket}/objects"
        with httpx.Client(timeout=30.0) as client:
            resp = client.get(url, headers={"Authorization": f"Bearer {token}"}, params={"per_page": limit})
            resp.raise_for_status()
            objs = resp.json().get("result") or []
    else:
        return []
    items = [
        {
            "key": o.get("key", ""),
            "size": int(o.get("size") or 0),
            "last_modified": o.get("last_modified") or o.get("uploaded") or "",
            "etag": o.get("etag") or "",
        }
        for o in objs
    ]
    items.sort(key=lambda x: x["last_modified"], reverse=True)
    return items


def delete_r2_object(key: str) -> None:
    proxy = key_proxy()
    if proxy:
        # The proxy refuses to delete recent snapshots; pruning just tries again next time.
        with httpx.Client(timeout=30.0) as client:
            client.delete(f"{proxy[0]}/backups/{key}", headers={"Authorization": f"Bearer {proxy[1]}"})
        return
    acct, token, bucket = _r2_config()
    if not (acct and token and bucket):
        return
    url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/r2/buckets/{bucket}/objects/{key}"
    with httpx.Client(timeout=30.0) as client:
        client.delete(url, headers={"Authorization": f"Bearer {token}"})


@dataclass
class BackupManager:
    storage: Storage
    interval_hours: float = field(default_factory=lambda: float(os.environ.get("ROGUEBENCH_BACKUP_INTERVAL_HOURS", "6")))
    keep_snapshots: int = field(default_factory=lambda: int(os.environ.get("ROGUEBENCH_BACKUP_KEEP", "60")))
    post_run_debounce_s: float = 45.0

    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _wake: threading.Event = field(default_factory=threading.Event, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _dirty_at: float | None = field(default=None, init=False)
    _last_backup_ts: float = field(default=0.0, init=False)
    _last_result: dict[str, Any] | None = field(default=None, init=False)
    _last_error: str = field(default="", init=False)
    _in_progress: bool = field(default=False, init=False)

    def start(self) -> None:
        if not r2_configured():
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="roguebench-r2-backup", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def mark_dirty(self) -> None:
        """Schedule a debounced backup shortly after a benchmark run finishes."""
        if not r2_configured():
            return
        with self._lock:
            self._dirty_at = time.time()
        self._wake.set()

    def status(self) -> dict[str, Any]:
        acct, _, bucket = _r2_config()
        return {
            "r2_configured": r2_configured(),
            "bucket": f"{bucket} (via key proxy)" if key_proxy() else (bucket if acct else ""),
            "interval_hours": self.interval_hours,
            "keep_snapshots": self.keep_snapshots,
            "in_progress": self._in_progress,
            "last_backup_ts": self._last_backup_ts,
            "last_result": self._last_result,
            "last_error": self._last_error,
        }

    def run_backup_now(self, reason: str = "manual") -> dict[str, Any]:
        with self._lock:
            if self._in_progress:
                raise RuntimeError("A backup is already running.")
            self._in_progress = True
            self._dirty_at = None

        try:
            ts_slug = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
            key = f"snapshots/roguebench-{ts_slug}.tar.gz"
            with tempfile.TemporaryDirectory(prefix="rb_r2_") as td:
                archive = Path(td) / f"roguebench-{ts_slug}.tar.gz"
                manifest = build_backup_archive(self.storage, archive)
                upload_to_r2(archive, key)
                upload_to_r2(archive, "latest.tar.gz")

            self._prune_old_snapshots()
            result = {
                "key": key,
                "reason": reason,
                "ts": time.time(),
                **manifest,
            }
            self._last_backup_ts = result["ts"]
            self._last_result = result
            self._last_error = ""
            return result
        except Exception as exc:
            self._last_error = str(exc)[:400]
            raise
        finally:
            with self._lock:
                self._in_progress = False

    def _prune_old_snapshots(self) -> None:
        if self.keep_snapshots <= 0:
            return
        try:
            objs = list_r2_backups(limit=250)
            snaps = [o for o in objs if o["key"].startswith("snapshots/roguebench-")]
            snaps.sort(key=lambda x: x["key"], reverse=True)
            for old in snaps[self.keep_snapshots :]:
                delete_r2_object(old["key"])
        except Exception:
            pass

    def _loop(self) -> None:
        interval_s = max(300.0, self.interval_hours * 3600.0)
        while not self._stop.is_set():
            self._wake.wait(timeout=30.0)
            self._wake.clear()
            if self._stop.is_set():
                break

            now = time.time()
            should_run = False
            reason = "scheduled"

            with self._lock:
                dirty_at = self._dirty_at
            if dirty_at is not None and (now - dirty_at) >= self.post_run_debounce_s:
                should_run = True
                reason = "post-run"
            elif self._last_backup_ts == 0.0 and self.storage.list_runs(limit=1):
                should_run = True
                reason = "startup"
            elif self._last_backup_ts > 0.0 and (now - self._last_backup_ts) >= interval_s:
                should_run = True
                reason = "scheduled"

            if should_run:
                try:
                    self.run_backup_now(reason=reason)
                except Exception:
                    pass
