"""ADOM 3.3.3 (Ancient Domains of Mystery) game adapter."""

from __future__ import annotations

import re
from pathlib import Path

from roguebench.games.base import GameAdapter, GameStats, LaunchSpec
from roguebench.pty_term import ScreenSnapshot


ADOM_CFG = """# RogueBench isolated ADOM 3.3.3 configuration
Auto_Swap_Neutral = true
Check_Item_In_Hand = true
Colored_PC = true
Fast_More = false
Questioned_Attributes = false
Quick_Mark = true
Show_Experience = true
Stop_Walking_At_Trap = true
Auto_Pickup = ""
Message_Buffer_Size = 500
"""

HP_RE = re.compile(r"H:\s*(-?\d+)\((\d+)\)")
PP_RE = re.compile(r"P:\s*(\d+)\((\d+)\)")
EXP_RE = re.compile(r"Exp:\s*(\d+)/(\d+)")
TURN_RE = re.compile(r"(?:M:|T:)\s*(\d+)")
LOC_RE = re.compile(r"Exp:\s*\d+/\d+\s+([A-Za-z0-9:_-]+)\s+(?:Sp:|M:|T:)")
DEPTH_LOC_RE = re.compile(r"([A-Z]{1,4}):(\d+)")


class AdomAdapter(GameAdapter):
    id = "adom"
    name = "ADOM"
    version = "3.3.3 (Free ASCII)"
    description = "Ancient Domains of Mystery — sprawling classic roguelike with overworld, quests, corruption, and lethal dungeons."
    cols = 80
    rows = 25
    supports_seed = False
    binary_name = "adom"

    def prepare_launch(
        self,
        run_dir: Path,
        character_name: str = "RogueBot",
        seed: int | None = None,
        extra: dict | None = None,
    ) -> LaunchSpec:
        binary = self.find_binary()
        if not binary:
            raise FileNotFoundError("ADOM 3.3.3 binary not found. Run scripts/install_games.sh first.")

        home_dir = run_dir / "home"
        adom_data = home_dir / ".adom.data"
        adom_data.mkdir(parents=True, exist_ok=True)
        (adom_data / "adom.cfg").write_text(ADOM_CFG, encoding="utf-8")

        return LaunchSpec(
            cmd=[str(binary)],
            cwd=run_dir,
            env={"HOME": str(home_dir)},
            cols=self.cols,
            rows=self.rows,
        )

    def system_prompt(self) -> str:
        return """You are playing ADOM (Ancient Domains of Mystery) v3.3.3 in an 80x25 ASCII terminal.

GOAL: Create a character, survive, explore Drakalor Chain & dungeons (Terinyo village, Puppy Cave, Carpenter's dungeon, Small Cave, Caverns of Chaos), gain XP/levels/gear, and push as deep as possible without dying.

MENU & CHARACTER CREATION TIPS:
- Title screen: the bottom line reads '--- Play the Game --- Credits ---'. Press P to play. <ENTER> and 'g' do nothing there.
- From then on, menus mark each choice's key with a highlighted letter, listed under MENU HOTKEYS. Press the letter shown.
- Press <SPACE> or <ENTER> whenever you see [more] / (more) / press any key prompts!
- During character creation, you can pick quick options (e.g. 'r' for random or pick a sturdy race/class like Dwarf/Orc/High Elf + Fighter/Paladin/Barbarian/Archer), accept attributes, and enter a short name + <ENTER>.
- If asked about tutorial/hints or star sign, follow the prompt letters shown on screen.

CORE ADOM 3.3.3 KEYBINDINGS (CASE-SENSITIVE — NUMPAD MOVEMENT!):
- IMPORTANT: DO NOT use h/j/k/l for movement! In ADOM 3.3.3, movement uses NUMPAD DIGITS (or arrow keys):
    7=NW  8=N   9=NE
    4=W   5=wait 6=E
    1=SW  2=S   3=SE
  Bump into enemies using 1-9 to melee attack!
- '5' or '.' = wait one turn. 'w5' = rest until healed (interrupted by enemies).
- '>' = descend stairs OR enter a location on the wilderness map (stand on '*' Terinyo or 'o' cave and press '>').
- '<' = ascend stairs OR leave a dungeon/village back to the Drakalor Chain wilderness map.
- ',' = pick up item(s) at feet. 'd' = drop item.
- 'i' = open inventory & equipment screen (in ADOM, 'i' manages wearing/wielding too!).
- 'e' = eat food/corpse! Watch for Hungry / Starving on the bottom status line!
- 'o' = open door (then direction 1-9), 'c' = close door, 'k' = kick (direction 1-9).
- 's' = search for secret doors/traps.
- 'C' = chat with NPC (then direction 1-9) — talk to village elder / tiny girl / druid in Terinyo for quests!
- 't' = shoot/throw missile weapon. 'q' = drink potion. 'r' = read scroll/book. 'z' = zap wand. 'Z' = cast spell.
- 'a' = apply skill (e.g. First Aid, Healing). 'F1'-'F7' = tactics (F1 berserk, F4 normal, F7 coward — use coward to flee!).
- '_' = pray to deity in dire emergencies. 'l' = look around (press 'l' then move cursor with 1-9, ESC to exit).
- NEVER press 'Q' unless you want to quit the game!

SURVIVAL RULES:
- Watch HP (H:cur(max)) closely! Retreat or switch to Coward tactics (F7) and heal if HP drops below 40%.
- On the wilderness map (DrCh), walk onto Terinyo ('*' near start) with 1-9 and press '>' to enter, or enter a nearby dungeon ('o') with '>'.
- Always read row 00 message line(s) and clear [more] prompts with <SPACE>."""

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

        # Death / end-of-game detection
        if any(
            marker in lower
            for marker in (
                "you die...",
                "do you want to see the",
                "high score list",
                "summary of your",
                "memorial file",
                "died on level",
                "was killed by",
                "starved to death",
            )
        ):
            if stats.phase == "playing" or "you die" in lower or "was killed by" in lower:
                stats.alive = False
                stats.phase = "dead"
                for line in snap.lines:
                    ll = line.lower()
                    if any(k in ll for k in ("killed by", "died", "starved", "slain")):
                        stats.cause_of_death = line.strip()[:160]
                        break

        # Parse bottom status bar (rows 22-24)
        status_block = "\n".join(snap.lines[-4:])
        m_hp = HP_RE.search(status_block)
        if m_hp:
            stats.hp = int(m_hp.group(1))
            stats.max_hp = int(m_hp.group(2))
            if stats.phase != "dead":
                stats.phase = "playing"
            if stats.hp <= 0:
                stats.alive = False
                stats.phase = "dead"

        m_pp = PP_RE.search(status_block)
        if m_pp:
            stats.mp = int(m_pp.group(1))
            stats.max_mp = int(m_pp.group(2))

        m_exp = EXP_RE.search(status_block)
        if m_exp:
            stats.xp_level = int(m_exp.group(1))
            stats.xp = int(m_exp.group(2))

        m_turn = TURN_RE.search(status_block)
        if m_turn:
            stats.game_turns = max(stats.game_turns, int(m_turn.group(1)))
        elif stats.phase == "playing" and prev and prev.phase == "playing":
            stats.game_turns = prev.game_turns + 1

        m_loc = LOC_RE.search(status_block)
        if m_loc:
            loc = m_loc.group(1).strip()
            stats.location = loc
            dm = DEPTH_LOC_RE.search(loc)
            if dm:
                stats.depth = max(stats.depth, int(dm.group(2)))
            elif loc and loc not in ("Drakalor Chain", "DrCh"):
                stats.depth = max(stats.depth, 1)

        # Hunger / status flags on bottom rows
        flags = []
        for flag in ("Hungry", "Starving", "Satiated", "Bloated", "Burdened", "Strained", "Poisoned", "Sick", "Confused", "Blind", "Coward", "Berserk"):
            if flag in status_block:
                flags.append(flag)
        stats.status_flags = flags

        # Rough live score estimate from XP + depth + turns until .flg is written
        if stats.phase in ("playing", "dead") and stats.score == 0:
            stats.score = (stats.xp or 0) + stats.depth * 250 + stats.game_turns

        return stats

    def parse_postmortem(self, run_dir: Path, last_stats: GameStats) -> GameStats:
        adom_data = run_dir / "home" / ".adom.data"
        if not adom_data.exists():
            return last_stats
        flgs = sorted(adom_data.glob("*.flg"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not flgs:
            return last_stats
        content = flgs[0].read_text(encoding="utf-8", errors="ignore")
        m_score = re.search(r"scored\s+(\d+)\s+points", content, re.IGNORECASE)
        if m_score:
            last_stats.score = max(last_stats.score, int(m_score.group(1)))
        m_turns = re.search(r"survived for\s+(\d+)\s+turns", content, re.IGNORECASE)
        if m_turns:
            last_stats.game_turns = max(last_stats.game_turns, int(m_turns.group(1)))
        m_cause = re.search(r"(?:He|She|They|It)\s+(was killed by[^\n.]+|died[^\n.]+|starved[^\n.]+|quit[^\n.]+)", content)
        if m_cause:
            last_stats.cause_of_death = m_cause.group(1).strip()
            last_stats.alive = False
            last_stats.phase = "dead"
        if "won the game" in content.lower() or "saved the world" in content.lower():
            last_stats.won = True
            last_stats.phase = "won"
        return last_stats
