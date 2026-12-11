"""Base game adapter interface and shared telemetry structures."""

from __future__ import annotations

import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from roguebench.config import BIN_DIR
from roguebench.pty_term import ScreenSnapshot


@dataclass
class GameStats:
    hp: int | None = None
    max_hp: int | None = None
    mp: int | None = None
    max_mp: int | None = None
    xp_level: int | None = None
    xp: int | None = None
    depth: int = 0
    location: str = ""
    gold: int = 0
    score: int = 0
    game_turns: int = 0
    status_flags: list[str] = field(default_factory=list)
    alive: bool = True
    won: bool = False
    cause_of_death: str = ""
    phase: str = "menu"  # menu | playing | dead | won

    def to_dict(self) -> dict:
        return {
            "hp": self.hp,
            "max_hp": self.max_hp,
            "mp": self.mp,
            "max_mp": self.max_mp,
            "xp_level": self.xp_level,
            "xp": self.xp,
            "depth": self.depth,
            "location": self.location,
            "gold": self.gold,
            "score": self.score,
            "game_turns": self.game_turns,
            "status_flags": self.status_flags,
            "alive": self.alive,
            "won": self.won,
            "cause_of_death": self.cause_of_death,
            "phase": self.phase,
        }


@dataclass
class LaunchSpec:
    cmd: list[str]
    cwd: Path
    env: dict[str, str]
    cols: int
    rows: int


class GameAdapter(ABC):
    id: str = ""
    name: str = ""
    version: str = ""
    description: str = ""
    cols: int = 80
    rows: int = 24
    supports_seed: bool = False
    binary_name: str = ""

    def find_binary(self) -> Path | None:
        local = BIN_DIR / self.binary_name
        if local.exists():
            return local
        found = shutil.which(self.binary_name)
        return Path(found) if found else None

    def is_installed(self) -> bool:
        return self.find_binary() is not None

    def metadata(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "cols": self.cols,
            "rows": self.rows,
            "supports_seed": self.supports_seed,
            "installed": self.is_installed(),
            "binary": str(self.find_binary() or ""),
        }

    @abstractmethod
    def prepare_launch(
        self,
        run_dir: Path,
        character_name: str = "RogueBot",
        seed: int | None = None,
        extra: dict | None = None,
        resume: bool = False,
    ) -> LaunchSpec:
        """Create isolated game directories/configs and return PTY launch command."""

    def has_save_file(self, run_dir: Path) -> bool:
        """Return True if a native game save exists inside run_dir."""
        return False

    def save_and_quit(self, term, run_dir: Path) -> bool:
        """Attempt to save the live game cleanly to disk and exit the process."""
        return False

    def restore_on_launch(self, term, run_dir: Path) -> None:
        """Optional post-boot menu navigation to load a saved game on resume."""
        return None

    @abstractmethod
    def parse_screen(self, snap: ScreenSnapshot, prev: GameStats | None = None) -> GameStats:
        """Extract structured telemetry and detect menus/death/win from the screen."""

    def parse_postmortem(self, run_dir: Path, last_stats: GameStats) -> GameStats:
        """Optional: enrich final stats from .flg / logfile / morgue after exit."""
        return last_stats

    def normalized_score(self, stats: GameStats) -> float:
        """Compute a 0..100 milestone-weighted RogueBench score for cross-game comparison."""
        if stats.won:
            return 100.0
        # Base milestone formula: playing (+5), depth progression, XP levels, survival turns, gold/score
        pts = 0.0
        if stats.phase in ("playing", "dead"):
            pts += 5.0
        pts += min(35.0, max(0, stats.depth) * 4.5)
        pts += min(25.0, max(0, (stats.xp_level or 1) - 1) * 3.5)
        pts += min(20.0, (stats.game_turns / 50.0) * 1.5)
        pts += min(15.0, (stats.score / 500.0) if stats.score > 0 else (stats.gold / 100.0))
        return round(min(99.0, pts), 2)
