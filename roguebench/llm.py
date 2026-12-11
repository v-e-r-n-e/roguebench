"""Multi-provider LLM client (Flare DS4.1 Flash, OpenAI-compat, OpenRouter, Anthropic, Gemini)."""

from __future__ import annotations

import base64
import io
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

from roguebench.config import ModelSpec
from roguebench.pty_term import ScreenSnapshot, TOKEN_RE, encode_keys


VGA_FONT_PATH = Path(__file__).resolve().parent / "static" / "ibm_vga_9x16.ttf"

# Exact 16-colour VGA palette matching the web terminal in index.html
VGA_FG: dict[str, tuple[int, int, int]] = {
    "black": (85, 85, 85),
    "brightblack": (85, 85, 85),
    "red": (204, 34, 34),
    "brightred": (255, 85, 85),
    "green": (0, 170, 0),
    "brightgreen": (85, 255, 85),
    "brown": (170, 85, 0),
    "brightbrown": (255, 255, 85),
    "yellow": (170, 85, 0),
    "brightyellow": (255, 255, 85),
    "blue": (76, 92, 255),
    "brightblue": (124, 136, 255),
    "magenta": (187, 51, 187),
    "brightmagenta": (255, 85, 255),
    "cyan": (0, 170, 170),
    "brightcyan": (85, 255, 255),
    "white": (170, 170, 170),
    "brightwhite": (255, 255, 255),
    "default": (170, 170, 170),
}

VGA_BG: dict[str, tuple[int, int, int]] = {
    "black": (0, 0, 0),
    "brightblack": (85, 85, 85),
    "red": (170, 0, 0),
    "brightred": (255, 85, 85),
    "green": (0, 170, 0),
    "brightgreen": (85, 255, 85),
    "brown": (170, 85, 0),
    "brightbrown": (255, 255, 85),
    "yellow": (170, 85, 0),
    "brightyellow": (255, 255, 85),
    "blue": (0, 0, 170),
    "brightblue": (85, 85, 255),
    "magenta": (170, 0, 170),
    "brightmagenta": (255, 85, 255),
    "cyan": (0, 170, 170),
    "brightcyan": (85, 255, 255),
    "white": (170, 170, 170),
    "brightwhite": (255, 255, 255),
}


def _vga_rgb(color: str | None, is_bg: bool = False, bold: bool = False) -> tuple[int, int, int] | None:
    if not color:
        return None
    if len(color) == 6 and all(c in "0123456789abcdefABCDEF" for c in color):
        return (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))
    if is_bg:
        return VGA_BG.get(color)
    if bold and not color.startswith("bright"):
        return VGA_FG.get("bright" + color) or VGA_FG.get(color)
    return VGA_FG.get(color)


@lru_cache(maxsize=4)
def _load_terminal_font(px: int = 16):
    from PIL import ImageFont

    if VGA_FONT_PATH.is_file():
        try:
            return ImageFont.truetype(str(VGA_FONT_PATH), px)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=px)
    except TypeError:
        return ImageFont.load_default()


def screen_pixels(cols: int, rows: int, scale: float) -> tuple[int, int]:
    if not 0.5 <= scale <= 3.0:
        raise ValueError("Image scale must be between 0.5 and 3")
    return round((9 * cols + 16) * scale), round((16 * rows + 16) * scale)


def render_terminal_image(cols: int, rows: int, rich_rows: list, cursor_x: int, cursor_y: int):
    """Draw the same VGA terminal for model observations and public replay cards."""
    from PIL import Image, ImageDraw

    cw, ch = 9, 16
    pad = 8
    img = Image.new("RGB", (cols * cw + pad * 2, rows * ch + pad * 2), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    # 1-bit bitmap rasterization keeps the 9x16 VGA glyphs razor-sharp with zero blur
    draw.fontmode = "1"
    font = _load_terminal_font(16)

    for y, spans in enumerate(rich_rows):
        x_col = 0
        py = pad + y * ch
        for sp in spans:
            txt = sp.get("t", "")
            if not txt:
                continue
            bold = bool(sp.get("b"))
            fg_raw = sp.get("fg")
            bg_raw = sp.get("bg")
            fg = _vga_rgb(fg_raw, is_bg=False, bold=bold) or ((255, 255, 255) if bold else (170, 170, 170))
            bg = _vga_rgb(bg_raw, is_bg=True, bold=False)
            if sp.get("r"):
                swapped_bg = _vga_rgb(fg_raw, is_bg=True) or (170, 170, 170)
                swapped_fg = (0, 0, 0) if bg_raw == "black" else (_vga_rgb(bg_raw, is_bg=False) or (0, 0, 0))
                fg, bg = swapped_fg, swapped_bg
            px = pad + x_col * cw
            if bg is not None and bg != (0, 0, 0):
                draw.rectangle([px, py, px + len(txt) * cw - 1, py + ch - 1], fill=bg)
            draw.text((px, py), txt, fill=fg, font=font)
            x_col += len(txt)

    # Draw a crisp 2px underline cursor at (cursor_x, cursor_y)
    if 0 <= cursor_x < cols and 0 <= cursor_y < rows:
        cx = pad + cursor_x * cw
        cy = pad + cursor_y * ch
        draw.rectangle([cx, cy + ch - 2, cx + cw - 1, cy + ch - 1], fill=(255, 255, 85))

    return img


def render_screen_png_b64(snap: ScreenSnapshot, scale: float = 1.0) -> str:
    """Render a crisp 9x16 IBM VGA terminal screenshot as a compact base64 PNG for vision mode."""
    from PIL import Image

    img = render_terminal_image(snap.cols, snap.rows, snap.rich_rows, snap.cursor_x, snap.cursor_y)
    # Resize the entire raster, preserving the grid, cursor and outermost cells.
    size = screen_pixels(snap.cols, snap.rows, scale)
    if size != img.size:
        method = Image.Resampling.NEAREST if float(scale).is_integer() else Image.Resampling.LANCZOS
        img = img.resize(size, method)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


@dataclass
class AgentDecision:
    keys: str
    thought: str
    notes: str | None
    scratchpad_patch: dict[str, str] | None
    wiki_ops: dict[str, Any] | None
    reasoning: str
    raw_content: str
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    tok_per_s: float


JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_scratchpad_patch(obj: dict) -> dict[str, str] | None:
    sp = obj.get("scratchpad")
    if not isinstance(sp, dict):
        return None
    patch: dict[str, str] = {}
    for k, v in sp.items():
        ks = str(k).strip().lower()
        if not ks or v is None:
            continue
        patch[ks] = str(v).strip()
    return patch or None


def _normalize_wiki_write_map(raw: Any) -> dict[str, str]:
    """Accept either {page_name: content} or accidental [{page, content}] / {page, content} shapes."""
    out: dict[str, str] = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                out.update(_normalize_wiki_write_map(item))
        return out
    if not isinstance(raw, dict):
        return out

    # Detect single-record shape like {"page": "index", "content": "..."} or {"title": "...", "body": "..."}
    lower_keys = {str(k).strip().lower(): k for k in raw.keys()}
    page_keys = ("page", "page_name", "name", "path", "title")
    body_keys = ("content", "body", "text", "markdown", "md")
    pk = next((lower_keys[k] for k in page_keys if k in lower_keys), None)
    bk = next((lower_keys[k] for k in body_keys if k in lower_keys), None)
    if pk is not None and bk is not None and set(lower_keys.keys()).issubset(set(page_keys) | set(body_keys)):
        pname = str(raw[pk] or "").strip()
        pbody = raw[bk]
        if pname and pbody is not None:
            out[pname] = str(pbody)
        return out

    for k, v in raw.items():
        if v is None:
            continue
        ks = str(k).strip()
        if not ks:
            continue
        # Remap accidental literal placeholder keys to "index"
        if ks.lower() in ("page_name", "optional_page"):
            ks = "index"
        out[ks] = str(v)
    return out


def _extract_wiki_ops(obj: dict) -> dict[str, Any] | None:
    w = obj.get("wiki")
    if not isinstance(w, dict):
        return None
    ops: dict[str, Any] = {}
    if w.get("write") is not None:
        wm = _normalize_wiki_write_map(w.get("write"))
        if wm:
            ops["write"] = wm
    if w.get("append") is not None:
        am = _normalize_wiki_write_map(w.get("append"))
        if am:
            ops["append"] = am
    if isinstance(w.get("read"), (list, str)):
        ops["read"] = [str(w["read"])] if isinstance(w["read"], str) else [str(x) for x in w["read"] if x]
    if isinstance(w.get("delete"), (list, str)):
        ops["delete"] = [str(w["delete"])] if isinstance(w["delete"], str) else [str(x) for x in w["delete"] if x]
    return ops or None


def parse_json_object(raw_text: str) -> dict | None:
    text = (raw_text or "").strip()
    candidates: list[str] = []
    m = JSON_BLOCK_RE.search(text)
    if m:
        candidates.append(m.group(1))
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return None


def parse_agent_decision_full(
    raw_text: str,
) -> tuple[str, str, str | None, dict[str, str] | None, dict[str, Any] | None]:
    """Robustly parse {"thought", "keys", "wiki", "notes", "scratchpad"} from model output."""
    text = (raw_text or "").strip()
    obj = parse_json_object(text)
    if obj is not None and ("keys" in obj or "wiki" in obj):
        keys = obj.get("keys") if isinstance(obj.get("keys"), str) else ""
        thought = str(obj.get("thought", "")).strip()
        notes_val = obj.get("notes")
        notes = str(notes_val).strip() if notes_val is not None and str(notes_val).strip() else None
        patch = _extract_scratchpad_patch(obj)
        wiki_ops = _extract_wiki_ops(obj)
        return keys, thought, notes, patch, wiki_ops

    # Regex fallback for slightly malformed JSON
    km = re.search(r'"keys"\s*:\s*"((?:\\.|[^"\\])*)"', text)
    tm = re.search(r'"thought"\s*:\s*"((?:\\.|[^"\\])*)"', text)
    nm = re.search(r'"notes"\s*:\s*"((?:\\.|[^"\\])*)"', text)
    if km:
        keys = bytes(km.group(1), "utf-8").decode("unicode_escape", errors="ignore")
        thought = bytes(tm.group(1), "utf-8").decode("unicode_escape", errors="ignore") if tm else text[:200]
        notes = bytes(nm.group(1), "utf-8").decode("unicode_escape", errors="ignore") if nm else None
        return keys, thought, notes, None, None

    lm = re.search(r"KEYS:\s*(.+)", text, re.IGNORECASE)
    if lm:
        return lm.group(1).strip().strip("`'\""), text[:240], None, None, None

    return "", f"[fallback parse] {text[:200]}", None, None, None


def parse_agent_decision(raw_text: str) -> tuple[str, str, str | None]:
    """Backwards-compatible 3-tuple wrapper."""
    keys, thought, notes, _, _ = parse_agent_decision_full(raw_text)
    return keys, thought, notes


def _extract_http_error(resp: httpx.Response) -> str:
    try:
        j = resp.json()
        if isinstance(j, dict):
            err = j.get("error")
            if isinstance(err, dict):
                return str(err.get("message") or err)
            if err:
                return str(err)
            if j.get("message"):
                return str(j["message"])
    except Exception:
        pass
    return (resp.text or resp.reason_phrase or "Request failed").strip()[:300]


log = logging.getLogger(__name__)

# Failures worth waiting out: the provider or a gateway in front of it is briefly down,
# overloaded or rate-limiting. Anything else (a bad key, no credit, a missing model)
# fails at once, since waiting won't fix it.
RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 529}
RETRY_BUDGET_S = 300.0
RETRY_MAX_DELAY_S = 30.0


CACHE_POINT = {"type": "ephemeral"}
# OpenAI's own mark, on gpt-5.6 and later (earlier models cache on their own and take no marks)
OPENAI_CACHE_MARK = ("prompt_cache_breakpoint", {"mode": "explicit"})


def _cache_history(
    messages: list[dict],
    mark: tuple[str, Any] = ("cache_control", CACHE_POINT),
    back: tuple[int, ...] = (2,),
) -> list[dict]:
    """Mark the end of the history (the message before the new one) as a cache point.

    Each step's prompt is the history plus a new message with the screen, and the history
    only grows between compactions. With a cache point at its end, the next step reads all
    of it from the cache and pays full price only for what is new. Claude finds the previous
    step's entry by itself; OpenAI only checks the points marked, so it also needs a mark
    where the last step's history ended, two messages earlier (back=(2, 4)). Works on both
    Anthropic content blocks and OpenAI-style content parts."""
    out = list(messages)
    for n in back:
        if len(out) < n:
            continue
        msg = out[-n]
        content = msg["content"]
        parts = [{"type": "text", "text": content}] if isinstance(content, str) else [dict(p) for p in content]
        if not parts or (parts[-1].get("type") == "text" and not parts[-1].get("text")):
            continue
        parts[-1][mark[0]] = mark[1]
        out[-n] = {**msg, "content": parts}
    return out


def _openai_takes_cache_marks(model: str) -> bool:
    m = re.match(r"gpt-(\d+)(?:\.(\d+))?", model)
    return bool(m) and (int(m.group(1)), int(m.group(2) or 0)) >= (5, 6)


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return min(60.0, max(1.0, float(resp.headers.get("retry-after", ""))))
    except ValueError:
        return None


class LLMClient:
    """Synchronous HTTP client for Flare / OpenAI-compat / Anthropic / Gemini."""

    def __init__(self, spec: ModelSpec, timeout: float = 90.0) -> None:
        self.spec = spec
        self.client = httpx.Client(timeout=timeout)
        self.retry_budget_s = RETRY_BUDGET_S
        self.retry_base_s = 2.0
        self._closed = threading.Event()
        # Prompt caching. cache_key keeps one run's requests on the same OpenAI cache; the
        # totals count every call this client makes, for the run's record and its cost.
        self.cache_key: str | None = None
        self.cache_read_tokens = 0
        self.cache_write_tokens = 0
        self.locked = False
        self.requests = 0
        self.recoveries = 0
        self.request_settings: list[dict] = []
        # The lowest reasoning_effort an OpenAI model turned out to accept, once one refuses ours
        self._effort_floor: str | None = None

    def close(self) -> None:
        # Stopping or suspending a run closes the client; that also ends any retry wait.
        self._closed.set()
        self.client.close()

    def _least_effort(self) -> str:
        """The lowest reasoning_effort this OpenAI model accepts: gpt-5 takes "minimal",
        gpt-5.1 to 5.x "none", gpt-6 and the o-series "low"."""
        if self._effort_floor:
            return self._effort_floor
        m = self.spec.model
        if re.match(r"gpt-5(-|$)", m):
            return "minimal"
        return "none" if m.startswith("gpt-5.") else "low"

    def _send(self, url: str, headers: dict, payload: dict) -> httpx.Response:
        """One POST that stopping the run can abandon at once.

        Closing the client doesn't interrupt a reply that is already arriving, and a thinking
        model can take 40 s to answer: longer than a redeploy waits for runs to save their game.
        So the request runs in its own thread, and a stop stops waiting for it."""
        box: dict[str, Any] = {}
        done = threading.Event()

        def go() -> None:
            try:
                box["resp"] = self.client.post(url, headers=headers, json=payload)
            except BaseException as exc:  # noqa: BLE001 - handed to the caller below
                box["exc"] = exc
            finally:
                done.set()

        threading.Thread(target=go, name="llm-request", daemon=True).start()
        while not done.wait(0.2):
            if self._closed.is_set():
                raise httpx.ReadError("the run was stopped; model call abandoned")
        if "exc" in box:
            raise box["exc"]
        return box["resp"]

    def _post(self, url: str, headers: dict, payload: dict) -> httpx.Response:
        """POST, waiting out temporary failures with backoff (2, 4, 8, 16, then 30 s) for up
        to retry_budget_s before giving up with the last error."""
        started = time.monotonic()
        attempt = 0
        while True:
            try:
                self.requests += 1
                settings = {key: payload[key] for key in (
                    "model", "temperature", "max_tokens", "max_completion_tokens", "reasoning_effort",
                    "thinking", "chat_template_kwargs", "output_config",
                ) if key in payload}
                if settings not in self.request_settings:
                    self.request_settings.append(settings)
                resp = self._send(url, headers, payload)
                if resp.status_code < 400:
                    return resp
                error = RuntimeError(f"HTTP {resp.status_code} ({self.spec.provider}): {_extract_http_error(resp)}")
                if resp.status_code not in RETRY_STATUSES:
                    raise error
                delay = _retry_after(resp)
            except httpx.TransportError as exc:  # timeouts, refused or dropped connections
                if self._closed.is_set():
                    raise
                error = RuntimeError(f"{type(exc).__name__} ({self.spec.provider}): {exc or 'no response'}")
                delay = None
            attempt += 1
            if delay is None:
                delay = min(RETRY_MAX_DELAY_S, self.retry_base_s * 2 ** (attempt - 1))
            elapsed = time.monotonic() - started
            if self._closed.is_set() or elapsed + delay > self.retry_budget_s:
                raise RuntimeError(f"{error} (gave up after {attempt} tries over {elapsed:.0f}s)") from error
            log.warning("%s; retry %d in %.0fs", error, attempt, delay)
            if self._closed.wait(delay):
                raise error

    def complete(
        self,
        system_prompt: str,
        messages: list[dict],
        enable_thinking: bool | None = None,
        max_tokens: int | None = None,
    ) -> AgentDecision:
        thinking = self.spec.default_thinking if enable_thinking is None else enable_thinking
        mtok = max_tokens or self.spec.max_tokens
        if thinking and mtok < 4096:
            mtok = 6144

        t0 = time.perf_counter()
        if self.spec.provider == "anthropic":
            raw_content, reasoning, p_tok, c_tok = self._call_anthropic(system_prompt, messages, thinking, mtok)
        else:
            raw_content, reasoning, p_tok, c_tok = self._call_openai_compat(system_prompt, messages, thinking, mtok)

        # If thinking mode exhausted max_tokens before emitting any JSON content, do one fast
        # non-thinking recovery call in exploratory play only.
        if not raw_content.strip() and thinking and not self.locked:
            self.recoveries += 1
            hint_tail = reasoning[-1200:].strip() if reasoning else ""
            recovery_note = (
                "Your previous response exhausted the thinking token budget before outputting JSON. "
                "Based on the screen above"
                + (f" and your notes:\n{hint_tail}\n" if hint_tail else ", ")
                + "output ONLY the single valid JSON action object right now."
            )
            rec_msgs = [*messages, {"role": "user", "content": recovery_note}]
            try:
                if self.spec.provider == "anthropic":
                    r_content, _, rp_tok, rc_tok = self._call_anthropic(system_prompt, rec_msgs, False, 768)
                else:
                    r_content, _, rp_tok, rc_tok = self._call_openai_compat(system_prompt, rec_msgs, False, 768)
                p_tok += rp_tok
                c_tok += rc_tok
                if r_content.strip():
                    raw_content = r_content
            except Exception:
                pass

        elapsed_s = max(0.001, time.perf_counter() - t0)
        latency_ms = int(elapsed_s * 1000)
        tok_per_s = round(c_tok / elapsed_s, 1) if c_tok > 0 else 0.0

        keys, thought, notes, scratchpad_patch, wiki_ops = parse_agent_decision_full(raw_content)
        # Reject a whole invalid action. Slicing a token can inject literal keystrokes.
        if self.locked:
            try:
                obj = json.loads(raw_content)
            except ValueError:
                obj = None
            if not isinstance(obj, dict) or not isinstance(obj.get("keys"), str):
                keys, wiki_ops, scratchpad_patch, notes = "", None, None, None
        limit = 3 if self.locked else 24
        if (len(keys) > limit * 12 or not keys.isprintable()
                or len(encode_keys(keys)) > limit
                or any(len(encode_keys(token.group())) != 1 for token in TOKEN_RE.finditer(keys))):
            keys, wiki_ops, scratchpad_patch, notes = "", None, None, None
            thought = "[invalid key sequence] " + thought

        return AgentDecision(
            keys=keys,
            thought=thought,
            notes=notes,
            scratchpad_patch=scratchpad_patch,
            wiki_ops=wiki_ops,
            reasoning=reasoning,
            raw_content=raw_content,
            latency_ms=latency_ms,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            tok_per_s=tok_per_s,
        )

    def complete_raw(
        self,
        system_prompt: str,
        messages: list[dict],
        enable_thinking: bool = False,
        max_tokens: int = 2048,
    ) -> tuple[str, int, int]:
        """Run a raw completion (used for auto-compaction & wiki consolidation)."""
        if self.spec.provider == "anthropic":
            raw_content, _, p_tok, c_tok = self._call_anthropic(system_prompt, messages, enable_thinking, max_tokens)
        else:
            raw_content, _, p_tok, c_tok = self._call_openai_compat(system_prompt, messages, enable_thinking, max_tokens)
        return raw_content, p_tok, c_tok

    def _call_openai_compat(
        self,
        system_prompt: str,
        messages: list[dict],
        thinking: bool,
        max_tokens: int,
    ) -> tuple[str, str, int, int]:
        url = self.spec.effective_base_url().rstrip("/") + "/chat/completions"
        api_key = self.spec.resolve_api_key()
        headers = {"Content-Type": "application/json"}
        if api_key and api_key != "not-needed":
            headers["Authorization"] = f"Bearer {api_key}"
        if "openrouter.ai" in self.spec.base_url:
            headers["HTTP-Referer"] = "https://github.com/roguebench"
            headers["X-Title"] = "RogueBench"

        full_messages = [{"role": "system", "content": system_prompt}, *messages]
        # Gemini, DeepSeek, Fireworks and OpenAI's models before gpt-5.6 cache a repeated prompt
        # start on their own. Claude through OpenRouter caches only where the request marks it,
        # as on Anthropic; gpt-5.6 and later get their own marks below.
        if "openrouter.ai" in self.spec.base_url and self.spec.model.startswith("anthropic/"):
            full_messages = [
                {"role": "system", "content": [{"type": "text", "text": system_prompt, "cache_control": CACHE_POINT}]},
                *_cache_history(messages),
            ]
        payload: dict = {
            "model": self.spec.model,
            "messages": full_messages,
            "temperature": self.spec.temperature,
            "max_tokens": max_tokens,
        }
        # OpenAI's own API wants max_completion_tokens, and its reasoning models (gpt-5 and later,
        # o-series) take only the default temperature. Their reasoning counts against the token
        # limit, so keep it to the least the model allows unless thinking is on.
        if "api.openai.com" in self.spec.base_url:
            payload["max_completion_tokens"] = payload.pop("max_tokens")
            if re.match(r"(gpt-[5-9]|o\d)", self.spec.model):
                payload.pop("temperature")
                payload["reasoning_effort"] = "medium" if thinking else self._least_effort()
            if self.cache_key:
                payload["prompt_cache_key"] = self.cache_key
            # gpt-5.6 and later put their automatic cache point at the end of the latest user
            # message: here the new screen, so it would never be read back. Mark the system
            # prompt and the end of the history instead, and switch the automatic one off.
            if _openai_takes_cache_marks(self.spec.model):
                payload["prompt_cache_options"] = {"mode": "explicit"}
                payload["messages"] = [
                    {"role": "system", "content": [{"type": "text", "text": system_prompt, OPENAI_CACHE_MARK[0]: OPENAI_CACHE_MARK[1]}]},
                    *_cache_history(messages, OPENAI_CACHE_MARK, back=(2, 4)),
                ]

        # NVIDIA Flare requires chat_template_kwargs.enable_thinking (and rejects `thinking`)
        if self.spec.provider == "flare":
            payload["chat_template_kwargs"] = {"enable_thinking": bool(thinking)}
        # Venice AI: disable default chat system prompt injection so strict JSON protocol holds
        elif self.spec.provider == "venice" or "venice.ai" in self.spec.base_url:
            payload["venice_parameters"] = {
                "include_venice_system_prompt": False,
                "strip_thinking_response": False,
            }
            if thinking:
                payload["reasoning_effort"] = "medium"

        try:
            resp = self._post(url, headers, payload)
        except RuntimeError as exc:
            # A model newer than _least_effort knows: retry once with the lowest setting it lists
            allowed = re.search(r"reasoning_effort.*Supported values are: (.*?)\.?$", str(exc))
            if not (allowed and "reasoning_effort" in payload and not thinking):
                raise
            self._effort_floor = re.findall(r"'([a-z]+)'", allowed.group(1))[0]
            payload["reasoning_effort"] = self._effort_floor
            resp = self._post(url, headers, payload)
        data = resp.json()

        choice = data["choices"][0]["message"]
        content = choice.get("content") or ""
        reasoning = choice.get("reasoning_content") or choice.get("reasoning") or ""

        # Some servers inline <think>...</think> into content
        if not reasoning and "<think>" in content and "</think>" in content:
            m = re.search(r"<think>(.*?)</think>(.*)", content, re.DOTALL)
            if m:
                reasoning = m.group(1).strip()
                content = m.group(2).strip()

        usage = data.get("usage") or {}
        p_tok = int(usage.get("prompt_tokens") or 0)  # includes cached tokens
        c_tok = int(usage.get("completion_tokens") or 0)
        details = usage.get("prompt_tokens_details") or {}
        self.cache_read_tokens += int(details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0)
        self.cache_write_tokens += int(details.get("cache_write_tokens") or 0)
        return content, reasoning, p_tok, c_tok

    def _call_anthropic(
        self,
        system_prompt: str,
        messages: list[dict],
        thinking: bool,
        max_tokens: int,
    ) -> tuple[str, str, int, int]:
        url = self.spec.effective_base_url().rstrip("/") + "/messages"
        api_key = self.spec.resolve_api_key()
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
        anth_msgs = []
        for msg in messages:
            content = msg["content"]
            if isinstance(content, list):
                blocks = []
                for part in content:
                    if part.get("type") == "text":
                        blocks.append({"type": "text", "text": part["text"]})
                    elif part.get("type") == "image_url":
                        b64 = part["image_url"]["url"].split(",", 1)[-1]
                        blocks.append(
                            {
                                "type": "image",
                                "source": {"type": "base64", "media_type": "image/png", "data": b64},
                            }
                        )
                anth_msgs.append({"role": msg["role"], "content": blocks})
            else:
                anth_msgs.append({"role": msg["role"], "content": content})

        payload: dict = {
            "model": self.spec.model,
            "system": [{"type": "text", "text": system_prompt, "cache_control": CACHE_POINT}],
            "messages": _cache_history(anth_msgs),
            "max_tokens": max_tokens,
        }
        # Current Claude models reject `temperature` and fixed thinking budgets, and think
        # adaptively by default. Effort sets how much: low keeps a game step quick and its
        # thinking well inside max_tokens; medium gives the thinking presets more room.
        if thinking:
            payload["thinking"] = {"type": "adaptive"}
            payload["output_config"] = {"effort": "medium"}
        else:
            payload["output_config"] = {"effort": "low"}
            # Sonnet 5.5 turns thinking off only with `between_tools` (it rejects "disabled").
            # Left thinking, it declines the protocol's "thought" field as reasoning extraction.
            if self.spec.model.startswith("claude-sonnet-5-5"):
                payload["thinking"] = {"type": "between_tools"}

        resp = self._post(url, headers, payload)
        data = resp.json()

        texts, thinkings = [], []
        for blk in data.get("content", []):
            if blk.get("type") == "text":
                texts.append(blk.get("text", ""))
            elif blk.get("type") == "thinking":
                thinkings.append(blk.get("thinking", ""))
        usage = data.get("usage") or {}
        # input_tokens leaves out what was read from or written to the cache. Count all of it,
        # as the other providers do, so compaction still triggers on the real prompt size.
        read = int(usage.get("cache_read_input_tokens") or 0)
        write = int(usage.get("cache_creation_input_tokens") or 0)
        self.cache_read_tokens += read
        self.cache_write_tokens += write
        p_tok = int(usage.get("input_tokens") or 0) + read + write
        c_tok = int(usage.get("output_tokens") or 0)
        if data.get("stop_reason") == "refusal" and not any(t.strip() for t in texts):
            # A decline is a 200 with no text. Say so in the trace instead of a silent <SPACE>.
            category = (data.get("stop_details") or {}).get("category") or "unspecified"
            thinkings.append(f"(Claude declined this step: {category})")
        return "\n".join(texts), "\n".join(thinkings), p_tok, c_tok
