# A meta-harness for ReAct agents

During a run, the agent chooses the next action. Between runs, the meta-harness tests whether a different schedule helps the agent complete the task.

A **schedule** assigns goals to one or more ReAct loops. It also controls how much action history each loop can use.

This case study covers six variations of one simulated inventory task. **The method still needs validation on a larger scale.**

## Two levels of control

The design draws on [bilevel optimisation](https://arxiv.org/abs/1705.06270). The controller evaluates a schedule by running the agent under that schedule and checking the outcome.

| Level | Decision | How the software checks it |
| --- | --- | --- |
| Inner loop | Qwen selects an action under a fixed schedule. | The kernel checks permission, executes the action and reads the inventory again to verify the result. |
| Outer loop | The controller selects a schedule for later runs. | It compares the current and proposed schedules on fresh copies of the same cases. |

The controller compares observed runs. It does not solve for the best possible sequence of actions under each schedule.

**Both loops in a split operate at the inner level.** They execute the task in sequence. The outer loop decides whether to keep the split.

## How this relates to OaK

Zhang et al. introduce *Ontology as a Kernel* (OaK) in [*Toward Effective and Reliable LLM Agents via Dynamic Ontology*, Section 3](https://arxiv.org/html/2608.22974v1#S3). OaK uses task feedback to refine a schema and the functions that operate on a graph of observed facts.

This prototype also separates the schema, the observed facts and the operations on those facts. The schema defines `stock` as a property of an `Item`. The kernel reads its value from the inventory. It uses that value to exclude actions that would raise stock above one unit.

The [inventory schema, tools and checks](warehouse.json) stayed fixed. The meta-harness could change only the schedule. The [primitive reference](PRIMITIVES.md) explains the 28 kernel operations and the five permitted schedule edits.

## Why the second action never ran

In [training case 411](case-411.json), the agent had to restock two items. One was in ambient storage and one was in cold storage. Each needed one unit. The other six items had to stay unchanged.

The test software imposed a **512-byte limit** on each JSON observation. The observation included the task, current goals, remaining turns, action history and available choices. The software checked its size before calling Qwen.

After the first update, only one permitted action remained. The next observation included the first action and its result. At 573 bytes, it exceeded the limit by 61 bytes. The software stopped before Qwen could select the remaining action.

### The proposed change

A Gemini call identified the same stop condition in two training runs. A separate Gemini call proposed this edit to the first loop, numbered `0`.

```json
{"edits":[{"operator":0,"kind":"split","goals":["ambient"]}]}
```

The first loop took the `ambient` goal. The second took the remaining goal, `cold`. Each loop started with an empty action history. Both shared the same inventory and a total limit of four model turns and 12 tool calls.

The kernel used the verified inventory to build the second loop's list of choices. With one goal and no action history, the observation occupied 303 bytes.

### First comparison for case 411

| Measurement | One loop | Two sequential loops |
| --- | ---: | ---: |
| First observation | 475 bytes | 440 bytes |
| Second observation | 573 bytes | 303 bytes |
| Calls to Qwen | 1 | 2 |
| Tool calls, including reads | 5 | 8 |
| Verified stock updates | 1 of 2 | 2 of 2 |
| Qwen input and output tokens | 203 | 345 |

The largest observation fell from 573 to 440 bytes. The run used **142 more tokens** because Qwen made a second decision. The token counts exclude the two Gemini calls.

### Why the controller kept the split

The controller compared both schedules on two training cases and two development cases. It repeated each comparison in reverse order. That gave eight comparisons across four distinct cases.

The [acceptance rule](PRIMITIVES.md#how-the-controller-makes-a-decision) gives task completion priority over cost. The original schedule stopped after one update in all eight runs. The split completed both updates in all eight runs. The controller then locked the schedule before testing the two reserved cases.

## Limits of the evidence

- **Input limit.** The developers chose the limit after measuring the original observations. The test did not measure the capacity of Qwen's 8,192-token context window.
- **Task variation.** The cases changed item identifiers and row order. The software restricted the choices to the two requested items.
- **Cause.** The split changed both the goal text and the action history. The experiment did not isolate the effect of either change.

This repository contains the [task configuration](warehouse.json), [primitive reference](PRIMITIVES.md) and [selected records for case 411](case-411.json). The records identify the models and the original runs. The execution software and full run archive are separate.
