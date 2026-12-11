"""Brogue CE (Community Edition) v1.16 terminal game adapter."""

from __future__ import annotations

import re
from pathlib import Path

from roguebench.games.base import GameAdapter, GameStats, LaunchSpec
from roguebench.pty_term import ScreenSnapshot


DEPTH_RE = re.compile(r"Depth:\s*(\d+)")
HEALTH_PCT_RE = re.compile(r"Health:\s*(\d+)%")
HEALTH_NUM_RE = re.compile(r"Health:\s*(\d+)\s*\((\d+)\)")
GOLD_RE = re.compile(r"Gold:\s*(\d+)")
STR_RE = re.compile(r"Strength:\s*(\d+)")
ARMOR_RE = re.compile(r"Armor:\s*(\d+)")


class BrogueAdapter(GameAdapter):
    id = "brogue"
    name = "Brogue CE"
    version = "1.16 (Terminal)"
    description = "Systemic, elegant roguelike with spreading fire, gases, water, stealth, and zero XP grinding — pure tactical reasoning."
    cols = 100
    rows = 34
    supports_seed = True
    binary_name = "brogue"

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
            raise FileNotFoundError("Brogue CE binary not found. Run scripts/install_games.sh first.")

        saves = sorted(run_dir.glob("*.broguesave"), key=lambda p: p.stat().st_mtime, reverse=True)
        if resume and saves:
            cmd = [str(binary), "-t", "-o", str(saves[0])]
        elif seed is not None:
            cmd = [str(binary), "-t", "-s", str(seed)]
        else:
            cmd = [str(binary), "-t", "-n"]

        return LaunchSpec(
            cmd=cmd,
            cwd=run_dir,
            env={"HOME": str(run_dir)},
            cols=self.cols,
            rows=self.rows,
        )

    def has_save_file(self, run_dir: Path) -> bool:
        return any(run_dir.glob("*.broguesave"))

    def save_and_quit(self, term, run_dir: Path) -> bool:
        import time

        if not term.is_alive():
            return self.has_save_file(run_dir)
        for seq in ("<ESC>", "<SPACE>", "S", "<ENTER>", "<SPACE>"):
            if not term.is_alive():
                break
            term.send_keys(seq, settle=0.14)
            time.sleep(0.12)
        deadline = time.monotonic() + 2.5
        while term.is_alive() and time.monotonic() < deadline:
            term.send_keys("<ENTER>", settle=0.08)
            time.sleep(0.1)
        return self.has_save_file(run_dir)

    def parse_screen(self, snap: ScreenSnapshot, prev: GameStats | None = None) -> GameStats:
        stats = GameStats(
            hp=prev.hp if prev else None,
            max_hp=prev.max_hp if prev else None,
            mp=None,
            max_mp=None,
            xp_level=1,
            xp=0,
            depth=prev.depth if prev else 0,
            location=prev.location if prev else "",
            gold=prev.gold if prev else 0,
            score=prev.score if prev else 0,
            game_turns=prev.game_turns if prev else 0,
            phase=prev.phase if prev else "menu",
        )

        sidebar = "\n".join(line[:24] for line in snap.lines)
        text = snap.text
        lower = text.lower()

        m_depth = DEPTH_RE.search(sidebar) or DEPTH_RE.search(text)
        if m_depth:
            d = int(m_depth.group(1))
            stats.depth = max(stats.depth, d)
            stats.location = f"Depth:{d}"
            if stats.phase != "dead":
                stats.phase = "playing"

        m_hnum = HEALTH_NUM_RE.search(sidebar)
        m_hpct = HEALTH_PCT_RE.search(sidebar)
        if m_hnum:
            stats.hp = int(m_hnum.group(1))
            stats.max_hp = int(m_hnum.group(2))
            if stats.phase != "dead":
                stats.phase = "playing"
        elif m_hpct:
            stats.hp = int(m_hpct.group(1))
            stats.max_hp = 100
            if stats.phase != "dead":
                stats.phase = "playing"

        m_gold = GOLD_RE.search(sidebar) or GOLD_RE.search(text)
        if m_gold:
            stats.gold = int(m_gold.group(1))
            stats.score = max(stats.score, stats.gold)

        flags = []
        for flag in ("Hungry", "Weak", "Fainting", "Starving", "Burning", "Poisoned", "Confused", "Hallucinating", "Levitation", "Telepathy"):
            if flag.lower() in sidebar.lower():
                flags.append(flag)
        stats.status_flags = flags

        death_markers = ("you die...", "you died", "killed by", "burned to death", "starved to death")
        for line in snap.lines[:4]:
            if stats.phase == "playing" and any(m in line.lower() for m in death_markers):
                stats.alive = False
                stats.phase = "dead"
                stats.cause_of_death = line.strip()[:160]
                break
        if re.search(r"congratulations; you have (?:escaped from|transcended) the dungeons of doom!", lower):
            stats.won = True
            stats.phase = "won"

        return stats

    def parse_postmortem(self, run_dir: Path, last_stats: GameStats) -> GameStats:
        for path in run_dir.rglob("*RunHistory.txt"):
            rows = path.read_text(encoding="utf-8", errors="replace").splitlines()
            if not rows:
                continue
            fields = rows[-1].split("\t")
            if len(fields) != 9 or fields[2] not in ("Escaped", "Mastered", "Died", "Quit"):
                continue
            try:
                score, gold, _, depth, turns = map(int, fields[4:])
            except ValueError:
                continue
            last_stats.score, last_stats.gold = score, gold
            last_stats.depth = max(last_stats.depth, depth)
            last_stats.game_turns = turns
            last_stats.won = fields[2] in ("Escaped", "Mastered")
            last_stats.alive = last_stats.won
            last_stats.phase = "won" if last_stats.won else "left" if fields[2] == "Quit" else "dead"
            last_stats.cause_of_death = fields[3] if fields[2] == "Died" else ""
            break
        return last_stats
