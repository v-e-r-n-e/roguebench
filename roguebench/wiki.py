"""Unbounded, agent-owned Markdown wiki stored per run under run_dir/wiki/."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9._\- ]+")
MAX_PINNED_INDEX_CHARS = 4096


def clean_markdown_content(text: str) -> str:
    """Unescape double-escaped JSON newlines (literal '\\n') outside backtick code spans."""
    s = str(text)
    if "\\n" not in s:
        return s
    parts = s.split("`")
    for i in range(0, len(parts), 2):
        parts[i] = parts[i].replace("\\r\\n", "\n").replace("\\n", "\n")
    return "`".join(parts)


def normalize_page_name(name: str) -> str | None:
    """Normalize an agent-supplied page name/path to a safe relative .md path.

    Supports flat names ('index', 'controls', 'Terinyo Village') or nested paths
    ('places/terinyo', 'monsters/goblins'). Rejects traversal outside wiki/.
    """
    raw = str(name or "").strip().replace("\\", "/").strip("/")
    if not raw:
        return None
    if raw.lower().endswith(".md"):
        raw = raw[:-3]
    parts: list[str] = []
    for seg in raw.split("/"):
        seg = seg.strip()
        if not seg or seg in (".", ".."):
            continue
        cleaned = SAFE_SEGMENT_RE.sub("-", seg).strip(" .-")
        if cleaned:
            parts.append(cleaned)
    if not parts:
        return None
    return "/".join(parts) + ".md"


class AgentWiki:
    """Unbounded persistent Markdown wiki whose structure is chosen entirely by the agent."""

    def __init__(self, run_dir: Path) -> None:
        self.root = run_dir / "wiki"
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, name: str) -> tuple[str, Path] | None:
        rel = normalize_page_name(name)
        if not rel:
            return None
        target = (self.root / rel).resolve()
        try:
            target.relative_to(self.root.resolve())
        except ValueError:
            return None
        return rel, target

    def list_pages(self) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        pages: list[dict[str, Any]] = []
        for p in sorted(self.root.rglob("*.md")):
            if not p.is_file() or p.is_symlink():
                continue
            rel = p.relative_to(self.root).as_posix()
            try:
                text = clean_markdown_content(p.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                continue
            first_line = ""
            for ln in text.splitlines():
                s = ln.strip().lstrip("#").strip()
                if s:
                    first_line = s[:120]
                    break
            pages.append(
                {
                    "page": rel[:-3] if rel.endswith(".md") else rel,
                    "path": rel,
                    "bytes": len(text.encode("utf-8")),
                    "lines": len(text.splitlines()),
                    "preview": first_line,
                }
            )
        return pages

    def read_page(self, name: str) -> tuple[str, str] | None:
        resolved = self._resolve(name)
        if not resolved:
            return None
        rel, path = resolved
        if not path.is_file():
            return None
        try:
            return rel[:-3], clean_markdown_content(path.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            return None

    def write_page(self, name: str, content: str) -> str | None:
        resolved = self._resolve(name)
        if not resolved:
            return None
        rel, path = resolved
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(clean_markdown_content(content), encoding="utf-8")
        return rel[:-3]

    def append_page(self, name: str, content: str) -> str | None:
        resolved = self._resolve(name)
        if not resolved:
            return None
        rel, path = resolved
        path.parent.mkdir(parents=True, exist_ok=True)
        addition = clean_markdown_content(content)
        if path.exists():
            existing = clean_markdown_content(path.read_text(encoding="utf-8", errors="ignore"))
            sep = "" if (not existing or existing.endswith("\n")) else "\n"
            path.write_text(existing + sep + addition, encoding="utf-8")
        else:
            path.write_text(addition, encoding="utf-8")
        return rel[:-3]

    def delete_page(self, name: str) -> str | None:
        resolved = self._resolve(name)
        if not resolved:
            return None
        rel, path = resolved
        if path.is_file():
            try:
                path.unlink()
                return rel[:-3]
            except OSError:
                return None
        return None

    def apply_ops(self, ops: dict[str, Any] | None) -> dict[str, Any]:
        """Apply agent wiki operations: write, append, delete, read.

        Returns summary of mutated pages and requested page contents.
        """
        written: list[str] = []
        appended: list[str] = []
        deleted: list[str] = []
        opened: dict[str, str] = {}
        missing: list[str] = []

        if not isinstance(ops, dict):
            return {"written": written, "appended": appended, "deleted": deleted, "opened": opened, "missing": missing}

        w_map = ops.get("write")
        if isinstance(w_map, dict):
            for page, body in w_map.items():
                if body is None:
                    continue
                saved = self.write_page(str(page), str(body))
                if saved:
                    written.append(saved)

        a_map = ops.get("append")
        if isinstance(a_map, dict):
            for page, body in a_map.items():
                if body is None:
                    continue
                saved = self.append_page(str(page), str(body))
                if saved:
                    appended.append(saved)

        d_list = ops.get("delete")
        if isinstance(d_list, list):
            for page in d_list:
                rem = self.delete_page(str(page))
                if rem:
                    deleted.append(rem)

        r_list = ops.get("read")
        if isinstance(r_list, str):
            r_list = [r_list]
        if isinstance(r_list, list):
            for page in r_list:
                res = self.read_page(str(page))
                if res:
                    opened[res[0]] = res[1]
                else:
                    missing.append(str(page))

        return {
            "written": written,
            "appended": appended,
            "deleted": deleted,
            "opened": opened,
            "missing": missing,
        }

    def build_prompt_context(self, opened_pages: dict[str, str] | None = None, missing_pages: list[str] | None = None) -> str:
        """Render compact wiki catalog + index.md (if present) + any pages the agent asked to read."""
        pages = self.list_pages()
        if not pages and not missing_pages:
            return (
                "YOUR WIKI (empty — unbounded Markdown pages; create any structure you like, "
                "e.g. an 'index' page linking to pages for controls, places, items, quests, dangers)."
            )

        parts: list[str] = []
        catalog_lines = []
        for p in pages:
            desc = f" — {p['preview']}" if p["preview"] else ""
            catalog_lines.append(f"- [[{p['page']}]] ({p['lines']} lines, {p['bytes']} B){desc}")
        parts.append("YOUR WIKI CATALOG:\n" + "\n".join(catalog_lines))

        # Auto-pin index.md (if agent created one), soft-capped so a huge index never bloats every turn;
        # the page itself stays unbounded on disk and is shown in full if explicitly opened via wiki.read("index").
        idx = self.read_page("index")
        opened_index = bool(opened_pages and "index" in opened_pages)
        if idx and not opened_index:
            body = idx[1]
            if len(body) > MAX_PINNED_INDEX_CHARS:
                body = (
                    body[:MAX_PINNED_INDEX_CHARS].rstrip()
                    + f"\n\n[... truncated in auto-pin ({len(idx[1])} chars total) — split details into subpages or use wiki.read(\"index\") for full page]"
                )
            parts.append(f"WIKI PAGE [[index]]:\n{body}")

        # Include any pages explicitly requested via wiki.read (full content, unbounded)
        if opened_pages:
            for pname, body in opened_pages.items():
                parts.append(f"WIKI PAGE [[{pname}]]:\n{body}")

        if missing_pages:
            parts.append("WIKI READ NOT FOUND: " + ", ".join(missing_pages))

        return "\n\n".join(parts)

    def render_ui_snapshot(self) -> str:
        """Compact human-readable view for the live Agent notes panel."""
        pages = self.list_pages()
        if not pages:
            return ""
        idx = self.read_page("index")
        lines = [f"Wiki ({len(pages)} pages): " + ", ".join(p["page"] for p in pages)]
        if idx:
            lines.append("")
            lines.append(idx[1].strip())
        elif len(pages) == 1:
            only = self.read_page(pages[0]["page"])
            if only:
                lines.append("")
                lines.append(only[1].strip())
        return "\n".join(lines)

    def export_all(self) -> list[dict[str, Any]]:
        out = []
        for meta in self.list_pages():
            res = self.read_page(meta["page"])
            out.append({**meta, "content": res[1] if res else ""})
        return out
