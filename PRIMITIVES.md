# Kernel primitives and schedule changes

The **kernel** reads the inventory, checks actions and verifies each change. A **primitive** is one operation that the kernel provides.

The [kernel](kernel/__init__.py) defines 28 primitives. Of these, 19 query the graph and nine control a run. The outer loop can use [five schedule edits](#changes-to-a-schedule). In the [inventory experiments](README.md), it tested `view`, `compact` and `split`.

## How to read the counts

[Appendix B of the OaK paper](https://arxiv.org/html/2608.22974v1#A2) lists nine public operators. The paper and this prototype group operations differently. For example, OaK provides one aggregation operator. This kernel exposes `count`, `sum`, `min`, `max` and `group_by` separately.

## Queries on observed data

These primitives read the current [inventory graph](kernel/graph.py). A query cannot change the inventory or call a tool.

| Function | Primitives | What they do |
| --- | --- | --- |
| Find records | `lookup`, `resolve`, `select` | Find records of a type, identify one record or read a field. |
| Test conditions | `filter`, `compare`, `exists` | Keep matching records, compare values or check for a field or a match. |
| Follow relationships | `join`, `traverse` | Match records by field value or follow a link between records. |
| Combine sets | `union`, `intersection`, `difference` | Find all identifiers, common identifiers or identifiers in the first set only. |
| Summarise records | `count`, `sum`, `min`, `max`, `group_by` | Count records, calculate a total, find the lowest or highest value or group records by a field. |
| Combine conditions | `and`, `or`, `not` | Require all conditions, require at least one condition or reverse a condition. |

The two inventory checks use five of these primitives. For example, the cold storage check uses this expression from the [task configuration](warehouse.json).

```json
["exists", ["filter", ["lookup", "Item"],
  ["and", ["compare", "zone", "eq", "cold"],
          ["compare", "requested", "eq", true],
          ["compare", "stock", "eq", 1]]]]
```

The check passes if at least one requested item in cold storage has one unit in stock. Each test case had exactly one requested item in that zone.

This check alone would miss an update to an unrelated item. A separate final check compares all eight records with the expected inventory.

## Operations during a run

The [kernel runtime](kernel/runtime.py) provides these operations to the host software. In the inventory test, Qwen selected an action by its index in a list of permitted choices.

| Primitive | Function |
| --- | --- |
| `observe` | Read the current state and assign a revision to it. |
| `diff` | List changes between the two most recent observations. |
| `invalidate` | Discard the current observations. |
| `applicable` | Check whether the software can run a proposed action in the current state. |
| `execute` | Read the state again, check permission, run the action and verify the result. |
| `verify` | Return the result of the last verification, if available. |
| `mcp` | Find tools, inspect their inputs or read data through the Model Context Protocol (MCP). |
| `react` | Run the loops in the specified order. |
| `evaluate` | Check the goals and the conditions that must stay true. |

The simulated server supplied two tools. `shop:inventory` read the table. `shop:replenish` added one unit to an item.

The kernel predicted the effect of each choice before it showed the list to Qwen. After the first update, a second write to the same item would have raised its stock to two. The stock filter hid that choice. In the baseline, Qwen could still see the choice, but the kernel would block the write.

## Changes to a schedule

| Change | Effect |
| --- | --- |
| `split` | Assign some goals to a first loop and the remaining goals to a second loop. Start each loop with an empty action history. |
| `merge` | Combine two adjacent loops and their goals. |
| `compact` | Keep only the last action and its observed result in the history. |
| `guard` | Protect a specified goal once it passes its check. |
| `view` | Prefer actions that the software predicts will complete a specified goal. If none qualify, show all permitted actions. |

A proposal can reassign existing goals. It cannot add a goal or change the tools, permissions, checks or execution limits.

## How the controller makes a decision

The first Gemini call reviews two training runs. It receives the current schedule, goal checks, choice counts, observed results, input sizes, call counts and stop reasons. It must cite two runs to support a diagnosis. A second Gemini call can propose up to two edits. Either call can abstain.

The [controller](repair_runtime/metaharness.py) applies each proposed edit separately to the original schedule. For example, it tested `view` and `compact` against the same original schedule. It did not combine them.

The controller runs each training and development case under both schedules. It resets the inventory before each run. It then repeats the comparison with the schedules in reverse order.

Each pair must use the same initial state, inputs and model. An incomplete pair or an unknown outcome blocks acceptance. The proposed schedule must pass every case and every final check.

The controller compares the totals in this order.

1. Failed runs
2. Actions the software denied
3. Calls to Qwen
4. Tool calls
5. Bytes in the observations

The first unequal total decides the comparison. The lower total wins. A tie keeps the current schedule. The controller records token counts separately and does not use them to select the schedule.

The proposed schedule must win in both orders on the training cases and again on the development cases. Each of those four comparisons must include an improved case that used the edit. For a split, both loops must take a step.

The controller saves the accepted schedule and locks it before it opens the reserved cases. The [decision records](schedule-decisions.json) include each proposal, the comparison totals, the active schedule identifier and the reserved results. The field `diagnostic_response` records Gemini's assessment. The measured outcomes show which parts of that assessment held up.
