# An ontology kernel as a service for ReAct agents

We built a local service that checks which actions a ReAct agent can take and verifies what each action changes.

**Our design reference is Ontology as a Kernel (OaK).** In [*Toward Effective and Reliable LLM Agents via Dynamic Ontology*, Section 3](https://arxiv.org/html/2608.22974v1#S3), Zhang et al. use task feedback to refine a schema and the functions that operate on observed facts.

**The ReAct loop split is our experiment.** We kept the [inventory schema, tools and checks](warehouse.json) fixed. We tested whether two sequential loops could complete a task under a 512-byte limit per observation. The loops shared verified inventory data and kept separate action histories.

We tested six variants of one simulated inventory task. The split still needs validation on a larger scale.

## How the kernel service works

The host sets the tools, permissions and limits. A client sends one JSON request per line to a local process. The client can list the primitives, run a training case or inspect a saved run.

A **primitive** is one operation that the kernel provides to the host. Our prototype defines 28 primitives.

| Group | Example from the inventory task |
| --- | --- |
| [19 graph queries](PRIMITIVES.md#queries-on-observed-data) | The kernel combines `lookup`, `filter`, `compare`, `and` and `exists` to check whether the requested cold item has one unit in stock. |
| [9 operations that control a run](PRIMITIVES.md#operations-during-a-run) | `observe` reads the inventory. `execute` checks permission, calls the tool and reads the inventory again. `evaluate` checks the goals and the stock limit. |

Qwen selects an action by number from a list of permitted choices. The kernel calls `shop:replenish` to add one unit. It then calls `shop:inventory` to check the new stock level. The kernel excludes a second update to that item because it would exceed the one-unit limit.

## Two levels of control

A **schedule** assigns goals to ReAct loops and sets how much action history each loop can use. Between runs, the **meta-harness** can test [five types of schedule edits](PRIMITIVES.md#changes-to-a-schedule). This experiment used only `split`.

The design draws on [bilevel optimisation](https://arxiv.org/abs/1705.06270).

| Level | Decision | How the software checks it |
| --- | --- | --- |
| Inner loop | Qwen selects an action under a fixed schedule. | The kernel checks permission, executes the action and reads the inventory again to verify the result. |
| Outer loop | The controller selects a schedule for later runs. | It compares the current and proposed schedules on fresh copies of the same cases. |

The controller compares observed runs. It does not solve for the best possible sequence of actions under each schedule.

**Both loops in a split operate at the inner level.** They execute the task in sequence. The outer loop decides whether to keep the split.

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

## Repository contents

This repository contains the [task configuration](warehouse.json), [primitive reference](PRIMITIVES.md) and [selected records for case 411](case-411.json). The records identify the models and the original runs. We keep the service implementation and full run archive separately.
