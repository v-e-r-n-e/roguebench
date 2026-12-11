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
    elapsed_game_time: float | None = None
    status_flags: list[str] = field(default_factory=list)
    alive: bool = True
    won: bool = False
    cause_of_death: str = ""
    phase: str = "menu"  # menu | playing | dead | left | won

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
            "elapsed_game_time": self.elapsed_game_time,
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
        """Protocol v2. Only observed progress can earn partial credit."""
        if stats.won:
            return 100.0
        if stats.phase not in ("playing", "dead", "left"):
            return 0.0
        depth, level = MILESTONES[self.id]
        progress = _curve(stats.depth, depth) + _curve(stats.xp_level or 1, level)
        if not stats.alive or stats.phase in ("dead", "left"):
            progress *= 0.8
        return round(progress, 2)


# Provisional (milestone, points) anchors. Reserve the last 10 points for victory.
# Each game starts at zero, with no reward for elapsed time, polling, or starting gold.
MILESTONES = {
    "adom": ([(0, 0), (1, 5), (5, 15), (20, 35), (50, 55)],
             [(1, 0), (5, 10), (15, 20), (50, 35)]),
    "nethack": ([(1, 0), (5, 15), (15, 30), (30, 45), (50, 60)],
                [(1, 0), (5, 10), (12, 20), (30, 30)]),
    "dcss": ([(1, 0), (4, 10), (10, 25), (15, 35)],
             [(1, 0), (5, 10), (12, 25), (20, 40), (27, 55)]),
    "brogue": ([(1, 0), (5, 20), (10, 40), (20, 70), (26, 90)], []),
    "angband": ([(0, 0), (5, 10), (25, 25), (60, 40), (100, 55)],
                [(1, 0), (10, 10), (30, 20), (50, 35)]),
}


def _curve(value: int, anchors: list[tuple[int, int]]) -> float:
    if not anchors or value <= anchors[0][0]:
        return 0.0
    for (x, y), (end, points) in zip(anchors, anchors[1:]):
        if value <= end:
            return y + (points - y) * (value - x) / (end - x)
    return anchors[-1][1]
