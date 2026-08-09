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
