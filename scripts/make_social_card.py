"""Draw RogueBench's social card and favicon in the site's text-mode style.

The card is laid out on the same 9 x 16 character cell and VGA palette as the
site, drawn at 1x with the bundled IBM VGA font, then doubled with
nearest-neighbour scaling so every glyph stays pixel-sharp at 1200 x 630.

    python scripts/make_social_card.py   # writes roguebench/static/social-card.png and favicon.png
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

STATIC = Path(__file__).resolve().parent.parent / "roguebench" / "static"
FONT = ImageFont.truetype(str(STATIC / "ibm_vga_9x16.ttf"), 16)
CW, CH = 9, 16
W, H = 600, 315  # doubled to 1200 x 630
BAR = 24  # menu bar and key bar height, as on the site

BLACK = (0, 0, 0)
GRAY = (170, 170, 170)
DIM = (85, 85, 85)
WHITE = (255, 255, 255)
YELLOW = (255, 255, 85)
RED = (170, 0, 0)
HI_RED = (255, 85, 85)
GREEN = (0, 170, 0)
HI_GREEN = (85, 255, 85)
BROWN = (170, 85, 0)
CYAN = (0, 170, 170)

# 5 x 7 capitals for the title. Each pixel is half a character cell (9 x 8), the
# size of a ▀ or ▄ block, so the title is made of the same blocks a DOS screen has.
LETTERS = {
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "G": ["01111", "10000", "10000", "10011", "10001", "10001", "01111"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "C": ["01111", "10000", "10000", "10000", "10000", "10000", "01111"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
}


class Screen:
    def __init__(self) -> None:
        self.img = Image.new("RGB", (W, H), BLACK)
        self.draw = ImageDraw.Draw(self.img)
        self.draw.fontmode = "1"  # no antialiasing: the font is a bitmap at 16 px

    def text(self, x: int, y: int, s: str, fg=GRAY, bg=None) -> int:
        """Write s with its first cell's top-left corner at pixel (x, y); return the x after it."""
        if bg is not None:
            self.draw.rectangle([x, y, x + len(s) * CW - 1, y + CH - 1], fill=bg)
        self.draw.text((x, y), s, fill=fg, font=FONT)
        return x + len(s) * CW

    def spans(self, x: int, y: int, parts) -> int:
        for part in parts:
            s, fg, *bg = part
            x = self.text(x, y, s, fg, bg[0] if bg else None)
        return x


def title(scr: Screen, x0: int, y0: int, word: str) -> None:
    px_w, px_h = CW, CH // 2
    # Drop shadow first: a ▒-style checker in dark gray, one block down and right
    for i, ch in enumerate(word):
        for row, bits in enumerate(LETTERS[ch]):
            for col, bit in enumerate(bits):
                if bit != "1":
                    continue
                x = x0 + (i * 6 + col + 1) * px_w
                y = y0 + (row + 1) * px_h
                for yy in range(y, y + px_h):
                    for xx in range(x + (yy % 2), x + px_w, 2):
                        scr.img.putpixel((xx, yy), DIM)
    for i, ch in enumerate(word):
        for row, bits in enumerate(LETTERS[ch]):
            for col, bit in enumerate(bits):
                if bit == "1":
                    x = x0 + (i * 6 + col) * px_w
                    y = y0 + row * px_h
                    scr.draw.rectangle([x, y, x + px_w - 1, y + px_h - 1], fill=WHITE)


def frame(scr: Screen, x0: int, y0: int, cols: int, rows: int) -> None:
    """A single-line window: the line runs through the middle of the edge cells, as on the site."""
    x1, y1 = x0 + cols * CW - 1, y0 + rows * CH - 1
    mx, my = CW // 2, CH // 2
    scr.draw.rectangle([x0 + mx, y0 + my, x1 - mx, y1 - my + 1], outline=GRAY)


def card() -> Image.Image:
    scr = Screen()
    left = 2 * CW + 3  # two cells of margin, centred on the 600 px width
    ty = (BAR - CH) // 2

    # Menu bar
    scr.draw.rectangle([0, 0, W - 1, BAR - 1], fill=GRAY)
    x = scr.text(CW, ty, "@", YELLOW, BLACK)
    x = scr.text(x + CW, ty, "RogueBench", BLACK)
    x += 3 * CW
    scr.draw.rectangle([x, 0, x + 9 * CW - 1, BAR - 1], fill=GREEN)
    x = scr.spans(x + 2 * CW, ty, [("A", BLACK), ("rena", BLACK)]) + 2 * CW
    x = scr.spans(x + 2 * CW, ty, [("L", RED), ("eaderboard", BLACK)]) + 2 * CW
    scr.spans(x + 2 * CW, ty, [("R", RED), ("uns", BLACK)])
    scr.spans(W - 8 * CW, ty, [("●", GREEN), (" Live", BLACK)])

    # Title, made of half-cell blocks
    y = BAR + 13
    title(scr, left, y, "ROGUEBENCH")

    # What it is
    y += 4 * CH + 14
    scr.text(left, y, "Language models play the real terminal releases of", WHITE)
    scr.text(left, y + CH + 4, "ADOM, NetHack, Crawl, Brogue and Angband. Watch them live.", WHITE)

    # A window like the arena's: the dungeon on the left, the agent's move on the right
    wy = y + 2 * CH + 4 + 14
    cols = (W - 2 * left) // CW + 1
    frame(scr, left - CW // 2 - 4, wy, cols, 7)
    lx = left - CW // 2 - 4 + 2 * CW
    scr.text(lx, wy, " NetHack 3.6.7 ", WHITE, BLACK)
    scr.spans(left + (cols - 18) * CW, wy, [(" ", BLACK, BLACK), ("●", HI_GREEN, BLACK), (" Playing live ", HI_GREEN, BLACK)])

    # Two rooms and a corridor in DOS box-drawing characters
    f, w, d, door, cor = DIM, GRAY, HI_RED, BROWN, DIM
    dungeon = [
        [("┌───────┐         ┌──────", w)],
        [("│", w), ("·······", f), ("│         │", w), ("······", f)],
        [("│", w), ("··", f), ("@", WHITE), ("·", f), ("d", d), ("··", f), ("+", door), ("▒▒▒▒▒▒▒▒▒", cor), ("+", door), ("··", f), (">", WHITE), ("···", f)],
        [("│", w), ("···", f), ("$", YELLOW), ("···", f), ("│         │", w), ("······", f)],
        [("└───────┘         └──────", w)],
    ]
    my = wy + CH
    for i, row in enumerate(dungeon):
        scr.spans(lx, my + i * CH, row)

    mx = lx + 29 * CW
    scr.text(mx, my, " <RIGHT> ", BLACK, GRAY)
    scr.text(mx + 10 * CW, my, "Sent by the agent", GRAY)
    thought = [
        "Jackal two squares east, and",
        "HP is full. Fight it here in",
        "the room, not the corridor.",
    ]
    for i, line in enumerate(thought):
        scr.text(mx, my + (i + 2) * CH, line, WHITE)

    # Key bar
    scr.draw.rectangle([0, H - BAR, W - 1, H - 1], fill=GRAY)
    ky = H - BAR + ty
    x = scr.spans(2 * CW, ky, [("←→", RED), (" Step", BLACK)]) + 3 * CW
    x = scr.spans(x, ky, [("Space", RED), (" Play", BLACK)]) + 3 * CW
    x = scr.spans(x, ky, [("L", RED), (" Leaderboard", BLACK)])
    url = "roguebench.sh"
    scr.text(W - (len(url) + 2) * CW, ky, url, BLACK)

    return scr.img.resize((W * 2, H * 2), Image.NEAREST)


def favicon() -> Image.Image:
    """The menu bar's brand cell: a yellow @ on black, doubled to 18 x 32 in a 32 x 32 square."""
    cell = Image.new("RGB", (CW, CH), BLACK)
    d = ImageDraw.Draw(cell)
    d.fontmode = "1"
    d.text((0, 0), "@", fill=YELLOW, font=FONT)
    icon = Image.new("RGB", (32, 32), BLACK)
    icon.paste(cell.resize((CW * 2, CH * 2), Image.NEAREST), ((32 - CW * 2) // 2, 0))
    return icon


if __name__ == "__main__":
    card().save(STATIC / "social-card.png", optimize=True)
    favicon().save(STATIC / "favicon.png", optimize=True)
    print("wrote", STATIC / "social-card.png", "and", STATIC / "favicon.png")
