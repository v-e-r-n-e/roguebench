"""FastAPI + WebSocket server for RogueBench public arena & password-protected /admin control room."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from roguebench import social
from roguebench.backup import BackupManager, build_backup_archive, list_r2_backups, r2_configured
from roguebench.config import RunConfig, key_proxy, load_custom_models
from roguebench.games import ADAPTERS, list_adapters
from roguebench.runner import RunManager
from roguebench.storage import Storage
from roguebench.wiki import AgentWiki


STATIC_DIR = Path(__file__).resolve().parent / "static"
storage = Storage()
backups = BackupManager(storage)
manager = RunManager(storage, on_run_finished=lambda _rid, _st: backups.mark_dirty())
SHUTDOWN_EVENT = threading.Event()


def begin_graceful_shutdown() -> None:
    """Called immediately on SIGTERM/SIGINT before Uvicorn waits on open WebSockets."""
    SHUTDOWN_EVENT.set()
    manager.request_suspend_all()

# Auth & rate-limiting state
COOKIE_NAME = "rb_admin"
SESSION_TTL_S = 90 * 24 * 3600
_EPHEMERAL_SECRET = secrets.token_hex(32)
_FAILED_LOGINS: dict[str, list[float]] = defaultdict(list)
_VENICE_CACHE: dict[str, Any] = {"ts": 0.0, "models": []}


def _admin_password() -> str:
    return os.environ.get("ROGUEBENCH_ADMIN_PASSWORD", "").strip()


def _session_secret() -> bytes:
    val = os.environ.get("ROGUEBENCH_SESSION_SECRET", "").strip() or _EPHEMERAL_SECRET
    return val.encode("utf-8")


def _client_ip(request: Request) -> str:
    for hdr in ("cf-connecting-ip", "x-forwarded-for"):
        val = request.headers.get(hdr)
        if val:
            return val.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    if request.headers.get("x-forwarded-proto", "").lower() == "https":
        return True
    if request.headers.get("cf-visitor", "").find('"https"') != -1:
        return True
    return False


def _sign_session(exp: int) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"role": "admin", "exp": exp}).encode("utf-8")).decode("ascii")
    sig = hmac.new(_session_secret(), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _verify_session(token: str) -> bool:
    if not token or "." not in token:
        return False
    payload, sig = token.rsplit(".", 1)
    expected = hmac.new(_session_secret(), payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        data = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")).decode("utf-8"))
        return data.get("role") == "admin" and int(data.get("exp", 0)) > int(time.time())
    except Exception:
        return False


def _is_admin_request(request: Request) -> bool:
    pw = _admin_password()
    if not pw:
        return False
    # 1. Signed HttpOnly session cookie
    cookie = request.cookies.get(COOKIE_NAME, "")
    if cookie and _verify_session(cookie):
        return True
    # 2. Bearer token for CLI / scripts
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        supplied = auth[7:].strip()
        if supplied and hmac.compare_digest(supplied, pw):
            return True
    return False


def _require_admin(request: Request) -> None:
    if not _admin_password():
        raise HTTPException(
            status_code=503,
            detail="Admin access is disabled until ROGUEBENCH_ADMIN_PASSWORD is configured.",
        )
    if not _is_admin_request(request):
        raise HTTPException(status_code=401, detail="Admin authentication required.")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    manager.bind_loop(asyncio.get_running_loop())
    backups.start()
    manager.resume_suspended_runs()
    yield
    manager.shutdown_all(save_for_resume=True, join_timeout=8.0)
    backups.stop()


app = FastAPI(title="RogueBench", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


class LoginRequest(BaseModel):
    password: str


class StartRunRequest(BaseModel):
    game: str
    model_preset: str = "venice"
    model_override: str | None = None
    base_url_override: str | None = None
    provider_override: str | None = None
    enable_thinking: bool | None = None
    vision: bool = False
    observation: Literal["text", "image", "hybrid"] | None = None
    image_scale: float = Field(1.0, ge=0.5, le=3)
    history_window: int = Field(16, ge=0)
    max_steps: int = 250
    seed: int | None = None
    character_name: str = "RogueBot"
    step_delay_ms: int = 60
    agent_id: str | None = None
    agent_name: str | None = None
    auto_next_life: bool = False
    max_lives: int = 0
    extra: dict[str, Any] = {}


class LaunchSuiteRequest(BaseModel):
    games: list[str] = list(ADAPTERS.keys())
    model_preset: str = "venice"
    model_override: str | None = None
    base_url_override: str | None = None
    provider_override: str | None = None
    enable_thinking: bool | None = None
    vision: bool = False
    observation: Literal["text", "image", "hybrid"] | None = None
    image_scale: float = Field(1.0, ge=0.5, le=3)
    history_window: int = Field(16, ge=0)
    max_steps: int = 250
    seed: int | None = 42
    agent_name: str | None = None
    auto_next_life: bool = False
    max_lives: int = 0


class NextLifeRequest(BaseModel):
    max_steps: int | None = None
    seed: int | None = None


class AgentSettingsRequest(BaseModel):
    name: str | None = None
    auto_next_life: bool | None = None
    max_lives: int | None = None


class ManualKeysRequest(BaseModel):
    keys: str


class ContinueRunRequest(BaseModel):
    extra_steps: int = 0


class StepBudgetRequest(BaseModel):
    max_steps: int = Field(ge=1, le=5000, strict=True)


# -------------------- Public Spectator Routes --------------------


def _arena(run: dict | None) -> HTMLResponse:
    meta = social.metadata(run) if run else social.DEFAULT_META
    head, delim, body = (STATIC_DIR / "index.html").read_text(encoding="utf-8").partition("<style>")
    head = head.format(**{k: escape(v) for k, v in meta.items()})
    return HTMLResponse(head + delim + body, headers={"Cache-Control": "no-cache"})


def _shared_run(run_id: str) -> dict:
    run = storage.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
def index() -> HTMLResponse:
    # Old /#run/... URLs reach the server as /, with no fragment.
    active = manager.active_runs()
    return _arena(max(active, key=lambda r: r["created_at"], default=None))


@app.api_route("/run/{run_id}", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
def shared_run(run_id: str) -> HTMLResponse:
    return _arena(_shared_run(run_id))


@lru_cache(maxsize=32)
def _render_run_card(run_id: str, updated_at: float) -> bytes:
    # Cache on the real database revision, never on an arbitrary crawler query string.
    run = _shared_run(run_id)
    handle = manager.get_handle(run_id)
    frame = handle.last_frame if handle else None
    screen = frame.get("screen") if frame else storage.latest_screen(run_id)
    return social.render_card(run, screen)


@app.api_route("/run/{run_id}/card.png", methods=["GET", "HEAD"], include_in_schema=False)
def run_card(run_id: str) -> Response:
    run = _shared_run(run_id)
    return Response(_render_run_card(run_id, run["updated_at"]), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=10, must-revalidate"})


@app.get("/admin", response_class=HTMLResponse)
def admin_page() -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / "admin.html").read_text(encoding="utf-8"))


# The link preview image and tab icon, drawn by scripts/make_social_card.py
@app.get("/social-card.png", include_in_schema=False)
def social_card() -> FileResponse:
    return FileResponse(STATIC_DIR / "social-card.png", media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/favicon.png", include_in_schema=False)
@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.png", media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/meta")
def get_meta(request: Request) -> dict:
    return {
        "version": "0.2.0",
        "public_mode": True,
        "is_admin": _is_admin_request(request),
        "admin_configured": bool(_admin_password()),
        "games": list_adapters(),
        "models": [m.to_public_dict() for m in load_custom_models().values()],
    }


@app.get("/api/agents")
def get_agents(game: str | None = None, limit: int = 100) -> dict:
    return {"agents": storage.list_agents(game=game, limit=limit)}


@app.get("/api/agents/{agent_id}")
def get_agent(agent_id: str) -> dict:
    agent = storage.get_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    runs = storage.list_agent_runs(agent_id)
    for r in runs:
        r["resumable"] = manager.is_resumable(r["id"])
    return {"agent": agent, "runs": runs}


@app.get("/api/agents/{agent_id}/wiki")
def get_agent_wiki(agent_id: str) -> dict:
    agent = storage.get_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    wiki = AgentWiki(storage.agent_dir(agent_id))
    return {"agent_id": agent_id, "agent_name": agent["name"], "pages": wiki.export_all()}


@app.get("/api/runs")
def get_runs(request: Request, game: str | None = None, model: str | None = None, limit: int = 100) -> dict:
    runs = storage.list_runs(game=game, model=model, limit=limit)
    for r in runs:
        h = manager.get_handle(r["id"])
        if h and h.last_frame:
            r["last_frame"] = h.last_frame
        r["resumable"] = manager.is_resumable(r["id"])
    if _is_admin_request(request):
        return {"runs": runs, "spectator_connections": manager.spectator_connections}
    return {"runs": runs}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    run = storage.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    h = manager.get_handle(run_id)
    if h and h.last_frame:
        run["last_frame"] = h.last_frame
    run["resumable"] = manager.is_resumable(run_id)
    if run.get("agent_id"):
        run["agent"] = storage.get_agent(run["agent_id"])
    return run


@app.get("/api/runs/{run_id}/trace")
def get_run_trace(run_id: str, offset: int = 0, limit: int = 2000) -> dict:
    run = storage.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.get("agent_id"):
        run["agent"] = storage.get_agent(run["agent_id"])
    trace = storage.load_trace(run_id, offset=offset, limit=limit)
    return {"run": run, "trace": trace}


@app.get("/api/runs/{run_id}/cast")
def get_run_cast(run_id: str):
    cast = storage.run_dir(run_id) / "session.cast"
    if not cast.exists():
        raise HTTPException(status_code=404, detail="Cast not found")
    return FileResponse(str(cast), media_type="application/x-asciicast", filename=f"{run_id}.cast")


@app.get("/api/runs/{run_id}/wiki")
def get_run_wiki(run_id: str) -> dict:
    run = storage.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    run_dir = storage.run_dir(run_id)
    wiki = AgentWiki(storage.wiki_base_dir(run_id, run.get("agent_id")))
    compactions: list[dict] = []
    clog = run_dir / "compaction_log.jsonl"
    if clog.exists():
        for line in clog.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                compactions.append(json.loads(line))
            except Exception:
                pass
    compacted_summary = ""
    ckpt_path = run_dir / "checkpoint.json"
    if ckpt_path.exists():
        try:
            ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
            if isinstance(ckpt, dict):
                compacted_summary = str(ckpt.get("compacted_summary") or "")
        except Exception:
            pass
    return {
        "run_id": run_id,
        "agent_id": run.get("agent_id"),
        "attempt_num": int(run.get("attempt_num") or 1),
        "pages": wiki.export_all(),
        "compactions": compactions,
        "compacted_summary": compacted_summary,
    }


@app.get("/api/leaderboard")
def get_leaderboard() -> dict:
    return storage.get_leaderboard()


@app.websocket("/ws/live")
async def ws_live(websocket: WebSocket) -> None:
    await websocket.accept()
    queue = manager.subscribe()
    last_ping = time.monotonic()
    try:
        await websocket.send_json({"type": "hello", "active": manager.active_runs()})
        while not SHUTDOWN_EVENT.is_set():
            try:
                # Already-encoded JSON text, shared by every viewer (see RunManager.broadcast).
                text = await asyncio.wait_for(queue.get(), timeout=0.5)
                await websocket.send_text(text)
            except asyncio.TimeoutError:
                if SHUTDOWN_EVENT.is_set():
                    break
                now = time.monotonic()
                if now - last_ping >= 20.0:
                    last_ping = now
                    await websocket.send_json({"type": "ping"})
        if SHUTDOWN_EVENT.is_set():
            try:
                await websocket.close(code=1012)
            except Exception:
                pass
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        manager.unsubscribe(queue)


# -------------------- Admin Auth & Control Routes --------------------


@app.get("/api/admin/me")
def admin_me(request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return {
        "authenticated": _is_admin_request(request),
        "admin_configured": bool(_admin_password()),
        "venice_configured": bool(key_proxy() or os.environ.get("VENICE_API_KEY", "").strip()),
    }


@app.post("/api/admin/login")
def admin_login(req: LoginRequest, request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    pw = _admin_password()
    if not pw:
        raise HTTPException(status_code=503, detail="Admin password is not configured on this server.")

    ip = _client_ip(request)
    now = time.time()
    recent = [ts for ts in _FAILED_LOGINS[ip] if now - ts < 300.0]
    _FAILED_LOGINS[ip] = recent
    if len(recent) >= 8:
        raise HTTPException(status_code=429, detail="Too many failed login attempts. Try again in 5 minutes.")

    if not hmac.compare_digest(req.password or "", pw):
        _FAILED_LOGINS[ip].append(now)
        raise HTTPException(status_code=401, detail="Invalid password.")

    _FAILED_LOGINS[ip].clear()
    exp = int(now) + SESSION_TTL_S
    token = _sign_session(exp)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_S,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
        path="/",
    )
    return {"authenticated": True}


@app.post("/api/admin/logout")
def admin_logout(response: Response) -> dict:
    response.delete_cookie(key=COOKIE_NAME, path="/")
    return {"authenticated": False}


@app.get("/api/admin/venice/models")
def admin_venice_models(request: Request, refresh: bool = False) -> dict:
    _require_admin(request)
    # Through the key proxy when it's configured, so the Venice key needn't be on this server.
    proxy = key_proxy()
    if proxy:
        models_url, api_key = f"{proxy[0]}/llm/venice/models", proxy[1]
    else:
        models_url, api_key = "https://api.venice.ai/api/v1/models", os.environ.get("VENICE_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="VENICE_API_KEY is not set on this server.")

    now = time.time()
    if not refresh and _VENICE_CACHE["models"] and (now - _VENICE_CACHE["ts"]) < 300.0:
        return {"models": _VENICE_CACHE["models"], "cached": True}

    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.get(
                models_url,
                headers={"Authorization": f"Bearer {api_key}"},
            )
            r.raise_for_status()
            raw = r.json().get("data", [])
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Venice API error: {exc}") from exc

    models = []
    for m in raw:
        mtype = m.get("type", "text")
        if mtype not in ("text", "chat", ""):
            continue
        spec = m.get("model_spec") or {}
        caps = spec.get("capabilities") or {}
        models.append(
            {
                "id": m.get("id", ""),
                "name": spec.get("name") or m.get("id", ""),
                "context_tokens": spec.get("availableContextTokens") or 0,
                "supports_vision": bool(caps.get("supportsVision")),
                "supports_reasoning": bool(caps.get("supportsReasoning")),
                "offline": bool(spec.get("offline")),
            }
        )
    models = [m for m in models if m["id"] and not m["offline"]]
    _VENICE_CACHE["ts"] = now
    _VENICE_CACHE["models"] = models
    return {"models": models, "cached": False}


@app.post("/api/runs")
def create_run(req: StartRunRequest, request: Request) -> dict:
    _require_admin(request)
    try:
        cfg = RunConfig(
            game=req.game,
            model_preset=req.model_preset,
            model_override=req.model_override or None,
            base_url_override=req.base_url_override or None,
            provider_override=req.provider_override or None,
            enable_thinking=req.enable_thinking,
            vision=req.vision,
            observation=req.observation,
            image_scale=req.image_scale,
            history_window=req.history_window,
            max_steps=max(1, min(5000, req.max_steps)),
            seed=req.seed,
            character_name=req.character_name or "RogueBot",
            step_delay_ms=max(0, min(2000, req.step_delay_ms)),
            agent_id=req.agent_id or None,
            agent_name=req.agent_name or None,
            auto_next_life=req.auto_next_life,
            max_lives=max(0, min(100, req.max_lives)),
            extra=req.extra,
        )
        run_id = manager.start_run(cfg)
        run = storage.get_run(run_id)
        return {"run_id": run_id, "agent_id": run.get("agent_id") if run else cfg.agent_id, "run": run}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/agents/{agent_id}/next-life")
def start_agent_next_life(agent_id: str, request: Request, req: NextLifeRequest | None = None) -> dict:
    _require_admin(request)
    try:
        ms = max(1, min(5000, req.max_steps)) if (req and req.max_steps is not None) else None
        sd = req.seed if req else None
        run_id = manager.start_agent_life(agent_id, max_steps=ms, seed=sd)
        return {"run_id": run_id, "agent_id": agent_id, "run": storage.get_run(run_id)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/agents/{agent_id}/settings")
def update_agent_settings(agent_id: str, req: AgentSettingsRequest, request: Request) -> dict:
    _require_admin(request)
    if not storage.get_agent(agent_id):
        raise HTTPException(status_code=404, detail="Agent not found")
    fields: dict[str, Any] = {}
    if req.name is not None and req.name.strip():
        fields["name"] = req.name.strip()[:80]
    if req.auto_next_life is not None:
        fields["auto_next_life"] = int(bool(req.auto_next_life))
    if req.max_lives is not None:
        fields["max_lives"] = max(0, min(100, req.max_lives))
    storage.update_agent(agent_id, **fields)
    return {"agent": storage.get_agent(agent_id)}


@app.delete("/api/agents/{agent_id}")
def delete_agent(agent_id: str, request: Request) -> dict:
    _require_admin(request)
    for r in storage.list_agent_runs(agent_id):
        manager.stop_run(r["id"])
    ok = storage.delete_agent(agent_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Agent not found")
    backups.mark_dirty()
    return {"deleted": True, "agent_id": agent_id}


@app.post("/api/suites")
def create_suite(req: LaunchSuiteRequest, request: Request) -> dict:
    _require_admin(request)
    games = [g for g in req.games if g in ADAPTERS]
    if not games:
        raise HTTPException(status_code=400, detail="No valid games selected.")
    return manager.launch_suite(
        games=games,
        model_preset=req.model_preset,
        model_override=req.model_override or None,
        base_url_override=req.base_url_override or None,
        provider_override=req.provider_override or None,
        enable_thinking=req.enable_thinking,
        vision=req.vision,
        observation=req.observation,
        image_scale=req.image_scale,
        history_window=req.history_window,
        max_steps=max(1, min(5000, req.max_steps)),
        seed=req.seed,
        agent_name=req.agent_name or None,
        auto_next_life=req.auto_next_life,
        max_lives=max(0, min(100, req.max_lives)),
    )


@app.post("/api/runs/{run_id}/stop")
def stop_run(run_id: str, request: Request) -> dict:
    _require_admin(request)
    return {"stopped": manager.stop_run(run_id)}


@app.post("/api/runs/{run_id}/suspend")
def suspend_run(run_id: str, request: Request) -> dict:
    _require_admin(request)
    return {"suspended": manager.suspend_run(run_id)}


@app.post("/api/runs/{run_id}/continue")
def continue_run(run_id: str, request: Request, req: ContinueRunRequest | None = None) -> dict:
    _require_admin(request)
    try:
        extra = max(0, min(5000, req.extra_steps)) if req else 0
        rid = manager.resume_run(run_id, extra_steps=extra)
        return {"run_id": rid, "run": storage.get_run(rid)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/runs/{run_id}/budget")
def set_step_budget(run_id: str, req: StepBudgetRequest, request: Request) -> dict:
    _require_admin(request)
    try:
        manager.set_step_budget(run_id, req.max_steps)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"max_steps": req.max_steps}


@app.post("/api/runs/{run_id}/pause")
def pause_run(run_id: str, request: Request) -> dict:
    _require_admin(request)
    return {"paused": manager.pause_run(run_id, True)}


@app.post("/api/runs/{run_id}/resume")
def resume_run(run_id: str, request: Request) -> dict:
    _require_admin(request)
    return {"resumed": manager.pause_run(run_id, False)}


@app.post("/api/runs/{run_id}/keys")
def send_keys(run_id: str, req: ManualKeysRequest, request: Request) -> dict:
    _require_admin(request)
    ok = manager.send_manual_keys(run_id, req.keys)
    if not ok:
        raise HTTPException(status_code=404, detail="Active run not found")
    return {"queued": True}


@app.delete("/api/runs/{run_id}")
def delete_run(run_id: str, request: Request) -> dict:
    _require_admin(request)
    manager.stop_run(run_id)
    ok = storage.delete_run(run_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Run not found")
    backups.mark_dirty()
    return {"deleted": True, "run_id": run_id}


@app.get("/api/admin/backups")
def admin_list_backups(request: Request) -> dict:
    _require_admin(request)
    items = []
    list_err = ""
    if r2_configured():
        try:
            items = list_r2_backups(limit=100)
        except Exception as exc:
            list_err = str(exc)
    return {
        "status": backups.status(),
        "objects": items,
        "list_error": list_err,
    }


@app.post("/api/admin/backups/now")
def admin_backup_now(request: Request) -> dict:
    _require_admin(request)
    try:
        res = backups.run_backup_now(reason="manual")
        return {"ok": True, "backup": res}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/admin/backups/download")
def admin_backup_download(request: Request):
    import tempfile

    _require_admin(request)
    ts_slug = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    with tempfile.TemporaryDirectory(prefix="rb_dl_") as td:
        archive = Path(td) / f"roguebench-{ts_slug}.tar.gz"
        build_backup_archive(storage, archive)
        data = archive.read_bytes()
    return StreamingResponse(
        iter([data]),
        media_type="application/gzip",
        headers={"Content-Disposition": f'attachment; filename="roguebench-{ts_slug}.tar.gz"'},
    )
