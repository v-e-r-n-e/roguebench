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
    ) -> LaunchSpec:
        binary = self.find_binary()
        if not binary:
            raise FileNotFoundError("Brogue CE binary not found. Run scripts/install_games.sh first.")

        if seed is not None:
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

    def system_prompt(self) -> str:
        return """You are playing Brogue CE (v1.16) in a 100x34 ASCII terminal.

GOAL: Descend through the Dungeons of Doom (Depth 1 -> 26), retrieve the Amulet of Yendor, collect gold & enchanted gear, use environmental mechanics (fire, gas, water, chasms, traps), and survive!

CORE BROGUE KEYBINDINGS (CASE-SENSITIVE):
- Movement (8 directions): h=W, j=S, k=N, l=E, y=NW, u=NE, b=SW, n=SE (or arrow keys for 4-way). Bump enemies to attack.
- 'x' = auto-explore! (Stops at enemies, items, stairs, or hazards — super useful.)
- 'z' = rest until healed (or until hungry / enemy arrives). '.' = wait 1 turn.
- '>' = descend stairs. '<' = ascend stairs.
- 's' = search for hidden doors and traps!
- 'i' = view inventory. 'e' = equip item (weapon/armor/ring). 'u' = unequip. 'd' = drop. 't' = throw item.
- 'q' = quaff potion. 'r' = read scroll. 'a' = apply/zap staff or wand or charm.
- 'f' = fight (auto-attack adjacent/target) or throw darts.
- <SPACE> or <ENTER> dismisses messages/prompts. <ESC> closes menus.
- NEVER press 'Q' unless you want to quit.

SURVIVAL RULES:
- Brogue has NO XP levels — your power comes from Strength potions, Enchantment scrolls, weapons, armor, staves, and clever positioning!
- Watch Health and Nutrition on the left sidebar! Eat food rations ('e' or 'i' -> select food) when hungry.
- Avoid standing in purple/green caustic gas, flames, or lava; lure enemies into hazards instead!
- If stuck in a room with no exit, press 's' (search) several times to uncover hidden doors."""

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
            game_turns=(prev.game_turns + 1) if (prev and prev.phase == "playing") else 0,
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

        if any(m in lower for m in ("you died", "killed by", "burned to death", "starved to death", "press space to continue")):
            if "you died" in lower or "killed by" in lower or "starved" in lower or "burned to death" in lower:
                stats.alive = False
                stats.phase = "dead"
                for line in snap.lines[:4]:
                    if any(k in line.lower() for k in ("died", "killed", "starved", "burned")):
                        stats.cause_of_death = line.strip()[:160]
                        break
        if "escaped the dungeons of doom" in lower:
            stats.won = True
            stats.phase = "won"

        return stats
