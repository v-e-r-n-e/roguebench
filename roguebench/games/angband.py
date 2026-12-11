"""Angband 4.2.5 game adapter (ncurses GCU mode)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from roguebench.config import SYSROOT_DIR
from roguebench.games.base import GameAdapter, GameStats, LaunchSpec
from roguebench.pty_term import ScreenSnapshot


LVL_RE = re.compile(r"LEVEL\s+(\d+)")
EXP_RE = re.compile(r"EXP\s+(\d+)")
AU_RE = re.compile(r"AU\s+(\d+)")
HP_RE = re.compile(r"HP\s+(-?\d+)/\s*(\d+)")
SP_RE = re.compile(r"SP\s+(\d+)/\s*(\d+)")
DEPTH_FT_RE = re.compile(r"(\d+)'")


class AngbandAdapter(GameAdapter):
    id = "angband"
    name = "Angband"
    version = "4.2.5"
    description = "Tolkien-inspired 100-level dungeon dive testing long-horizon preparation, town shopping, and survival discipline."
    cols = 80
    rows = 24
    supports_seed = False
    binary_name = "angband"

    def _find_share_dir(self) -> Path | None:
        candidates = [
            SYSROOT_DIR / "usr/share/angband",
            SYSROOT_DIR / "usr/share/games/angband",
            Path("/usr/share/angband"),
            Path("/usr/share/games/angband"),
        ]
        for c in candidates:
            if c.exists():
                return c
        return None

    def _find_config_dir(self) -> Path | None:
        candidates = [
            SYSROOT_DIR / "etc/angband",
            Path("/etc/angband"),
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
            raise FileNotFoundError("Angband binary not found. Run scripts/install_games.sh first.")

        user_dir = run_dir / "user"
        var_dir = run_dir / "var_angband"
        user_dir.mkdir(parents=True, exist_ok=True)
        (var_dir / "save").mkdir(parents=True, exist_ok=True)
        (var_dir / "scores").mkdir(parents=True, exist_ok=True)
        (var_dir / "panic").mkdir(parents=True, exist_ok=True)
        (var_dir / "archive").mkdir(parents=True, exist_ok=True)

        cmd = [str(binary), "-mgcu", f"-u{character_name}"]
        if not (resume and self.has_save_file(run_dir)):
            cmd.append("-n")
        share_dir = self._find_share_dir()
        cfg_dir = self._find_config_dir()
        if cfg_dir:
            if (cfg_dir / "gamedata").exists():
                cmd.append(f"-dgamedata={cfg_dir / 'gamedata'}")
            if (cfg_dir / "customize").exists():
                cmd.append(f"-dpref={cfg_dir / 'customize'}")
        if share_dir:
            for sub in ("screens", "help", "fonts", "tiles", "sounds", "icons"):
                if (share_dir / sub).exists():
                    cmd.append(f"-d{sub}={share_dir / sub}")
        cmd.append(f"-duser={user_dir}")
        # The native Mac build resolves its default directories from the account,
        # ignoring HOME. Debian multiuser builds reject these extra overrides.
        if sys.platform == "darwin":
            cmd.extend(f"-d{sub}={var_dir / sub}" for sub in ("save", "scores", "panic", "archive"))

        return LaunchSpec(
            cmd=cmd,
            cwd=run_dir,
            env={"HOME": str(run_dir), "ROGUEBENCH_ANGBAND_VAR": str(var_dir)},
            cols=self.cols,
            rows=self.rows,
        )

    def has_save_file(self, run_dir: Path) -> bool:
        for base in (run_dir / "var_angband" / "save", run_dir / "user" / "save"):
            if base.exists() and any(p.is_file() for p in base.iterdir()):
                return True
        return False

    def save_and_quit(self, term, run_dir: Path) -> bool:
        import time

        if not term.is_alive():
            return self.has_save_file(run_dir)
        for seq in ("<ESC>", "<SPACE>", "<CTRL-X>", "<SPACE>"):
            if not term.is_alive():
                break
            term.send_keys(seq, settle=0.14)
            time.sleep(0.12)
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

        sidebar = "\n".join(line[:18] for line in snap.lines)
        text = snap.text
        lower = text.lower()

        m_hp = HP_RE.search(sidebar)
        if m_hp:
            stats.hp = int(m_hp.group(1))
            stats.max_hp = int(m_hp.group(2))
            if stats.phase != "dead":
                stats.phase = "playing"
            if stats.hp <= 0:
                stats.alive = False
                stats.phase = "dead"

        m_sp = SP_RE.search(sidebar)
        if m_sp:
            stats.mp = int(m_sp.group(1))
            stats.max_mp = int(m_sp.group(2))

        m_lvl = LVL_RE.search(sidebar)
        if m_lvl:
            stats.xp_level = int(m_lvl.group(1))

        m_exp = EXP_RE.search(sidebar)
        if m_exp:
            stats.xp = int(m_exp.group(1))

        m_au = AU_RE.search(sidebar)
        if m_au:
            stats.gold = int(m_au.group(1))

        bottom = "\n".join(snap.lines[-3:]) if snap.lines else ""
        if "Town" in bottom:
            stats.location = "Town"
        else:
            m_ft = DEPTH_FT_RE.search(bottom)
            if m_ft:
                feet = int(m_ft.group(1))
                dlvl = max(1, feet // 50)
                stats.depth = max(stats.depth, dlvl)
                stats.location = f"{feet}' (L{dlvl})"

        flags = []
        for flag in ("Hungry", "Weak", "Faint", "Full", "Blind", "Confused", "Poisoned", "Afraid", "Cut", "Stun"):
            if flag in bottom:
                flags.append(flag)
        stats.status_flags = flags

        if any(m in lower for m in ("you die.", "rest in peace", "tombstone", "killed by")):
            if "you die" in lower or "rest in peace" in lower:
                stats.alive = False
                stats.phase = "dead"
                for line in snap.lines:
                    if "killed by" in line.lower() or "slain by" in line.lower():
                        stats.cause_of_death = line.strip()[:160]
                        break

        if stats.phase == "playing" and ("you have won the game!" in lower or "***WINNER***" in sidebar):
            stats.phase = "won"
            stats.won = True

        if stats.phase in ("playing", "dead", "won"):
            stats.score = max(stats.score, (stats.xp or 0) + stats.gold // 2 + stats.depth * 250)

        return stats
