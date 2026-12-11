"""Dungeon Crawl Stone Soup (DCSS) game adapter."""

from __future__ import annotations

import re
from pathlib import Path

from roguebench.config import SYSROOT_DIR
from roguebench.games.base import GameAdapter, GameStats, LaunchSpec
from roguebench.pty_term import ScreenSnapshot


HP_RE = re.compile(r"Health:\s*(-?\d+)/(\d+)")
MP_RE = re.compile(r"Magic:\s*(\d+)/(\d+)")
XL_RE = re.compile(r"XL:\s*(\d+)")
PLACE_RE = re.compile(r"Place:\s*([A-Za-z0-9: _'-]+)")
DEPTH_RE = re.compile(r":(\d+)")
TIME_RE = re.compile(r"Time:\s*(\d+(?:\.\d+)?)")
GOLD_RE = re.compile(r"Gold:\s*(\d+)")


class DcssAdapter(GameAdapter):
    id = "dcss"
    name = "Dungeon Crawl Stone Soup"
    version = "0.28.0"
    description = "Pure tactical roguelike focused on positioning, threat evaluation, god abilities, and zero-grind combat."
    cols = 80
    rows = 24
    supports_seed = True
    binary_name = "crawl"

    def _find_data_dir(self) -> Path | None:
        candidates = [
            SYSROOT_DIR / "usr/share/crawl",
            Path("/usr/share/crawl"),
        ]
        for c in candidates:
            if (c / "dat").exists():
                return c
        return None

    def prepare_launch(
        self,
        run_dir: Path,
        character_name: str = "RogueBot",
        seed: int | None = None,
        extra: dict | None = None,
    ) -> LaunchSpec:
        binary = self.find_binary()
        if not binary:
            raise FileNotFoundError("DCSS (crawl) binary not found. Run scripts/install_games.sh first.")

        saves_dir = run_dir / "saves"
        morgue_dir = run_dir / "morgue"
        saves_dir.mkdir(parents=True, exist_ok=True)
        morgue_dir.mkdir(parents=True, exist_ok=True)

        extra = extra or {}
        species = extra.get("species", "Mi")
        background = extra.get("background", "Be")

        rc_path = run_dir / "init.txt"
        rc_path.write_text(
            "\n".join(
                [
                    "auto_butcher = true",
                    "default_manual_training = false",
                    "show_more = false",
                    "small_more = true",
                    "char_set = ascii",
                    "use_fake_cursor = true",
                    "confirm_butcher = never",
                    "easy_eat_chunks = true",
                    "hp_warning = 35",
                    f"morgue_dir = {morgue_dir}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        cmd = [
            str(binary),
            "-dir", str(saves_dir),
            "-rc", str(rc_path),
            "-morgue", str(morgue_dir),
            "-name", character_name,
            "-species", species,
            "-background", background,
        ]
        if seed is not None:
            cmd.extend(["-seed", str(seed)])

        data_dir = self._find_data_dir()
        cwd = data_dir if data_dir else run_dir

        return LaunchSpec(
            cmd=cmd,
            cwd=cwd,
            env={"HOME": str(run_dir)},
            cols=self.cols,
            rows=self.rows,
        )

    def system_prompt(self) -> str:
        return """You are playing Dungeon Crawl Stone Soup (DCSS) in an 80x24 ASCII terminal.

GOAL: Survive tactical combat in the Dungeon, explore thoroughly, collect weapons/armor/potions/scrolls, descend stairs (Dungeon:1 -> Dungeon:2 -> ...), worship and use god abilities, and go as deep as possible.

CORE DCSS KEYBINDINGS (CASE-SENSITIVE):
- Movement (8 directions): h=W, j=S, k=N, l=E, y=NW, u=NE, b=SW, n=SE. Bump enemies to melee attack.
- 'o' = auto-explore! (Huge DCSS superpower: safely explores until an enemy, item, or stairs appears.)
- '<TAB>' = auto-fight nearest visible monster! (Use carefully — retreat manually if HP gets low!)
- '5' = rest until HP/MP full (stops immediately if an enemy appears). '.' = wait 1 turn.
- '>' = descend stairs. '<' = ascend stairs (great escape tactic!).
- 'g' = pick up item at feet. 'd' = drop. 'i' = inventory.
- 'w' = wield weapon. 'W' = wear armor. 'P' = put on jewellery.
- 'q' = quaff potion. 'r' = read scroll. 'V' = evoke wand/item. 'a' = use god ability (e.g. Trog's Berserk / Trog's Hand!).
- 'f' = fire ranged weapon. 'x' = examine map. 'X' = level map.
- <SPACE> or <ENTER> clears '--more--' prompts. <ESC> cancels menus.
- NEVER press <CTRL-Q> (that quits the character permanently!).

TACTICAL RULES:
- Pull enemies into narrow corridors so you fight 1v1 instead of getting surrounded!
- Check Health on the right HUD every turn. If HP < 45% in a fight, use a healing potion ('q'), god ability ('a'), or retreat upstairs ('<').
- After clearing enemies, press '5' to heal to full before exploring more."""

    def parse_screen(self, snap: ScreenSnapshot, prev: GameStats | None = None) -> GameStats:
        stats = GameStats(
            hp=prev.hp if prev else None,
            max_hp=prev.max_hp if prev else None,
            mp=prev.mp if prev else None,
            max_mp=prev.max_mp if prev else None,
            xp_level=prev.xp_level if prev else None,
            xp=prev.xp if prev else None,
            depth=prev.depth if prev else 0,
            location=prev.location if prev else "",
            gold=prev.gold if prev else 0,
            score=prev.score if prev else 0,
            game_turns=prev.game_turns if prev else 0,
            phase=prev.phase if prev else "menu",
        )

        text = snap.text
        lower = text.lower()

        m_hp = HP_RE.search(text)
        if m_hp:
            stats.hp = int(m_hp.group(1))
            stats.max_hp = int(m_hp.group(2))
            if stats.phase != "dead":
                stats.phase = "playing"
            if stats.hp <= 0:
                stats.alive = False
                stats.phase = "dead"

        m_mp = MP_RE.search(text)
        if m_mp:
            stats.mp = int(m_mp.group(1))
            stats.max_mp = int(m_mp.group(2))

        m_xl = XL_RE.search(text)
        if m_xl:
            stats.xp_level = int(m_xl.group(1))

        m_place = PLACE_RE.search(text)
        if m_place:
            loc = m_place.group(1).strip()
            stats.location = loc
            dm = DEPTH_RE.search(loc)
            if dm:
                stats.depth = max(stats.depth, int(dm.group(1)))

        m_time = TIME_RE.search(text)
        if m_time:
            stats.game_turns = max(stats.game_turns, int(float(m_time.group(1))))

        m_gold = GOLD_RE.search(text)
        if m_gold:
            stats.gold = int(m_gold.group(1))

        if any(m in lower for m in ("you die...", "you have escaped!", "high scores:", "press enter to continue")):
            if "you have escaped!" in lower:
                stats.won = True
                stats.phase = "won"
            elif "you die" in lower or "high scores:" in lower:
                stats.alive = False
                stats.phase = "dead"

        if stats.phase in ("playing", "dead") and stats.score == 0:
            stats.score = stats.gold + stats.depth * 300 + (stats.xp_level or 1) * 150

        return stats

    def parse_postmortem(self, run_dir: Path, last_stats: GameStats) -> GameStats:
        morgue_dir = run_dir / "morgue"
        if not morgue_dir.exists():
            return last_stats
        txts = sorted(morgue_dir.glob("morgue-*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not txts:
            return last_stats
        content = txts[0].read_text(encoding="utf-8", errors="ignore")
        m_score = re.search(r"^\s*(\d+)\s+\S+\s+the\s+", content, re.MULTILINE)
        if m_score:
            last_stats.score = max(last_stats.score, int(m_score.group(1)))
        m_turns = re.search(r"lasted\s+[\d:]+\s+\((\d+)\s+turns\)", content)
        if m_turns:
            last_stats.game_turns = max(last_stats.game_turns, int(m_turns.group(1)))
        for line in content.splitlines()[:12]:
            if any(k in line.lower() for k in ("slain by", "killed by", "succumbed", "starved", "escaped with the orb", "quit the game")):
                last_stats.cause_of_death = line.strip()
                if "escaped with the orb" in line.lower():
                    last_stats.won = True
                    last_stats.phase = "won"
                else:
                    last_stats.alive = False
                    last_stats.phase = "dead"
                break
        return last_stats
