# An ontology kernel as a service for ReAct agents

This is a small experiment I wanted to try after reading the [OaK paper](https://arxiv.org/html/2608.22974v1#S3) and learning about [bilevel optimisation](https://arxiv.org/abs/1705.06270).

I gave a ReAct agent two items to restock. Could an outer loop use earlier runs to improve the next one? What could it change if the agent already got both updates right?

In the first test, the outer loop reduced the number of choices the agent saw. Both updates still passed. In the second, I set an input limit that stopped the agent after one update. The outer loop split the task into two ReAct loops, and the agent finished both updates.

## What I built

My reference was *Ontology as a Kernel* (OaK). In [*Toward Effective and Reliable LLM Agents via Dynamic Ontology*, Section 3](https://arxiv.org/html/2608.22974v1#S3), Zhang et al. use task feedback to refine a schema and the functions that operate on observed facts.

I built a local kernel service. A client can list its primitives, run a training case or inspect a saved run. I kept the [inventory schema, tools and checks](warehouse.json) fixed and tested changes to the ReAct schedule.

A **primitive** is one operation the kernel provides to the host. The prototype has 28 primitives.

| Group | Example from the inventory task |
| --- | --- |
| [19 graph queries](PRIMITIVES.md#queries-on-observed-data) | The kernel combines `lookup`, `filter`, `compare`, `and` and `exists` to check whether the requested cold item has one unit in stock. |
| [9 operations that control a run](PRIMITIVES.md#operations-during-a-run) | `observe` reads the inventory. `execute` checks permission, calls the tool and reads the inventory again. `evaluate` checks the goals and the stock limit. |

## How the outer loop knows what to optimise

**I set the priorities in code.** The first priority was to get the inventory right. An independent check verified that each requested item had one unit in stock and the other six stayed unchanged.

I borrowed the idea of two levels of decisions from bilevel optimisation.

- **Inner loop.** During a run, Qwen chooses a permitted action by number. The kernel calls `shop:replenish` and checks the result with `shop:inventory`.
- **Outer loop.** Between runs, the controller, or meta-harness, tests changes to the schedule. The schedule assigns goals to each loop and can limit the choices and history Qwen sees.

One Gemini call looks for a recurring failure or avoidable work in two training runs. It sees goal checks, choice counts, input sizes and stop reasons. A second Gemini call proposes changes from [five edits I implemented](PRIMITIVES.md#changes-to-a-schedule).

The controller builds each proposed schedule and tests it against the original. It compares **failed runs, denied actions, Qwen calls, tool calls and total observation bytes**, in that order. At the first difference, the lower count wins. A tie keeps the original. Token counts do not affect the decision.

The [acceptance rule](PRIMITIVES.md#how-the-controller-makes-a-decision) requires the new schedule to pass every check and win on both training and development cases in both execution orders.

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

I wrote the edits and the rule for choosing between them. The outer loop used the recorded runs to propose, test and reuse a different schedule in each experiment. It did not create new kernel primitives.

I think this was a reasonable first test, but it wasn't perfect.

- I chose the 512-byte limit after measuring the original observations. The test did not measure Qwen's context window.
- The split changed the goal text and the action history together. I can't tell how much each change helped.
- Each experiment used six variations of one simulated task. The cases changed item identifiers and row order. This still needs validation on a larger scale and on different tasks.

The tests called the meta-harness directly. This repository contains the [task configuration](warehouse.json), [primitive reference](PRIMITIVES.md), [schedule decisions](schedule-decisions.json) and [case 411 records](case-411.json). I keep the service implementation and full run archive separately.
