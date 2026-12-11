# Where ADOM decisions went

On 2026-12-11, the nine hosted ADOM runs recorded **2,637 agent decisions and zero deaths**.
Eight characters finished alive with full HP. One run stayed on the title screen.
Five runs were stopped, three exhausted their decision budgets and one ended on a provider
error. None started a second life. These are exploratory runs with different harness builds,
budgets and model settings.

## The most expensive stall

In `adom-1211-180758-829e` the level-six character entered `UCa` at step 660. The last XP gain
was at 669. The character was still in the cave at step 820 with 68/68 HP. **Those 161 cave
decisions consumed 51% of the run's recorded model latency** (33.9 minutes). Median latency
rose from 1.8 seconds before entry to 9.2 seconds inside.

The agent kept moving. The final 151 decisions produced 132 distinct screen hashes. It
declined the exit at steps 776 and 779. The game reported a wall on 29 cave frames, 25
following batches of four or more movement digits. A batch has just one recorded result,
so we cannot tell how many moves succeeded before a collision. Today's locked trials cap
actions at three keys. The [earlier investigation](agent-behaviour.md#seen-in-live-runs)
also found a misleading colour annotation, since corrected.

Five hosted runs entered `UCa`. All five ended there, accounting for 699 decisions.
Across three of them the game offered to leave eight times. Every next response began
with `N` or `n`. Declining an exit can be reasonable. The concern is repeated refusals
combined with little evidence of a new route. In `adom-1211-172524-431b`, for example,
XP stayed at 16 from step 48 through 250 and the game reported 30 wall collisions in the cave.
XP alone cannot measure exploration.

## Alternating screens evade the warning

The runner tracks consecutive identical screens. A change clears the list of ineffective
keys. Opening a menu and closing it repeatedly makes the screen change every time.

| Hosted run | Steps | Evidence |
|---|---|---|
| `adom-1211-052950-5264` | 1–110 | All 37 single Down actions brought up the character menu. All 17 single Left actions produced a message about having nothing to drink. This predates the [cursor-key fix](https://github.com/v-e-r-n-e/roguebench/commit/22ff23fd45c803fbad9a0f1462952205617818c9). Later traces show arrows moving normally. |
| `adom-1211-052950-5264` | 184–334 | Two hashes account for 134 of 151 decisions, 68 on Examine and 66 on its underlying map. The map showed `@` at the same coordinate on all 147 frames where it was visible. XP stayed at 18. |
| `adom-1211-063421-c93f` | 575–600 | The same shopkeeper confirmation and map alternated for 13 complete cycles. Across the run the prompt appeared 25 times and received 25 declines. The agent eventually moved on. |
| `adom-1211-062318-ff89` | 52–64 | Five exit prompts received five declines, three bundled with another movement key. |

Across all nine runs, **280 decisions returned to the screen from two decisions earlier
after an intervening change**. The Examine run alone contributed 148. These counts include
overlapping returns and legitimate actions such as checking inventory. They are useful for
finding passages to review. They should carry no score penalty.

## Why the local pilot scored 5/100

The separate 300-decision text pilot `adom-1211-150516-98dbb158fcc5` spent steps 32–300 in
the goblin camp. It produced 292 distinct screen hashes across the run and only one
two-step return. **79 decisions (26%) sent Space after a visible `(more)`**, including
71 following screens mentioning goblins. Those 79 requests accounted for 30% of model
latency. The character gained levels at steps 143 and 260, reaching 549 XP and ending
alive at 14/37 HP. The camp has no numbered depth, so the two level gains earned all five
points under [milestone scoring](../README.md). Combat and reading messages consumed a
large share of the budget even while the character was making progress.

## How to check the diagnosis

Read each run's `/api/runs/{id}/trace` in offset order, or use the local `trace.jsonl`.
Keep only frames with `source == "agent"` to exclude startup and resume snapshots. Each
frame shows the result of its keys, so pair a prompt with the **following** decision.
Count two-step returns separately for each run using the recorded hashes.

```python
hashes = [f["screen"]["hash"] for f in frames if f["source"] == "agent"]
returns = sum(a == c and a != b for a, b, c in zip(hashes, hashes[1:], hashes[2:]))
```

The historical hosted hashes cover text and cursor position. The current harness also
includes styling and cursor-key mode. Neither hash captures hidden game state. Latency
shares use the sum of frame `latency_ms` and exclude time between decisions.

For the next experiment, log repeated short cycles alongside prompt counts and time since
the last new area or level. Review navigation separately from combat. Test a compact
reminder about repeated actions against an unchanged control under distinct protocols.
Keep automatic input and game-specific hints out of the baseline. The short image pilot
and [resolution test](costs.md) measured cost and readability. They cannot establish
whether image-only play resolves these stalls.
