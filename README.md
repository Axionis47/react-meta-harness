# A meta-harness for ReAct loops

This prototype compares one ReAct loop with two loops that run in sequence. The test used six cases of one simulated inventory task. **The meta-harness still needs validation on a large scale.**

## How the meta-harness works

A ReAct loop gives a model the current observations and a choice of actions. The model selects an action. The software checks the action. If permitted, it runs the action and reads the result.

The **meta-harness** tests changes to the schedule between runs. The schedule specifies which goals each loop must complete and the order of the loops.

1. **Set the task.** The developers specify the [goals, tools, permissions, checks and limits](warehouse.json). The initial schedule assigns both goals to one loop.
2. **Record the runs.** Qwen selects actions. The software records the available choices, input sizes, verified changes and reasons for stopping.
3. **Review the records.** One Gemini call examines two training records. A separate Gemini call proposes a change from five predefined options.
4. **Compare the schedules.** The controller starts each run with a fresh copy of the inventory. It tests both schedules in both orders on the training and development cases.
5. **Select a schedule.** The controller checks that the proposed schedule passes each case and improves the measured results in both orders. A tie keeps the original schedule. An unknown result blocks the change.

The [primitive reference](PRIMITIVES.md) lists the 28 kernel operations, the five schedule changes and the acceptance checks.

## Inventory case 411

This comparison uses selected fields from two saved runs. Both runs started with the same inventory.

The order in this [training case](case-411.json) required one item from each of two storage zones. One zone held goods at room temperature (`ambient`). The other held refrigerated goods (`cold`). Both items had zero stock.

The task was to add one unit to each requested item and leave the other six items unchanged.

The test software limited each JSON observation to **512 bytes**. This limit applied before each call to Qwen. Qwen had a separate context window of 8,192 tokens.

Two training runs stopped at this limit. Gemini proposed a split between runs.

```json
{"edits":[{"operator":0,"kind":"split","goals":["ambient"]}]}
```

The controller assigned the `ambient` goal to the first loop. It assigned the remaining goal, `cold`, to the second loop. Each loop started with an empty action history. The loops shared the inventory and the original limits on model and tool calls.

| First comparison for case 411 | One loop | Two loops in sequence |
| --- | ---: | ---: |
| First observation | 475 bytes | 440 bytes |
| Second observation | 573 bytes | 303 bytes |
| Calls to Qwen | 1 | 2 |
| Tool calls, including reads | 5 | 8 |
| Verified stock updates | 1 | 2 |
| Qwen input and output tokens | 203 | 345 |

**One loop.** The second observation included the first action and its result. It exceeded the limit by 61 bytes. The software stopped before the second model call. The cold item still had zero stock.

**Two loops.** The second loop used the inventory that the software verified after the first update. Its observation omitted the first loop's action history. Both updates passed verification. The extra model call increased the total token count.

Ollama ran `qwen3:8b-q4_K_M` in both schedules. The counts exclude the two Gemini calls. Each Gemini call reported `gemini-3.8-flash` and the router `gemini-3.5-flash-lite`.

## Limits of the test

- The developers chose the 512-byte limit after measuring the original inputs. They also restricted the choices to the two requested items.
- The test used two training cases, two development cases and two reserved cases. The cases varied item identifiers and row order. Repeating a case did not add a new task.
- The controller accepted the split for this experiment. It locked the schedule before it ran the two reserved cases. The original failed runs stayed in the record.
- The split changed both the goal description and the action history. The test did not measure their effects separately.

The test gives no estimate of how often this problem occurs under normal input limits. Other tasks and models still need testing.
