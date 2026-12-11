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
TURN_RE = re.compile(r"Turn:\s*(\d+)")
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
        resume: bool = False,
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
                    "show_game_time = false",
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

    def has_save_file(self, run_dir: Path) -> bool:
        sdir = run_dir / "saves"
        return sdir.exists() and any(sdir.glob("*.cs"))

    def save_and_quit(self, term, run_dir: Path) -> bool:
        import time

        if not term.is_alive():
            return self.has_save_file(run_dir)
        for seq in ("<ESC>", "<SPACE>", "<CTRL-S>", "y", "<SPACE>"):
            if not term.is_alive():
                break
            term.send_keys(seq, settle=0.12)
            time.sleep(0.1)
        deadline = time.monotonic() + 2.5
        while term.is_alive() and time.monotonic() < deadline:
            term.send_keys("<SPACE>", settle=0.08)
            time.sleep(0.1)
        return self.has_save_file(run_dir)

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
            elapsed_game_time=prev.elapsed_game_time if prev else None,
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

        m_turn = TURN_RE.search(text)
        if m_turn:
            stats.game_turns = max(stats.game_turns, int(m_turn.group(1)))
        m_time = TIME_RE.search(text)
        if m_time:
            stats.elapsed_game_time = float(m_time.group(1))

        m_gold = GOLD_RE.search(text)
        if m_gold:
            stats.gold = int(m_gold.group(1))

        if "you have escaped!" in lower:
            # The same message appears when leaving without the Orb.
            stats.alive = False
            stats.phase = "left"
        elif "you die..." in lower:
            stats.alive = False
            stats.phase = "dead"

        if stats.phase in ("playing", "dead", "left"):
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
            last_stats.score = int(m_score.group(1))
        m_turns = re.search(r"lasted\s+[\d:]+\s+\((\d+)\s+turns\)", content)
        if m_turns:
            last_stats.game_turns = max(last_stats.game_turns, int(m_turns.group(1)))
        for line in content.splitlines()[:12]:
            outcome = line.strip().lower()
            if outcome.startswith("escaped with the orb"):
                last_stats.won = True
                last_stats.alive = True
                last_stats.phase = "won"
            elif outcome.startswith(("left the dungeon", "got out of the dungeon",
                                     "safely got out of the dungeon", "quit the game")):
                last_stats.alive = False
                last_stats.phase = "left"
            elif any(k in outcome for k in ("slain by", "killed by", "succumbed", "starved")):
                last_stats.cause_of_death = line.strip()
                last_stats.alive = False
                last_stats.phase = "dead"
            else:
                continue
            break
        return last_stats
