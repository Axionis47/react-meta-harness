# An ontology kernel as a service for ReAct agents

I asked an agent to restock two items in a simulated warehouse and leave the other six alone. One item was in ambient storage and the other was in cold storage.

**Should the agent handle both goals together or take them one at a time?**

I built a small experimental meta-harness to investigate whether execution feedback could help a controller improve the way a ReAct agent performs a task.

The **harness** runs a loop. The agent chooses an action, observes the result and decides what to do next. The **meta-harness** reviews the record of these steps and tests changes to the loop.

In the warehouse, the controller [reduced the number of choices](#when-the-task-already-worked) when both updates already worked. When a limit I set stopped the agent halfway, the controller [split the loop](#when-the-second-update-could-not-start). The agent finished both updates with one extra model call.

I also [tested the split in AppWorld](#a-separate-test-in-appworld). Both schedules completed every run. The split used fewer tokens.

## Where the ontology fits

I started this experiment after reading [Ontology as a Kernel (OaK)](https://arxiv.org/html/2608.22974v1#S3) and learning about bilevel optimisation. Zhang et al. use task feedback to refine a schema and the functions that operate on it. I built a local kernel service. My experiment was to change the ReAct schedule while keeping the [schema, tools and checks](warehouse.json) fixed.

| Part | Example from the warehouse |
| --- | --- |
| Ontology and observations | The schema defines an `Item` with a storage zone, a stock level and a flag for requested items. Reading the inventory tells the kernel that the requested cold item has zero units. |
| Kernel primitives | A primitive is one operation. `observe` reads the inventory. `execute` checks permission, calls the tool and reads the inventory again to verify the change. |
| Reusable functions | A goal check combines [query primitives](PRIMITIVES.md#queries-on-observed-data) to find out whether the requested cold item now has one unit in stock. |
| ReAct harness | Qwen sees the goals and permitted actions. It chooses an action by number. The harness uses the observed result to prepare the next step. |
| Outer controller | The `MetaHarness` class compares schedules between runs and saves the winner for later tasks. |

The kernel provides [28 primitives](PRIMITIVES.md). The controller can only edit a schedule of `ReAct` loops. It cannot write a new program from those 28 operations.

## Two decisions at different levels

I borrowed an idea from [bilevel optimisation](https://arxiv.org/pdf/1705.06270#page=2). The value of an outer decision depends on what happens at the inner level.

- **The inner loop runs the task.** Qwen chooses one permitted action at a time. The goal is one unit for each requested item. The kernel blocks a second unit. An independent check compares all eight items with the expected inventory.
- **The outer loop chooses a schedule between runs.** It uses the actions, verified changes, stop reason and cost from each run. Completing the task takes priority over reducing cost.

In formal bilevel optimisation, the inner decision must be optimal for the outer choice. I observed the actions Qwen took. I did not solve for the best sequence of actions or update the model weights.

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

The warehouse experiments tested `view`, `compact` and `split`. Only controlled software tests covered `guard` and `merge`. The stock limit applied even without `guard`.

## How the controller chooses a repair

Gemini suggested what to try. The controller decided what to keep.

1. The first Gemini call looks for a repeated problem or unnecessary cost. It must cite two training runs. It can use goal checks, choice counts, input sizes and stop reasons.
2. A separate Gemini call receives the diagnosis and the evidence. It can propose up to two edits to the same loop. Either call can decline to make a recommendation.
3. The controller constructs a new schedule for each valid proposal. It tests each one against `h`. It does not search every schedule in `H`.

I set the priorities in code. The controller compares **failed runs, denied actions, Qwen calls, tool calls and total observation bytes**, in that order. At the first difference, the lower count wins. A tie keeps the original.

An observation is the JSON input the runtime prepares for Qwen. I also measured Qwen's input and output tokens. Token counts do not affect the decision.

## When the task already worked

In the [first comparison](schedule-decisions.json), Qwen finished both updates. Gemini suggested it might be possible to save the second model call. The controller tried two changes to the same original loop.

| Schedule | Choices at each step | Total observation size | Qwen calls | Tool calls |
| --- | --- | ---: | ---: | ---: |
| Original `h` | 6 then 5 | 2,116 bytes | 2 | 8 |
| `h′` with `view` | 2 then 1 | 1,048 bytes | 2 | 8 |
| `h′` with `compact` | 6 then 5 | 2,116 bytes | 2 | 8 |

**The controller kept `view`.** Six items had room for more stock, but the order named only two. The kernel showed the actions it predicted would satisfy an outstanding goal. Once Qwen restocked one item, only the other choice remained.

Gemini's prediction about calls did not hold. Each update still took one call. Failures, denials and calls tied, so fewer bytes decided the comparison.

**The controller left out `compact`.** At the second step, the history already contained only the first action and its result. Keeping the last action removed nothing. The scores tied.

## When the second update could not start

I ran a separate experiment with the original schedule. I restricted the choices to the two requested items and set a **512-byte limit per observation**.

In both training runs, Qwen restocked the ambient item. The next observation included the first action and its result. It took 573 bytes. The runtime stopped before calling Qwen again.

The first Gemini call identified the repeated stop. The second proposed a split. The [first paired run](case-411.json) shows what happened.

| Measurement | `h` · Both goals together | `h′` · Ambient then cold |
| --- | ---: | ---: |
| First observation | 475 bytes | 440 bytes |
| Second observation | 573 bytes | 303 bytes |
| Calls to Qwen | 1 | 2 |
| Tool calls, including reads | 5 | 8 |
| Verified updates | 1 of 2 | 2 of 2 |
| Qwen input and output tokens | 203 | 345 |

**The controller kept `split`.** The first loop focused on ambient storage. Qwen still saw both choices. The second loop started with an empty action history, but the kernel already knew the ambient item was full. Only the cold item remained available.

Both observations fit. Completing the task took 142 more Qwen tokens and three more tool calls. The token counts exclude the Gemini calls.

### Did the split create a subagent?

No. Both loops ran in sequence at the inner level. They shared the same Qwen model, inventory and budget of four turns and 12 tool calls.

In [subagent delegation](https://code.claude.com/docs/en/sub-agents#chain-subagents), a parent can assign work to another agent and receive its result. Here the runtime simply advanced to the next stage of the schedule. I did not compare performance with subagents.

## How I checked for regressions

Each table above shows one example. The [selection rule](PRIMITIVES.md#how-the-controller-makes-a-decision) used two training cases and two development cases per experiment. The controller reset the inventory, matched the model and inputs, then ran both schedules in both orders.

A candidate had to pass every case. It also had to win on training and development cases separately, in both orders. Each win needed an improved run that used the edit. Missing, mismatched or unknown results blocked acceptance.

### Hypothetical regression

Suppose a change fixes the combined order but breaks an order for cold storage alone. These are illustrative tasks.

| Order | Original | Candidate |
| --- | --- | --- |
| Ambient item only | Pass | Pass |
| Cold item only | Pass | Fail |
| Both items | Fail | Pass |

Both schedules pass two orders. The controller would reject the candidate because the cold order failed. In the recorded `compact` comparison, all the orders passed but the scores tied.

These checks protect the cases I tested. A lower total cost can hide more work on one case. Restoring an earlier schedule cannot undo an action the agent already took.

## What happened on the reserved warehouse cases?

The controller locked the chosen schedule before opening two reserved cases per experiment. Each cell shows the original result followed by the result with the selected edit.

| [Recorded edit](schedule-decisions.json) | Passes during selection | Passes on reserved cases | Qwen tokens on reserved cases |
| --- | ---: | ---: | ---: |
| Smaller menu (`view`) | 8/8 to 8/8 | 2/2 to 2/2 | 1,584 to 864 |
| Two loops (`split`) | 0/8 to 8/8 | 0/2 to 2/2 | 406 to 690 |

The eight comparisons cover four distinct cases, each run in both orders. The reserved cases played no part in choosing the schedule.

## A separate test in AppWorld

Would the split still help without the 512-byte limit? I chose three [AppWorld](https://github.com/StonyBrookNLP/appworld) training tasks from the same family. Each was a different version of a phone alarm request.

**Each task had two goals.** I wrote a separate check for each one.

| Goal in my code | What must be true at the end? |
| --- | --- |
| `reschedule` | The named alarm has the new time. |
| `disable` | Every other alarm is off. |

My code read the request and the alarms, calculated the new time and listed the required updates. Qwen chose one update at a time. After each update, the kernel read the alarms again to check the result.

I fixed both schedules in advance. One loop handled both goals together. In the split, the first loop focused on the time change. The second focused on the other alarms. It started with the updated alarms and an empty action history.

I ran each pair twice, reversing the order. Each run started in a fresh world. I used the same local Qwen model and AppWorld's official evaluator. The [totals](appworld-pilot.json) exclude a separate setup pair.

| Schedule | Runs passed | Official checks passed | Qwen calls | Alarm updates | Qwen tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| One loop | 6/6 | 48/48 | 22 | 22 | 8,602 |
| Two loops | 6/6 | 48/48 | 22 | 22 | 6,922 |

**The split used 1,680 fewer tokens (19.5%).** In all six pairs, the agent made the same updates in the same order. Both stages took action in every split run. The completion rate stayed the same.

My controller needs at least two training cases and two separate development cases. Running the same three tasks twice still gives me only three distinct cases. I chose the split myself. Whether the outer loop can select a useful change on AppWorld remains open.

## What I took from this

If I had counted only passes, I would have missed the smaller menu. If I had counted only tokens, stopping halfway would have looked cheaper.

I think this was a reasonable first test, but it has limits.

- I chose the 512-byte limit after measuring the original observations. My software enforced it before sending the input to Qwen.
- The split changed the goal text and the action history together. I cannot tell how much each change helped.
- Each warehouse experiment used six variants of one simulated task. Item identifiers and row order varied. The AppWorld pilot used three variants of one task and no held-out cases. These results need validation on more tasks and at a larger scale.

The warehouse experiments called the meta-harness directly. This repository contains the [warehouse configuration](warehouse.json), [primitive reference](PRIMITIVES.md), [schedule decisions](schedule-decisions.json), [split example](case-411.json) and [AppWorld totals](appworld-pilot.json). The service implementation and full run archive are separate.
