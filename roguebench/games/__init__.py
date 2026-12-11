"""Registry of supported roguelike game adapters."""

from __future__ import annotations

from roguebench.games.adom import AdomAdapter
from roguebench.games.angband import AngbandAdapter
from roguebench.games.base import GameAdapter, GameStats, LaunchSpec
from roguebench.games.brogue import BrogueAdapter
from roguebench.games.dcss import DcssAdapter
from roguebench.games.nethack import NetHackAdapter


ADAPTERS: dict[str, GameAdapter] = {
    "adom": AdomAdapter(),
    "nethack": NetHackAdapter(),
    "dcss": DcssAdapter(),
    "brogue": BrogueAdapter(),
    "angband": AngbandAdapter(),
}


def get_adapter(game_id: str) -> GameAdapter:
    key = game_id.lower().strip()
    if key not in ADAPTERS:
        raise ValueError(f"Unknown game '{game_id}'. Available: {', '.join(ADAPTERS)}")
    return ADAPTERS[key]


def list_adapters() -> list[dict]:
    return [adapter.metadata() for adapter in ADAPTERS.values()]


__all__ = ["ADAPTERS", "GameAdapter", "GameStats", "LaunchSpec", "get_adapter", "list_adapters"]
