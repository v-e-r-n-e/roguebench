# Agent behaviour

What models did in live runs, and the harness bugs those runs exposed. Runs are named by their
run ID.

## The harness is the same for every game

Every model gets the same instructions for every game, by decision on 2026-12-11. They give
the game's name and version, the terminal size, the goal and the reply format. There are no
per-game guides, keybinding cheat sheets or parsed status lines. Each step adds:
- the screen;
- the model's own notes;
- which keys did nothing on this screen;
- any highlighted menu hotkeys.

Game adapters read the screen for scoring and for ending runs, but none of that reaches the
model. A test fails if any game gets its own instructions again.

The cost is that some games get harder. For example, ADOM moves with the number keys, and no
model is told that. Finding it out is part of what's measured.

## Seen in live runs

### Stuck on ADOM's title screen (`adom-1211-031014-27da`)

ADOM 3.3.3 shows its menu keys by drawing `P` and `C` in bright yellow inside
`--- Play the Game --- Credits ---`. The model got plain text, so the highlight was lost. The
list of coloured cells that might have carried it was filled up by the decorative border.
The old ADOM guide also said to press `g`, which does nothing in 3.3.3. The model alternated
`g` and `<ENTER>` until its 15 steps ran out.

Two generic fixes followed:
- **`MENU HOTKEYS: P = Play the Game, C = Credits`** is added whenever letters inside words are
  highlighted. Across 911 gameplay screens, no map or status text was mistaken for a hotkey.
- **Keys that did nothing** on a screen are named on the next step, with a prompt to try
  something else.

### Lost in an ADOM cave (`adom-1211-180758-829e`, DeepSeek V4.1 Flash, thinking on)

**Before the cave, the run was going well.** The model found the village, reached level 6 and
won several fights.

**In the cave, it got lost.** At step 660 it went into a random cave (`UCa`), and spent the
next 120+ steps walking back and forth looking for stairs down:
- It kept away from a monster across the water to the west, where the unexplored part of the
  map was.
- It hunted for stairs up that weren't where it arrived.
- It twice turned down the game's prompt to leave the area.

**Being lost made every step slow.** When unsure, the model thought for 13,000–23,000
characters before each move, probably hitting its thinking limit. That took 25–40 seconds. In
the cave the median step was 8.9 seconds, against under 3 seconds earlier in the run.

**Two causes:**

1. **A notation bug invented items.** This is a harness bug, and it misleads every model in
   every game.
   - Besides the screen, each step lists coloured cells in the form `brown* '@'@(76,10)`,
     where `*` means bold.
   - The model read that as "a brown `*` item at (76,10)". On ADOM's map `*` really is a
     symbol, for rocks and cave entrances, so the misreading was believable. The cell was
     the model's own `@`.
   - Steps 767–769 went to picking up this phantom item and wondering whether the missing
     stairs were under it. The same misreading appears at step 430.
   - The format is built in `PtyTerminal` in
     [`roguebench/pty_term.py`](../roguebench/pty_term.py): `color_hints.append(f"{color}
     '{ch}'@{coord_str}")`, where `color` already ends in `*` when bold.
   - The fix is to write it unambiguously, for example `bright brown '@' at (76,10)`.
     **Not yet fixed.**
2. **It forgets its own conclusions.** This is mostly the model's own weakness, which the
   benchmark should show.
   - Each step, the model sees the screen, its notes, and a one-line summary of each earlier
     move. The reasoning behind each move (about 6,000 tokens) is thrown away, so whatever it
     worked out has to be worked out again.
   - In the 123 steps after entering the cave, it debated whether the blue `=` tiles were
     water in 40 steps, and where the stairs up were in 25.
   - At step 769 it worked out that `UCa` is an "unremarkable cave", not the Caverns of Chaos.
     Four steps later it was calling it the Caverns of Chaos again.
   - It never used the game's look command to settle a question.

**Two generic changes were proposed, not made:**
- **A progress counter:** the number of steps since the last new depth, character level or
  area. It gives no advice, only what a human player would remember.
- **A lower thinking limit,** so a confused step can't take 40 seconds. A thought cut short
  sometimes needs an extra call to recover.

Either one would make new runs incomparable with earlier ones.

**How the run ended.** A deploy stopped it at step 820, and it couldn't be resumed; see
[Operations](operations.md#restarts-and-resuming-runs).

### Ended by a model-server outage (`adom-1211-063421-c93f`)

A 956-step DeepSeek run ended in an error when llm-hub returned 502 Bad Gateway. At the time,
the runner gave up on the first failed call. Calls now retry for up to 5 minutes; see
[Providers](providers.md#retries). This run's token counts are the reference for
[Costs](costs.md).

### Blocked by Sonnet 5.5's safety classifier

With thinking off, Sonnet 5.5 refused every step, reading the reply's `"thought"` field as an
attempt to extract its reasoning. See [Providers](providers.md#anthropic).

## How far models got

All nine runs on 2026-12-11 were DeepSeek runs on ADOM, and none got below the first dungeon
level. The best reached character level 6. The longest recorded 1,880 turns, though ADOM's
adapter counts one per step when the turn counter isn't on screen. A typical human win takes
about 120,000 turns; see [Human baselines](human-baselines.md).
