# An ontology kernel as a service for ReAct agents

This is a small experiment I wanted to try after reading the [OaK paper](https://arxiv.org/html/2608.22974v1#S3) and learning about [bilevel optimisation](https://arxiv.org/abs/1705.06270).

I gave a ReAct agent two items to restock. Once the kernel had checked the first update, could the agent finish the job without seeing the first action again?

I split one ReAct loop into two, one for each item. The second loop used the updated inventory and started with an empty action history.

I think it was a reasonable first test, but it wasn't perfect. I changed both the goal text and the action history, so I can't tell how much each change helped.

## How the kernel service works

I used *Ontology as a Kernel* (OaK) as a design reference. In *Toward Effective and Reliable LLM Agents via Dynamic Ontology*, Zhang et al. use task feedback to refine a schema and the functions that operate on observed facts.

I built a local service that checks which actions an agent can take and verifies what each action changes. For the loop split, I kept the [inventory schema, tools and checks](warehouse.json) fixed.

The host sets the tools, permissions and limits. A client sends one JSON request per line to a local process. The client can list the primitives, run a training case or inspect a saved run.

A **primitive** is one operation that the kernel provides to the host. The prototype defines 28 primitives.

| Group | Example from the inventory task |
| --- | --- |
| [19 graph queries](PRIMITIVES.md#queries-on-observed-data) | The kernel combines `lookup`, `filter`, `compare`, `and` and `exists` to check whether the requested cold item has one unit in stock. |
| [9 operations that control a run](PRIMITIVES.md#operations-during-a-run) | `observe` reads the inventory. `execute` checks permission, calls the tool and reads the inventory again. `evaluate` checks the goals and the stock limit. |

Qwen selects an action by number from a list of permitted choices. The kernel calls `shop:replenish` to add one unit. It then calls `shop:inventory` to check the new stock level. The kernel excludes a second update to that item because it would exceed the one-unit limit.

## Two levels of control

A **schedule** assigns goals to ReAct loops and sets how much action history each loop can use. The **meta-harness** is the controller that tests changes to this schedule between runs. Of the [five available edits](PRIMITIVES.md#changes-to-a-schedule), I tested only `split`.

I borrowed the idea of two levels of decisions from bilevel optimisation. The controller scores a schedule by running the agent under that schedule. It does not solve for an optimal sequence of actions.

| Level | Decision | How the software checks it |
| --- | --- | --- |
| Inner level | Qwen selects an action under a fixed schedule. | The kernel checks the observed change against the predicted change. |
| Outer level | The controller selects a schedule for later runs. | It compares the current and proposed schedules on fresh copies of the same cases. |

## How the split differs from spawning subagents

**Both ReAct loops run at the inner level.** The controller sets the schedule before the run starts. When the first loop meets its goal, the runtime starts the second loop with an empty action history. The model, verified inventory and remaining budget carry over.

**The difference is delegation.** In [Claude Code's subagent workflow](https://code.claude.com/docs/en/sub-agents#chain-subagents), for example, a parent assigns work to a separate agent and receives its result. Subagents can also run in sequence. In my test, the runtime created no child agent. I did not compare performance with subagents.

## Why one loop stopped in case 411

In [training case 411](case-411.json), the agent had to restock two items. One was in ambient storage and one was in cold storage. Each needed one unit. The other six items had to stay unchanged.

The test software imposed a **512-byte limit** on each JSON observation. The observation included the task, current goals, remaining turns, action history and available choices. The software checked its size before calling Qwen.

After the first update, only one permitted action remained. The next observation included the first action and its result. At 573 bytes, it exceeded the limit by 61 bytes. The software stopped before Qwen could select the remaining action.

### The proposed change

A Gemini call identified the same stop condition in two training runs. A separate Gemini call proposed this edit to the first loop, numbered `0`.

```json
{"edits":[{"operator":0,"kind":"split","goals":["ambient"]}]}
```

The edit assigned `ambient` to the first loop and `cold` to the second. The total budget stayed at four model turns and 12 tool calls for the entire run.

The kernel had already verified that the ambient item had one unit in stock. It offered only the cold item to Qwen. With one goal and no prior action history, the second observation occupied 303 bytes. Qwen could now select the remaining action.

### First comparison for case 411

| Measurement | One loop | Two sequential loops |
| --- | ---: | ---: |
| First observation | 475 bytes | 440 bytes |
| Second observation | 573 bytes | 303 bytes |
| Calls to Qwen | 1 | 2 |
| Tool calls, including reads | 5 | 8 |
| Verified stock updates | 1 of 2 | 2 of 2 |
| Qwen input and output tokens | 203 | 345 |

The split kept both observations under the limit. The two-loop run used **142 more tokens and three more tool calls**. The token counts exclude the two Gemini calls.

### Why the controller kept the split

The controller compared both schedules on two training cases and two development cases. It repeated each comparison in reverse order. That gave eight comparisons across four distinct cases.

The [acceptance rule](PRIMITIVES.md#how-the-controller-makes-a-decision) gives task completion priority over cost. The original schedule stopped after one update in all eight runs. The split completed both updates in all eight runs. The controller then locked the schedule before testing the two reserved cases.

## Limits of the evidence

I tested six variants of one simulated inventory task. The split still needs validation on a larger scale and on different tasks.

- **Input limit.** I chose the 512-byte limit after measuring the original observations. The test did not measure the capacity of Qwen's 8,192-token context window.
- **Task variation.** The cases changed item identifiers and row order. The software restricted the choices to the two requested items.
- **Service interface.** The test called the meta-harness directly. It did not measure the local service interface.

## Repository contents

This repository contains the [task configuration](warehouse.json), [primitive reference](PRIMITIVES.md) and [selected records for case 411](case-411.json). The records identify the models and the original runs. I keep the service implementation and full run archive separately.
