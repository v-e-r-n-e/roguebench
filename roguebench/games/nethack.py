"""NetHack 3.6.7 game adapter."""

from __future__ import annotations

import os
import re
from pathlib import Path

from roguebench.config import SYSROOT_DIR
from roguebench.games.base import GameAdapter, GameStats, LaunchSpec
from roguebench.pty_term import ScreenSnapshot


DLVL_RE = re.compile(r"Dlvl:(\d+)")
GOLD_RE = re.compile(r"\$:(\d+)")
HP_RE = re.compile(r"HP:(-?\d+)\((\d+)\)")
PW_RE = re.compile(r"Pw:(\d+)\((\d+)\)")
XP_RE = re.compile(r"Xp:(\d+)/(\d+)")
TURN_RE = re.compile(r"T:(\d+)")
SCORE_RE = re.compile(r"S:(\d+)")


class NetHackAdapter(GameAdapter):
    id = "nethack"
    name = "NetHack"
    version = "3.6.7"
    description = "The canonical deep roguelike — 40 years of emergent item interactions, pets, altars, shops, and permadeath."
    cols = 80
    rows = 24
    supports_seed = False
    binary_name = "nethack"

    def _find_data_dir(self) -> Path | None:
        candidates = [
            SYSROOT_DIR / "usr/lib/games/nethack",
            Path("/usr/lib/games/nethack"),
            Path("/usr/games/lib/nethackdir"),
        ]
        for c in candidates:
            if c.exists():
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
            raise FileNotFoundError("NetHack binary not found. Run scripts/install_games.sh first.")

        nhdir = run_dir / "nhdir"
        nhdir.mkdir(parents=True, exist_ok=True)
        (nhdir / "save").mkdir(exist_ok=True)

        # Symlink static game data into isolated writable playground
        src_data = self._find_data_dir()
        if src_data:
            for item in src_data.iterdir():
                if item.name in ("save", "perm", "record", "logfile", "xlogfile", "nethack-console"):
                    continue
                target = nhdir / item.name
                if not target.exists():
                    try:
                        os.symlink(item, target)
                    except OSError:
                        pass

        for fname in ("perm", "record", "logfile", "xlogfile"):
            fp = nhdir / fname
            if not fp.exists():
                fp.write_text("", encoding="utf-8")

        extra = extra or {}
        role = extra.get("role", "Valkyrie")
        race = extra.get("race", "Dwarf")
        gender = extra.get("gender", "female")
        align = extra.get("align", "lawful")

        rc_path = run_dir / "nethackrc"
        rc_path.write_text(
            "\n".join(
                [
                    "OPTIONS=color,number_pad:0,autopickup:false,lit_corridor,showexp,time,showscore",
                    f"OPTIONS=name:{character_name}",
                    f"OPTIONS=role:{role},race:{race},gender:{gender},align:{align}",
                    "OPTIONS=!sparkle,!legacy,verbose",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        return LaunchSpec(
            cmd=[str(binary), "-d", str(nhdir), "-u", character_name],
            cwd=run_dir,
            env={
                "NETHACKDIR": str(nhdir),
                "NETHACKOPTIONS": f"@{rc_path}",
                "HOME": str(run_dir),
            },
            cols=self.cols,
            rows=self.rows,
        )

    def has_save_file(self, run_dir: Path) -> bool:
        sdir = run_dir / "nhdir" / "save"
        return sdir.exists() and any(p.is_file() for p in sdir.iterdir())

    def save_and_quit(self, term, run_dir: Path) -> bool:
        import time

        if not term.is_alive():
            return self.has_save_file(run_dir)
        for seq in ("<ESC>", "<SPACE>", "S", "y", "<SPACE>"):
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
            phase=prev.phase if prev else "menu",
        )

        text = snap.text
        lower = text.lower()
        status_block = "\n".join(snap.lines[-3:])

        m_hp = HP_RE.search(status_block)
        if m_hp:
            stats.hp = int(m_hp.group(1))
            stats.max_hp = int(m_hp.group(2))
            if stats.phase != "dead":
                stats.phase = "playing"
            if stats.hp <= 0:
                stats.alive = False
                stats.phase = "dead"

        m_pw = PW_RE.search(status_block)
        if m_pw:
            stats.mp = int(m_pw.group(1))
            stats.max_mp = int(m_pw.group(2))

        m_dlvl = DLVL_RE.search(status_block)
        if m_dlvl:
            d = int(m_dlvl.group(1))
            stats.depth = max(stats.depth, d)
            stats.location = f"Dlvl:{d}"

        m_gold = GOLD_RE.search(status_block)
        if m_gold:
            stats.gold = int(m_gold.group(1))

        m_xp = XP_RE.search(status_block)
        if m_xp:
            stats.xp_level = int(m_xp.group(1))
            stats.xp = int(m_xp.group(2))

        m_turn = TURN_RE.search(status_block)
        if m_turn:
            stats.game_turns = max(stats.game_turns, int(m_turn.group(1)))

        m_score = SCORE_RE.search(status_block)
        if m_score:
            stats.score = max(stats.score, int(m_score.group(1)))

        flags = []
        for flag in ("Hungry", "Weak", "Fainting", "Satiated", "Burdened", "Stressed", "Strained", "Blind", "Conf", "Stun", "Ill", "FoodPois", "Hallu"):
            if flag in status_block:
                flags.append(flag)
        stats.status_flags = flags

        if any(
            m in lower
            for m in (
                "you die...",
                "do you want your possessions identified",
                "goodbye ",
                "rest in peace",
                "you ascend to the status of demigod",
            )
        ):
            if "you ascend to the status of demigod" in lower:
                stats.won = True
                stats.phase = "won"
            else:
                stats.alive = False
                stats.phase = "dead"

        return stats

    def parse_postmortem(self, run_dir: Path, last_stats: GameStats) -> GameStats:
        xlog = run_dir / "nhdir" / "xlogfile"
        if xlog.exists():
            lines = [ln.strip() for ln in xlog.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
            if lines:
                fields = dict(part.split("=", 1) for part in lines[-1].split("\t") if "=" in part)
                if "points" in fields:
                    last_stats.score = max(last_stats.score, int(fields["points"]))
                if "maxlvl" in fields:
                    last_stats.depth = max(last_stats.depth, int(fields["maxlvl"]))
                if "turns" in fields:
                    last_stats.game_turns = max(last_stats.game_turns, int(fields["turns"]))
                if "death" in fields:
                    last_stats.cause_of_death = fields["death"]
                    last_stats.alive = False
                    last_stats.won = fields["death"].strip().lower() == "ascended"
                    last_stats.phase = "won" if last_stats.won else "dead"
        return last_stats
