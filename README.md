# Can a controller improve a ReAct loop?

I kept going through agent traces by hand to work out what to change. A trace shows the choices an agent saw, the action it took and what happened next. Could I automate part of that review?

After reading [Ontology as a Kernel (OaK)](https://arxiv.org/html/2608.22974v1#S3) and learning about [bilevel optimisation](https://arxiv.org/pdf/1705.06270#page=2), I built a small controller. It uses traces from earlier runs to test changes to the *harness*, the software around the agent.

For me, the simplest primitive worth testing was the **ReAct loop**. The agent observes the current state, chooses an action and checks the result. In my warehouse simulation, it had to restock two items and leave the other six alone. Why was I showing it all eight?

The controller [kept a smaller menu](#experiment-1-which-items-should-qwen-see) that saved input tokens. In a separate test, [splitting the loop](#experiment-2-can-a-split-help-the-agent-finish) let the agent finish under a size limit I set. It took one extra model call.

[Try the offline demo](#try-the-loop-locally) · [See the five edits](#what-the-controller-could-change) · [Read the AppWorld pilot](#a-separate-check-in-appworld)

## Why I chose a smaller model

I built this on my own with limited compute and a small budget for model calls. Running [Qwen3 8B](config/models.toml) locally let me repeat each trial. I used Gemini only to review runs and suggest changes between trials.

I thought a smaller model might make mistakes that a better harness could help it avoid. A more capable model might already get every order right.

As it turned out, Qwen completed both orders I set aside for the first experiment under all four configurations. That left no room to improve the pass rate. I didn't compare model sizes.

## Start with one loop

> Put one unit of the requested item in ambient storage and one unit of the requested item in cold storage. Leave everything else unchanged.

The harness reads stock with `shop:inventory`. Its only write tool, `shop:replenish(sku)`, adds one unit to one item. The eight choices are eight possible arguments to the same tool.

I wrote the [stock rule](warehouse.json) and defined what each write does. The [kernel](kernel/runtime.py#L159-L225) tries each write on a copy of the inventory. If the stock would exceed one unit, the kernel blocks the write. The [ReAct loop](kernel/react.py#L39-L74) uses these predictions to build the menu that Qwen sees.

Qwen picks a number from the menu. The kernel checks the current stock and permissions again, makes the permitted change and reads back the result. An [independent final check](examples/warehouse.py#L51-L57) compares all eight items with the expected inventory. That catches a change to an item the customer never ordered.

## Where the ontology fits

Zhang et al. use feedback in OaK to refine an ontology and the functions that use it. I built a local **kernel service** and kept those parts fixed. Changing the ReAct schedule was my experiment.

| Part | Example from this project |
| --- | --- |
| Ontology and observations | The [schema](warehouse.json) defines an `Item` with a zone, stock level and request flag. A fresh read shows that the requested cold item has zero units. |
| Kernel primitives | `observe` reads stock. `execute` checks permission, calls the tool and verifies the change. |
| Reusable functions | A [goal check](PRIMITIVES.md#queries-on-observed-data) combines queries to ask whether the requested cold item now has one unit. |
| ReAct harness | A schedule groups goals into one or more loops. It controls which choices and past actions Qwen sees at each step. |
| Meta-harness | The [Python controller](repair_runtime/metaharness.py) tests changes to the schedule and saves the one it selects for later runs. |

## What the inner and outer loops decide

**Inner loop.** Qwen chooses an action at each step. The schedule stays fixed for the whole order.

**Outer loop.** When I [requested a review](examples/operator-batch.jsonl#L2-L7), the controller sent Gemini the schedule and [summaries of two training runs](repair_runtime/metaharness.py#L30-L69). Gemini could see which goals passed before and after each action, how many choices could satisfy each goal, input sizes, call counts and why each run stopped.

1. The first Gemini call looked for a repeated problem or cost, even in successful runs. It had to cite both runs.
2. A second Gemini call received that diagnosis and the same evidence. It could propose up to two edits. Either call could abstain.
3. The Python controller tested each proposal separately against the original schedule. I wrote the rules that decided which change to keep.

This is where the analogy with bilevel optimisation stops. I measured what Qwen did. I didn't solve for an optimal action sequence or change the model weights.

### What the controller could change

The kernel provides [28 primitives](PRIMITIVES.md). I gave the outer loop [five ways to edit a schedule](repair_runtime/metaharness.py#L73-L115). The task, tools, permissions, checks and budgets stayed fixed.

| Edit | What changes | Where I tested it |
| --- | --- | --- |
| `view` | Show actions predicted to complete a named goal. If none qualify, show all permitted actions. | Warehouse |
| `compact` | Keep only the last action and its result in the history. | Warehouse |
| `split` | Divide the goals between two consecutive loops. Each starts with an empty history. | Warehouse |
| `merge` | Combine two adjacent loops and their goals. | Software tests only |
| `guard` | Block an action that would undo a goal marked for protection. | Software tests only |

<details>
<summary>Schedule notation and Python classes</summary>

`H` is the set of valid schedules. A schedule `h` is a tuple of `ReAct` objects. Each loop needs a goal and each goal must appear exactly once. An edit `e` produces a candidate `h′ = e(h)`. For example, `split` assigns the goals to separate loops.

```python
# h, one loop
(ReAct(("ambient", "cold")),)

# h′, two loops in sequence
(ReAct(("ambient",)), ReAct(("cold",)))
```

On [`ReAct`](kernel/react.py#L32-L37), `view` sets `advance`, `compact` sets `history` and `guard` sets `preserve`. Both `split` and `merge` regroup `goals`. The `MetaHarness` controller keeps the task (`Job`), runtime rules (`Kernel`) and checks (`EvalSuite`) fixed.

</details>

### How I checked for regressions

For each edit, the controller [compared the original and proposed schedules](repair_runtime/metaharness.py#L388-L424) on two training orders and two separate development orders. It reset the inventory before each run and repeated each pair in reverse order. That gave **eight pairs from four distinct orders**.

I programmed the controller to compare **failed runs, denied actions, Qwen calls, tool calls and observation bytes**, in that order. At the first difference, the lower total wins. Bytes measure the JSON prepared for Qwen. I recorded tokens separately.

The [acceptance rule](repair_runtime/metaharness.py#L231-L266) requires all three conditions.

1. The proposed schedule must pass every case and every final check.
2. It must beat the original on the training group and on the development group, each in both execution orders.
3. Each of those four wins must include at least one improved run that actually used the edit.

A tie keeps the original. The [comparison is inconclusive](tests/test_operators.py#L214-L230) if a pair is missing, the inputs or models differ, or an outcome is unknown. The original stays in use.

**Hypothetical regression.** Suppose an edit fixes a two-item order but breaks an order for cold storage alone. The first condition rules it out even if the total number of passes stays the same. This protection covers only the cases I tested. Restoring a schedule cannot undo a completed write.

## Experiment 1. Which items should Qwen see?

### One order, two proposals

In the [first recorded order](schedule-decisions.json), two items were already full. The stock rule left six choices. After the first write, five remained. The menu got shorter, but the next observation grew from 1,009 to 1,107 bytes because it included the previous action and its result.

Gemini suggested that Qwen could finish in one call. It proposed two edits. The controller tried each on the same order.

| Schedule | Choices per step | Qwen calls | Observation bytes in total |
| --- | --- | ---: | ---: |
| Original stock check | 6 then 5 | 2 | 2,116 |
| Add the goal filter (`view`) | 2 then 1 | 2 | 1,048 |
| Keep the last action (`compact`) | 6 then 5 | 2 | 2,116 |

**The controller kept `view`.** The filter hid four permitted writes to items outside the order. Qwen saw both requested items, then just the one still empty.

Across all eight pairs, both schedules passed every run with zero denials, 16 Qwen calls and 64 tool calls each. The last measure decided the result. Observation bytes fell from 16,928 to 8,384.

**The controller dropped `compact`.** The second step already had exactly one action in its history. Keeping the last action removed nothing. The scores tied.

### Two orders reserved for evaluation

The controller locked its choice before I tested four configurations on two more orders. The [Qwen token counts](token-counts.json) cover both orders.

| Configuration | Choices | Input | Output | Total | Passed |
| --- | --- | ---: | ---: | ---: | ---: |
| Show all items, check before execution | 8 then 8 | 2,006 | 28 | 2,034 | 2/2 |
| Hide items at the stock limit | 6 then 5 | 1,556 | 28 | 1,584 | 2/2 |
| Add the selected `view` | 2 then 1 | 836 | 28 | 864 | 2/2 |
| Add a split I specified | 1 then 1 | 572 | 28 | 600 | 2/2 |

The controller started with the stock filter and added `view`. **That change saved 720 input tokens.** Every configuration used four Qwen calls and 16 tool calls.

I added the split in the last row myself. It gave the lowest token count and exposed a weakness in my test. With one action left at each step, how much was I asking the model to decide?

## Experiment 2. Can a split help the agent finish?

I started a [separate experiment](examples/context_pressure.py) with one loop and only the two requested items. After measuring the inputs, I set a limit of **512 bytes per observation** in my code.

In both training runs, Qwen restocked the ambient item. The next input included that action and its result. At 573 bytes, it exceeded my limit. The runtime stopped before calling Qwen again.

The first Gemini call identified the repeated stop. The second proposed a split. This time the controller tested and accepted the split.

| [One recorded pair](case-411.json) | One loop | Two loops |
| --- | ---: | ---: |
| First observation | 475 bytes | 440 bytes |
| Second observation | 573 bytes | 303 bytes |
| Verified updates | 1 of 2 | 2 of 2 |
| Qwen calls | 1 | 2 |
| Tool calls | 5 | 8 |
| Qwen tokens | 203 | 345 |

The first loop focused on ambient storage but still offered both actions. The cold storage loop started with an empty action history and the updated inventory. That kept the second observation within the limit.

**Did the split create a subagent?** No. Both stages ran in sequence inside the inner loop. They shared one model and a budget of four turns and 12 tool calls. In [subagent delegation](https://code.claude.com/docs/en/sub-agents#chain-subagents), a parent assigns work to another agent and receives a result.

Across the [eight pairs](schedule-decisions.json), the original passed zero runs and the split passed all eight. On the two reserved orders, the original again passed neither and the split passed both. Qwen usage on those two orders rose from 406 to 690 tokens.

## A separate check in AppWorld

For the [alarm pilot](examples/appworld_alarm_pilot.py), I chose three [AppWorld](https://github.com/StonyBrookNLP/appworld) training variants of one phone task. Each had two goals. The agent had to move the named alarm to a new time (`reschedule`) and turn off all other alarms (`disable`).

My code calculated the time and listed the required updates. Qwen chose their order. I compared one loop with two stages, first `reschedule`, then `disable`. I ran each pair in both orders, using fresh worlds and AppWorld's official evaluator. I removed the 512-byte limit.

| Schedule | Runs passed | Official checks | Qwen calls | Input tokens | Output tokens | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| One loop | 6/6 | 48/48 | 22 | 8,448 | 154 | 8,602 |
| Two loops | 6/6 | 48/48 | 22 | 6,768 | 154 | 6,922 |

The [totals](appworld-pilot.json) exclude one setup pair. Each schedule made 22 updates. The order of updates matched in all six pairs. The split used **1,680 fewer input tokens**, a 19.5% reduction in total Qwen tokens.

I chose both schedules in advance. The controller needs two training cases and two separate development cases. Repeating three tasks still gives me only three distinct cases. Automatic selection on AppWorld remains untested.

## Try the loop locally

I used Python 3.12 on macOS. From the repository root, run the [offline demo](examples/demo.py). It needs no model or account.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m examples.demo
.venv/bin/python -m unittest discover -s tests
```

Look at the last two rows. One loop stops at `CONTEXT_LIMIT` after one write. The split completes both writes. The demo uses a fixed test actor and fixed schedules.

The model decisions and token counts above come from separate live runs. I published selected measurements with the code and tests. The original run archives and AppWorld data stay local.

[Run with Qwen, Gemini or AppWorld](RUN.md) · [Inspect the kernel](kernel/runtime.py) · [Read the controller](repair_runtime/metaharness.py)

## What I learned

**The edits I allowed determined what the controller could fix.** Gemini suggested saving a call. I had designed the loop to choose one action per call, and the tool could restock only one item at a time. Two items required two calls. None of my five edits could change that.

**A smaller menu can move the decision into the code.** I wrote the stock rule and the checks for each goal. With the filter and split together, those rules were enough to narrow the menu to one action. The lower token count tells me how much less text Qwen saw. It tells me little about its reasoning.

**I needed to check completion before comparing costs.** Under the 512-byte limit, counting tokens alone would have rewarded stopping halfway. That's why the controller counts failures first.

## What I still need to test

I managed to test the whole process within the budget I put together. The controller could use earlier traces to test a change and keep it for the next order. That was a useful first step. I still had to define the available edits and decide what counted as an improvement.

- **Did the review save time or money?** I didn't measure how much time I spent reading traces. The Gemini CLI reported [40,376 tokens](token-counts.json) for the two calls in the first review. Testing the edits also required extra Qwen runs. I haven't established an overall cost saving.
- **Which part of the split helped?** It changed both the goal text and the action history. I didn't isolate their effects.

**I still need to test whether this generalises.** Each warehouse experiment used six variations of one order. Only the item identifiers and row order varied. In AppWorld, I picked the schedules myself and tried them on three versions of one alarm task.

For a larger study, I would run the full review and selection process on tasks with different goals and tools. I would then lock each selected schedule and test it on new cases that the controller had never seen.
