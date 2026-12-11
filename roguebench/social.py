"""Public link previews for the spectator arena. No model calls or agent notes."""
from __future__ import annotations

import io
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageFont

from roguebench.games import ADAPTERS
from roguebench.llm import VGA_FONT_PATH, render_terminal_image

SITE = "https://roguebench.sh"
STATUS = {
    "starting": "Starting", "running": "Live", "paused": "Paused", "suspended": "Suspended",
    "dead": "Died", "won": "Won", "left": "Left game", "completed": "Completed",
    "stopped": "Stopped", "error": "Error",
}
DEFAULT_META = {
    "title": "RogueBench — Classic Roguelike Benchmark",
    "description": "Language models play the real terminal releases of ADOM, NetHack, Crawl, Brogue and Angband. Watch them live.",
    "url": SITE + "/",
    "image": SITE + "/social-card.png",
    "alt": "RogueBench, a model playing NetHack in a DOS-style terminal.",
}


def labels(run: dict) -> tuple[str, str, str, list[tuple[str, str]]]:
    model = " ".join(run["model_name"].split())
    if model == "openai-gpt-63-astra":
        model = "GPT-6.3 Astra"
    game = ADAPTERS[run["game"]].name if run["game"] in ADAPTERS else run["game"]
    status = STATUS.get(run["status"], run["status"])
    stats = [("Step", f'{run["steps"]}/{run["max_steps"]}')]
    if run.get("hp") is not None:
        hp = str(run["hp"])
        if run.get("max_hp"):
            hp += f'/{run["max_hp"]}'
        stats.append(("HP", hp))
    if run.get("xp_level") and run.get("hp") is not None:
        stats.append(("Level", str(run["xp_level"])))
    elif run.get("max_depth"):
        stats.append(("Best depth", str(run["max_depth"])))
    return model, game, status, stats


def metadata(run: dict) -> dict[str, str]:
    model, game, status, stats = labels(run)
    path = SITE + "/run/" + quote(run["id"], safe="")
    version = f'?v={run["steps"]}-{run["status"]}'
    title = f"{model} plays {game} — RogueBench"
    summary = " · ".join([status, *(f"{k} {v}" for k, v in stats)])
    return {
        "title": title, "description": summary,
        "url": path + version, "image": path + "/card.png" + version,
        "alt": f"{title}. {summary}.",
    }


def _viewport(screen: dict) -> Image.Image:
    """Zoom into the actual map around @, or fit a menu/other screen in full."""
    rows = screen["rows_rich"]
    cx, cy = screen["cx"], screen["cy"]
    img = render_terminal_image(screen["cols"], screen["rows"], rows, cx, cy)
    positions = [(x, y) for y, row in enumerate(rows)
                 for x, char in enumerate("".join(sp["t"] for sp in row)) if char == "@"]
    if (cx, cy) in positions or len(positions) == 1:
        x, y = (cx, cy) if (cx, cy) in positions else positions[0]
        left = 8 + 9 * (x - 21)
        top = 8 + 16 * (y - 3)
        img = img.crop((left, top, left + 42 * 9, top + 7 * 16))
        return img.resize((1134, 336), Image.Resampling.NEAREST)
    img.thumbnail((1134, 336), Image.Resampling.LANCZOS)
    return img


def render_card(run: dict, screen: dict | None) -> bytes:
    model, game, status, stats = labels(run)
    ink, white, muted, cyan, yellow = "#101c31", "#ffffff", "#abbaca", "#55ffff", "#ffff55"
    card = Image.new("RGB", (1200, 630), "black")
    draw = ImageDraw.Draw(card)
    draw.fontmode = "1"

    def text(x, y, value, color, scale=2):
        draw.text((x, y), value, font=ImageFont.truetype(str(VGA_FONT_PATH), scale * 16), fill=color)

    draw.rectangle((0, 0, 1199, 148), fill=ink)
    draw.rectangle((36, 22, 69, 55), fill=yellow)
    text(45, 22, "@", ink)
    text(88, 22, "RogueBench", white)
    badge = "#55ff8c" if run["status"] in ("running", "won") else yellow
    x = 1164 - 18 * (len(status) + 2)
    draw.rectangle((x, 18, 1163, 59), fill=badge)
    text(x + 18, 22, status.upper(), ink)
    scale = 3 if len(model) + len(game) + 7 <= 41 else 2
    limit = 1128 // (9 * scale) - len(game) - 7
    if len(model) > limit:
        model = model[:limit - 3] + "..."
    text(36, 81, model, white, scale)
    text(36 + 9 * scale * len(model), 81, " plays ", muted, scale)
    text(36 + 9 * scale * (len(model) + 7), 81, game, cyan, scale)

    if screen and screen.get("rows_rich"):
        crop = _viewport(screen)
        card.paste(crop, ((1200 - crop.width) // 2, 338 - crop.height // 2))
    else:
        text(36, 314, game, cyan, 3)

    draw.rectangle((0, 526, 1199, 629), fill=ink)
    x = 36
    for label, value in stats:
        text(x, 562, label.upper(), muted)
        x += (len(label) + 1) * 18
        text(x, 562, value, white)
        x += (len(value) + 3) * 18
    text(930, 562, "roguebench.sh", cyan)
    draw.rectangle((0, 622, 1199, 629), fill="#273a53")
    if run["steps"]:
        width = max(1, round(1200 * run["steps"] / max(1, run["max_steps"])))
        draw.rectangle((0, 622, width - 1, 629), fill=cyan)
    out = io.BytesIO()
    card.save(out, "PNG")
    return out.getvalue()
