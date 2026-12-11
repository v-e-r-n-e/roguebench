"""PTY subprocess + pyte virtual terminal engine for terminal roguelikes."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import os
import pty
import re
import select
import signal
import struct
import subprocess
import termios
import time
from dataclasses import dataclass, field
from pathlib import Path

import pyte


SPECIAL_KEY_MAP: dict[str, bytes] = {
    "ENTER": b"\r",
    "RETURN": b"\r",
    "RET": b"\r",
    "CR": b"\r",
    "LF": b"\n",
    "ESC": b"\x1b",
    "ESCAPE": b"\x1b",
    "SPACE": b" ",
    "SPC": b" ",
    "TAB": b"\t",
    "BS": b"\x7f",
    "BACKSPACE": b"\x7f",
    "DEL": b"\x1b[3~",
    "UP": b"\x1b[A",
    "DOWN": b"\x1b[B",
    "RIGHT": b"\x1b[C",
    "LEFT": b"\x1b[D",
    "HOME": b"\x1b[H",
    "END": b"\x1b[F",
    "PGUP": b"\x1b[5~",
    "PGDN": b"\x1b[6~",
}

# xterm DECCKM / smkx (\x1b[?1h) application cursor key sequences expected by ncurses keypad()
APP_CURSOR_KEY_MAP: dict[str, bytes] = {
    "UP": b"\x1bOA",
    "DOWN": b"\x1bOB",
    "RIGHT": b"\x1bOC",
    "LEFT": b"\x1bOD",
    "HOME": b"\x1bOH",
    "END": b"\x1bOF",
}

TOKEN_RE = re.compile(r"<([A-Za-z0-9_\-\+]+)>")


def encode_keys(key_str: str, app_cursor_keys: bool = False) -> list[bytes]:
    """Parse an agent key string into a sequence of raw byte chunks.

    Supports symbolic tokens like <ENTER>, <ESC>, <SPACE>, <UP>, <CTRL-X>, <C-P>
    mixed with literal characters (e.g. 'hhj' or 'e<ENTER>').
    When app_cursor_keys is True (DECCKM / smkx active), arrow/home/end keys emit
    SS3 sequences (\\x1bOA..\\x1bOD) as required by xterm-256color terminfo.
    """
    if not key_str:
        return []
    out: list[bytes] = []
    pos = 0
    for m in TOKEN_RE.finditer(key_str):
        if m.start() > pos:
            literal = key_str[pos : m.start()]
            for ch in literal:
                if ch == "\n":
                    out.append(b"\r")
                else:
                    out.append(ch.encode("utf-8", errors="ignore"))
        tok = m.group(1).upper()
        if app_cursor_keys and tok in APP_CURSOR_KEY_MAP:
            out.append(APP_CURSOR_KEY_MAP[tok])
        elif tok in SPECIAL_KEY_MAP:
            out.append(SPECIAL_KEY_MAP[tok])
        elif tok.startswith("CTRL-") or tok.startswith("C-"):
            letter = tok.split("-", 1)[1]
            if len(letter) == 1 and "A" <= letter <= "Z":
                out.append(bytes([ord(letter) - ord("A") + 1]))
            elif letter == "[":
                out.append(b"\x1b")
        elif tok.startswith("F") and tok[1:].isdigit():
            fnum = int(tok[1:])
            fmap = {
                1: b"\x1bOP", 2: b"\x1bOQ", 3: b"\x1bOR", 4: b"\x1bOS",
                5: b"\x1b[15~", 6: b"\x1b[17~", 7: b"\x1b[18~", 8: b"\x1b[19~",
            }
            if fnum in fmap:
                out.append(fmap[fnum])
        else:
            # Unknown angle-bracket token: treat literally
            for ch in m.group(0):
                out.append(ch.encode("utf-8", errors="ignore"))
        pos = m.end()
    if pos < len(key_str):
        for ch in key_str[pos:]:
            if ch == "\n":
                out.append(b"\r")
            else:
                out.append(ch.encode("utf-8", errors="ignore"))
    return out


@dataclass
class ScreenSnapshot:
    cols: int
    rows: int
    cursor_x: int
    cursor_y: int
    lines: list[str]
    rich_rows: list[list[dict]]  # Compact styled spans for web UI
    screen_hash: str
    color_hints: list[str] = field(default_factory=list)
    highlighted_lines: list[str] = field(default_factory=list)
    hotkeys: list[str] = field(default_factory=list)  # e.g. "P = Play the Game"

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def _local_cursor_grid(self, rx: int = 5, ry: int = 3) -> str:
        """Render a compact, column-aligned coordinate window around the terminal cursor.

        Purely terminal-level geometry (identical for every game): prevents BPE tokenizers
        from miscounting runs of leading spaces on wide ASCII maps.
        """
        if not self.lines or self.cols <= 0 or self.rows <= 0:
            return ""
        cx = min(max(0, self.cursor_x), self.cols - 1)
        cy = min(max(0, self.cursor_y), self.rows - 1)
        x0 = max(0, cx - rx)
        x1 = min(self.cols - 1, cx + rx)
        y0 = max(0, cy - ry)
        y1 = min(self.rows - 1, cy + ry)

        non_space = 0
        grid_rows: list[str] = []
        for y in range(y0, y1 + 1):
            line = self.lines[y] if y < len(self.lines) else ""
            cells: list[str] = []
            for x in range(x0, x1 + 1):
                ch = line[x] if x < len(line) else " "
                if ch != " ":
                    non_space += 1
                cells.append(f" {ch}" if ch != " " else "  ")
            grid_rows.append(f"r{y:02d}|" + " ".join(cells).rstrip())
        if non_space < 3:
            return ""
        header = "    " + " ".join(f"{x:2d}" for x in range(x0, x1 + 1))
        return "\n".join([f"LOCAL VIEW AROUND CURSOR ({cx},{cy}):", header, *grid_rows])

    def to_llm_observation(self, include_row_numbers: bool = False) -> str:
        parts = [f"TERMINAL ({self.cols}x{self.rows}, cursor=({self.cursor_x},{self.cursor_y})):"]
        parts.append("```")
        if include_row_numbers:
            for idx, line in enumerate(self.lines):
                parts.append(f"{idx:02d}|{line}")
        else:
            parts.extend(self.lines)
        parts.append("```")
        local_grid = self._local_cursor_grid()
        if local_grid:
            parts.append(local_grid)
        if self.hotkeys:
            # Plain text drops the bright/coloured letter that marks a menu option's key.
            parts.append(
                "MENU HOTKEYS (letters highlighted on screen; press the letter to choose): "
                + ", ".join(self.hotkeys)
            )
        if self.highlighted_lines:
            parts.append("HIGHLIGHTED/SELECTED: " + " | ".join(self.highlighted_lines[:6]))
        if self.color_hints:
            parts.append("COLORED CELLS: " + ", ".join(self.color_hints[:40]))
        return "\n".join(parts)

    def to_wire_dict(self) -> dict:
        return {
            "cols": self.cols,
            "rows": self.rows,
            "cx": self.cursor_x,
            "cy": self.cursor_y,
            "rows_rich": self.rich_rows,
            "hash": self.screen_hash,
        }


_LABEL_END_RE = re.compile(r"\s{2,}|\s*-{2,}|\s*[|\])]")
_PLAIN_FG = ("", "default", "white")


def _stands_out(sp: dict, neighbour: dict) -> bool:
    """True when `sp` is the emphasised side of a style change: bold, inverse or coloured
    where the neighbouring text is plain."""
    if sp.get("b") and not neighbour.get("b"):
        return True
    if sp.get("r") and not neighbour.get("r"):
        return True
    fg = sp.get("fg") or ""
    return fg not in _PLAIN_FG and (neighbour.get("fg") or "") in _PLAIN_FG


def find_hotkeys(spans: list[dict]) -> list[tuple[str, str]]:
    """Find menu hotkeys drawn as a highlighted letter inside a word.

    ADOM's title shows '--- Play the Game ---' with a bright 'P'; in plain text that
    cue disappears. A styled span counts as a hotkey when it holds one or two letters
    or digits that touch a letter in the neighbouring span with no space between, so
    map glyphs (surrounded by floor/walls) and coloured numbers are ignored.
    Returns (key, label) pairs, e.g. ('P', 'Play the Game').
    """
    texts = [sp.get("t", "") for sp in spans]
    line = "".join(texts)
    found: list[tuple[str, str]] = []
    pos = 0
    for i, t in enumerate(texts):
        start = pos
        pos += len(t)
        core = t.strip()
        if not (1 <= len(core) <= 2 and core.isalnum()):
            continue
        nxt = texts[i + 1] if i + 1 < len(texts) else ""
        prv = texts[i - 1] if i > 0 else ""
        touches_right = t[-1:].isalnum() and nxt[:1].isalpha() and _stands_out(spans[i], spans[i + 1])
        touches_left = t[:1].isalnum() and prv[-1:].isalpha() and _stands_out(spans[i], spans[i - 1])
        if not (touches_right or touches_left):
            continue
        word_start = start + (len(t) - len(t.lstrip()))
        while word_start > 0 and line[word_start - 1].isalpha():
            word_start -= 1
        label = _LABEL_END_RE.split(line[word_start:], maxsplit=1)[0].strip()[:32]
        found.append((core, label))
    return found


def _norm_color(c: str | None) -> str:
    if not c or c == "default":
        return ""
    return str(c)


class _RepScreen(pyte.Screen):
    """pyte.Screen with ECMA-48 REP (CSI Ps b — repeat preceding character) support.

    ncurses on Linux (xterm-256color terminfo) emits `rep=%p1%c\\E[%p2%{1}%-%db`
    extensively for repeated walls, floor dots, spaces, and box borders. Stock
    pyte 0.8.2 ignores CSI `b`, which collapses horizontal runs and misaligns UI boxes.
    """

    def __init__(self, columns: int, lines: int) -> None:
        super().__init__(columns, lines)
        self._last_char: str = " "

    def draw(self, data: str) -> None:
        if data:
            self._last_char = data[-1]
        super().draw(data)

    def repeat_last_char(self, count: int = 1) -> None:
        n = max(1, count or 1)
        super().draw(self._last_char * n)


class _RepByteStream(pyte.ByteStream):
    csi = dict(pyte.Stream.csi, b="repeat_last_char")


class PtyTerminal:
    """Manages a single terminal roguelike process inside a sized PTY with pyte emulation."""

    def __init__(
        self,
        cmd: list[str],
        cols: int = 80,
        rows: int = 25,
        cwd: Path | str | None = None,
        env: dict[str, str] | None = None,
        cast_path: Path | None = None,
        append_cast: bool = False,
    ) -> None:
        self.cmd = cmd
        self.cols = cols
        self.rows = rows
        self.cwd = str(cwd) if cwd else None
        self.env = env
        self.cast_path = cast_path
        self.append_cast = append_cast
        self._cast_time_offset = 0.0

        self.master_fd: int | None = None
        self.proc: subprocess.Popen | None = None
        self.screen = _RepScreen(cols, rows)
        self.stream = _RepByteStream(self.screen)
        self._start_ts = time.time()
        self._cast_fp = None
        self._raw_tail = bytearray()
        self.keys_sent = 0
        self.app_cursor_keys = False
        self._mode_scan_tail = b""

    def start(self) -> None:
        master_fd, slave_fd = pty.openpty()
        # Set exact window size on both master and slave BEFORE launching the game
        winsize = struct.pack("HHHH", self.rows, self.cols, 0, 0)
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, winsize)

        # Configure non-blocking reads on master
        flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
        fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

        full_env = os.environ.copy()
        full_env["TERM"] = "xterm-256color"
        full_env["LINES"] = str(self.rows)
        full_env["COLUMNS"] = str(self.cols)
        full_env["LANG"] = "C.UTF-8"
        full_env["LC_ALL"] = "C.UTF-8"
        if self.env:
            full_env.update(self.env)

        def _preexec() -> None:
            os.setsid()
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)

        self.proc = subprocess.Popen(
            self.cmd,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=self.cwd,
            env=full_env,
            preexec_fn=_preexec,
            close_fds=True,
        )
        os.close(slave_fd)
        self.master_fd = master_fd
        self._start_ts = time.time()

        if self.cast_path:
            import json
            self.cast_path.parent.mkdir(parents=True, exist_ok=True)
            if self.append_cast and self.cast_path.exists() and self.cast_path.stat().st_size > 0:
                # Find last recorded timestamp so appended frames stay monotonic
                try:
                    last_line = ""
                    with self.cast_path.open("r", encoding="utf-8") as rf:
                        for ln in rf:
                            if ln.strip():
                                last_line = ln.strip()
                    if last_line.startswith("["):
                        self._cast_time_offset = float(json.loads(last_line)[0]) + 0.25
                except Exception:
                    self._cast_time_offset = 0.0
                self._cast_fp = self.cast_path.open("a", encoding="utf-8")
            else:
                self._cast_fp = self.cast_path.open("w", encoding="utf-8")
                header = {
                    "version": 2,
                    "width": self.cols,
                    "height": self.rows,
                    "timestamp": int(self._start_ts),
                    "env": {"TERM": "xterm-256color"},
                }
                self._cast_fp.write(json.dumps(header) + "\n")
                self._cast_fp.flush()

    def is_alive(self) -> bool:
        if self.proc is None:
            return False
        return self.proc.poll() is None

    def returncode(self) -> int | None:
        return None if self.proc is None else self.proc.poll()

    def drain(self, idle_timeout: float = 0.14, max_wait: float = 0.75) -> bytes:
        """Read PTY output until output settles for idle_timeout or max_wait elapses."""
        if self.master_fd is None:
            return b""
        deadline = time.monotonic() + max_wait
        last_rx = time.monotonic()
        received = bytearray()

        while True:
            now = time.monotonic()
            if now >= deadline:
                break
            wait = min(idle_timeout, deadline - now)
            if received and (now - last_rx) >= idle_timeout:
                break
            try:
                rlist, _, _ = select.select([self.master_fd], [], [], max(0.01, wait))
            except (ValueError, OSError):
                break
            if not rlist:
                if received:
                    break
                if not self.is_alive():
                    break
                continue
            try:
                chunk = os.read(self.master_fd, 65536)
            except OSError as exc:
                if exc.errno in (errno.EIO, errno.EBADF):
                    break
                if exc.errno == errno.EAGAIN:
                    continue
                break
            if not chunk:
                break
            received.extend(chunk)
            last_rx = time.monotonic()
            self._feed(chunk)

        return bytes(received)

    def _feed(self, data: bytes) -> None:
        self.stream.feed(data)
        # Track xterm DECCKM (smkx \x1b[?1h / rmkx \x1b[?1l) for application cursor keys
        scan = self._mode_scan_tail + data
        last_on = scan.rfind(b"\x1b[?1h")
        last_off = scan.rfind(b"\x1b[?1l")
        if last_on != -1 or last_off != -1:
            self.app_cursor_keys = last_on > last_off
        self._mode_scan_tail = scan[-8:]

        self._raw_tail.extend(data)
        if len(self._raw_tail) > 32768:
            del self._raw_tail[:-16384]
        if self._cast_fp:
            import json
            rel = round(self._cast_time_offset + (time.time() - self._start_ts), 4)
            text = data.decode("utf-8", errors="replace")
            self._cast_fp.write(json.dumps([rel, "o", text]) + "\n")
            self._cast_fp.flush()

    def send_raw(self, data: bytes) -> None:
        if self.master_fd is None or not self.is_alive():
            return
        try:
            if os.write(self.master_fd, data) == len(data):
                self.keys_sent += 1
        except OSError:
            pass

    def send_keys(self, key_str: str, inter_key_delay: float = 0.035, settle: float = 0.14) -> bytes:
        chunks = encode_keys(key_str, app_cursor_keys=self.app_cursor_keys)
        collected = bytearray()
        for idx, chunk in enumerate(chunks):
            if not self.is_alive():
                break
            self.send_raw(chunk)
            if idx < len(chunks) - 1:
                time.sleep(inter_key_delay)
                collected.extend(self.drain(idle_timeout=0.03, max_wait=0.08))
            else:
                collected.extend(self.drain(idle_timeout=settle, max_wait=0.75))
        if not chunks:
            collected.extend(self.drain(idle_timeout=settle, max_wait=0.4))
        return bytes(collected)

    def snapshot(self) -> ScreenSnapshot:
        buf = self.screen.buffer
        lines: list[str] = []
        rich_rows: list[list[dict]] = []
        color_hints: list[str] = []
        highlighted_lines: list[str] = []
        hotkeys: list[str] = []

        # Track interesting colored glyphs (skip plain walls/spaces/text rows)
        seen_colored: dict[tuple[str, str], list[tuple[int, int]]] = {}

        for y in range(self.rows):
            row = buf[y]
            chars: list[str] = []
            spans: list[dict] = []
            rev_chars: list[str] = []

            cur_style: tuple[str, str, bool, bool] | None = None
            cur_text: list[str] = []

            for x in range(self.cols):
                cell = row[x]
                ch = cell.data if cell.data else " "
                if len(ch) > 1:
                    ch = ch[0]
                chars.append(ch)
                fg = _norm_color(cell.fg)
                bg = _norm_color(cell.bg)
                bold = bool(cell.bold)
                rev = bool(cell.reverse)
                style = (fg, bg, bold, rev)

                if rev and ch != " ":
                    rev_chars.append(ch)

                # Collect notable colored symbols on the map area (avoid plain white/default text)
                if (
                    ch not in (" ", ".", "#", "-", "|", "+", ":")
                    and fg
                    and fg not in ("white", "default", "black")
                    and 1 <= y <= self.rows - 3
                ):
                    key = (("bright " if bold and not fg.startswith("bright") else "") + fg, ch)
                    coords = seen_colored.setdefault(key, [])
                    if len(coords) < 4:
                        coords.append((x, y))

                if style == cur_style:
                    cur_text.append(ch)
                else:
                    if cur_style is not None:
                        span: dict = {"t": "".join(cur_text)}
                        if cur_style[0]:
                            span["fg"] = cur_style[0]
                        if cur_style[1]:
                            span["bg"] = cur_style[1]
                        if cur_style[2]:
                            span["b"] = 1
                        if cur_style[3]:
                            span["r"] = 1
                        spans.append(span)
                    cur_style = style
                    cur_text = [ch]

            if cur_style is not None:
                span = {"t": "".join(cur_text)}
                if cur_style[0]:
                    span["fg"] = cur_style[0]
                if cur_style[1]:
                    span["bg"] = cur_style[1]
                if cur_style[2]:
                    span["b"] = 1
                if cur_style[3]:
                    span["r"] = 1
                spans.append(span)

            line_str = "".join(chars).rstrip()
            lines.append(line_str)
            rich_rows.append(spans)
            for key, label in find_hotkeys(spans):
                entry = f"{key} = {label}" if label and label != key else key
                if entry not in hotkeys and len(hotkeys) < 16:
                    hotkeys.append(entry)
            if rev_chars:
                hl = "".join(rev_chars).strip()
                if hl and len(hl) >= 2:
                    highlighted_lines.append(f"row {y}: {hl}")

        # Build concise color hints: prioritize single-letter symbols (monsters/items/player)
        for (color, ch), coords in seen_colored.items():
            # Skip likely prose words (many adjacent identical-colored letters on the same row)
            if len(coords) == 4 and len({y for _, y in coords}) == 1 and (coords[-1][0] - coords[0][0] <= 5):
                continue
            coord_str = "/".join(f"({x},{y})" for x, y in coords[:3])
            color_hints.append(f"{color} '{ch}' at {coord_str}")

        digest = hashlib.sha1(
            repr((rich_rows, self.screen.cursor.x, self.screen.cursor.y, self.app_cursor_keys)).encode("utf-8")
        ).hexdigest()[:12]

        return ScreenSnapshot(
            cols=self.cols,
            rows=self.rows,
            cursor_x=self.screen.cursor.x,
            cursor_y=self.screen.cursor.y,
            lines=lines,
            rich_rows=rich_rows,
            screen_hash=digest,
            color_hints=color_hints,
            highlighted_lines=highlighted_lines,
            hotkeys=hotkeys,
        )

    def close(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
            except OSError:
                try:
                    self.proc.terminate()
                except OSError:
                    pass
            try:
                self.proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                except OSError:
                    try:
                        self.proc.kill()
                    except OSError:
                        pass
        if self.master_fd is not None:
            try:
                os.close(self.master_fd)
            except OSError:
                pass
            self.master_fd = None
        if self._cast_fp is not None:
            try:
                self._cast_fp.close()
            except OSError:
                pass
            self._cast_fp = None
