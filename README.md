# An ontology kernel as a service for ReAct agents

I gave an agent a simple job in a simulated warehouse. Restock two items, one in ambient storage and one in cold storage. Leave the other six alone. Should the agent handle both goals together or take them one at a time?

I built a small experimental meta-harness to investigate whether execution feedback could help a controller improve the way a ReAct agent performs a task.

When the agent already got both updates right, the controller found a way to show it fewer choices. When an input limit stopped the agent halfway, the controller split the task into two loops. The agent finished both updates, but needed an extra model call.

## Where the ontology fits

My design reference was [Ontology as a Kernel (OaK)](https://arxiv.org/html/2608.22974v1#S3). Zhang et al. use task feedback to refine a schema and the functions that operate on it. I built a local kernel service and kept the [schema, tools and checks](warehouse.json) fixed. My experiment was to change the ReAct schedule.

| Part | Example from the warehouse |
| --- | --- |
| Ontology and observations | The schema defines an `Item` with a storage zone, a stock level and a flag for requested items. Reading the inventory tells the kernel that the requested cold item has zero units. |
| Kernel primitives | A primitive is one operation. `observe` reads the inventory. `execute` checks permission, calls the tool and reads the inventory again to verify the change. |
| Reusable functions | A goal check combines [query primitives](PRIMITIVES.md#queries-on-observed-data) to find out whether the requested cold item now has one unit in stock. |
| ReAct harness | Qwen sees the goals and permitted actions. It chooses an action by number. The harness uses the observed result to prepare the next step. |
| Outer controller | The `MetaHarness` class compares schedules between runs and saves the winner for later tasks. |

The kernel provides [28 primitives](PRIMITIVES.md). The controller builds schedules from one configurable component, the `ReAct` loop.

## Two decisions at different levels

I borrowed an idea from [bilevel optimisation](https://arxiv.org/pdf/1705.06270#page=2). The value of an outer decision depends on what happens at the inner level.

- **Inner decision.** With the schedule fixed, which item should Qwen restock next? The goal is one unit for each requested item. The kernel blocks a second unit. An independent check compares all eight items with the expected inventory.
- **Outer decision.** Which schedule should the agent use next time? The controller compares how much each run completed, where it stopped and what it cost.

Formal bilevel optimisation requires an optimal response to the outer choice. I measured the actions Qwen actually took. I did not solve for the best sequence of actions or update the model weights.

## What the controller can change

For a fixed task and runtime, **`H` is the class of valid schedules**. Each schedule `h` in `H` is an ordered tuple of `ReAct` objects in Python. Each loop needs a goal, and each goal must appear exactly once. Two goals allow one loop or two.

**`h′ = e(h)`** means that an edit `e` turns the current schedule `h` into a candidate `h′`. Here is the [recorded split](case-411.json).

| Symbol | Meaning in this run |
| --- | --- |
| `h` | One loop handles both the ambient and cold goals. |
| `e` | Apply `split` to the loop. Assign the ambient goal to the first stage. |
| `h′` | Run the ambient stage, then the cold stage. Each starts with an empty action history. |

I defined five edits. For each comparison I kept the task (`Job`), runtime rules (`Kernel`) and checks (`EvalSuite`) fixed.

| Edit | Field on `ReAct` | Effect |
| --- | --- | --- |
| `split` | `goals` | Divide the goals between two consecutive loops. |
| `merge` | `goals` | Combine two neighbouring loops. |
| `view` | `advance` | Prefer actions that would satisfy a named goal. Show all permitted actions if none qualify. |
| `compact` | `history` | Keep only the last action and its result. |
| `guard` | `preserve` | Block actions that would undo a named goal once it passes. |

The warehouse experiments tested `view`, `compact` and `split`. Only controlled software tests covered `guard` and `merge`.

## How the controller chooses a repair

One Gemini call reviews two training runs. It looks for recurring problems in the goal checks, choice counts, input sizes and stop reasons. A second Gemini call can propose up to two edits or abstain. I defined the options. Gemini chose which changes to try.

The controller tests each proposed edit separately against `h`. It does not search every schedule in `H`.

I set the priorities in code. The controller compares **failed runs, denied actions, Qwen calls, tool calls and total observation bytes**, in that order. At the first difference, the lower count wins. A tie keeps the original. An observation is the JSON input the runtime prepares for Qwen. Token counts do not affect the decision.

## What could improve when the task already passed?

In [case 101](schedule-decisions.json), the agent finished both updates. Gemini suggested that the second model call might be unnecessary. The controller tested two proposals separately.

| Schedule | Choices at each step | Total observation size | Qwen calls | Tool calls |
| --- | --- | ---: | ---: | ---: |
| Original | 6 then 5 | 2,116 bytes | 2 | 8 |
| `view` | 2 then 1 | 1,048 bytes | 2 | 8 |
| `compact` | 6 then 5 | 2,116 bytes | 2 | 8 |

**The controller kept `view`.** The kernel showed only actions it predicted would satisfy an unmet goal. All three schedules still needed two Qwen calls. Failures, denials and call counts tied, so the smaller observations decided the comparison.

**The controller dropped `compact`.** This edit keeps only the last action and its result. At the second step, the history already contained just one action. There was nothing to remove.

## What changed when the task failed?

I started again with the original schedule. This time I restricted the choices to the two requested items and limited each JSON observation to **512 bytes**.

In [case 411](case-411.json), Qwen restocked the ambient item. The next observation included the first action and its result. At 573 bytes, it exceeded the limit by 61 bytes. The runtime stopped before Qwen could choose the cold item.

Gemini identified the same stop in cases 411 and 412. The second Gemini call proposed this edit.

```json
{"edits":[{"operator":0,"kind":"split","goals":["ambient"]}]}
```

The controller applied `split` to loop 0. It assigned the ambient goal to the first loop and the remaining cold goal to the second. The second loop used the verified inventory and started with an empty action history.

| First comparison for case 411 | One loop | Two sequential loops |
| --- | ---: | ---: |
| First observation | 475 bytes | 440 bytes |
| Second observation | 573 bytes | 303 bytes |
| Calls to Qwen | 1 | 2 |
| Tool calls, including reads | 5 | 8 |
| Verified stock updates | 1 of 2 | 2 of 2 |
| Qwen input and output tokens | 203 | 345 |

**Finishing the task came first.** The controller kept the split even though this run used 142 more tokens and three more tool calls. The token counts exclude the Gemini calls.

### How the split differs from spawning subagents

Both ReAct loops ran at the inner level. The runtime followed a schedule set before the run. The loops shared the same Qwen model, inventory and budget of four turns and 12 tool calls.

In [Claude Code's subagent workflow](https://code.claude.com/docs/en/sub-agents#chain-subagents), for example, a parent delegates work to a separate agent and receives its result. Subagents can also run in sequence. My test created no child agent and did not compare subagent performance.

## Did the changes work on later cases?

Each experiment used two training cases and two development cases. Running each comparison in both orders gave eight comparisons across four cases. The controller locked the selected schedule before testing two reserved cases.

Each entry shows the original result followed by the result with the selected schedule.

| [Selected edit](schedule-decisions.json) | Passes during selection | Passes on reserved cases | Qwen tokens on reserved cases |
| --- | ---: | ---: | ---: |
| `view` (cases 305 and 306 reserved) | 8/8 to 8/8 | 2/2 to 2/2 | 1,584 to 864 |
| `split` (cases 611 and 612 reserved) | 0/8 to 8/8 | 0/2 to 2/2 | 406 to 690 |

## What I took from this

If I had counted only passes, I would have missed the smaller menu in case 101. If I had counted only tokens, stopping halfway through case 411 would have looked cheaper. **The order of the checks mattered.**

The outer loop used the recorded runs to propose, test and reuse a different schedule in each experiment. It did not create new kernel primitives.

I think this was a reasonable first test, but it wasn't perfect.

- I chose the 512-byte limit after measuring the original observations. The test did not measure Qwen's context window.
- The split changed the goal text and the action history together. I can't tell how much each change helped.
- Each experiment used six variations of one simulated task. The cases changed item identifiers and row order. This still needs validation on a larger scale and on different tasks.

The tests called the meta-harness directly. This repository contains the [task configuration](warehouse.json), [primitive reference](PRIMITIVES.md), [schedule decisions](schedule-decisions.json) and [case 411 records](case-411.json). I keep the service implementation and full run archive separately.
