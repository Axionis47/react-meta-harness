# Run the ReAct experiments

Start with the [offline demo](README.md#try-the-loop-locally). Run the commands below from the repository root. I tested with Python 3.12 on macOS. The controller uses Unix file locks. AppWorld also uses Unix sockets.

| What you want to check | What you need |
| --- | --- |
| Menu sizes, input bytes and the 512-byte stop | Base environment and a fixed test actor |
| One warehouse order | Base environment and local Qwen |
| Diagnosis, proposals and schedule selection | Base environment, local Qwen and the Gemini CLI |
| Two fixed schedules in the phone simulator | AppWorld environment, local data and local Qwen |

## Inspect a run without a model

```sh
.venv/bin/python -m examples.demo
.venv/bin/python -m scripts.kernel primitives
.venv/bin/python -m unittest discover -s tests -v
```

The [demo](examples/demo.py) starts a fresh in-memory warehouse for each row. The test actor picks an empty requested item from the visible list, preferring ambient storage. The demo applies fixed edits and prints the number of choices, observation bytes, writes and stop reason. It does not run the optimiser.

The [controller tests](tests/test_operators.py) use fixture actors and reviewers. They cover acceptance, a failed development case, incomplete comparisons, provider errors and rollback. [The archive test](tests/test_archive.py) reopens a sealed experiment and checks that a changed event fails verification.

## Run a warehouse order with Qwen

Start Ollama and install the model named in [models.toml](config/models.toml). I used `qwen3:8b-q4_K_M` with an 8,192-token context. The adapter checks the running model and records its digest.

```sh
ollama pull qwen3:8b-q4_K_M
echo '{"method":"run","arguments":{"case":"101","request_id":"first"}}' | \
  .venv/bin/python -m scripts.operator_service --archive runs/order
```

This starts a private service that reads one JSON request per line. It accepts training cases only. A repeated request ID returns the stored receipt for that case. Use a new archive for an independent run. The service checks the source files and configuration when it opens an archive.

To run the warehouse as a separate MCP process, use the [stdio example](examples/warehouse_stdio.py).

```sh
.venv/bin/python -m scripts.mcp_service --archive runs/stdio \
  --binding warehouse.json --plan examples/warehouse-plan.json \
  --server .venv/bin/python -m examples.warehouse_stdio < examples/stdio-requests.jsonl
```

The last request asks to optimise. This example runs without administrator access, so the service rejects it.

## Let the controller test an edit

These commands make live model calls. Use a fresh archive for each experiment. The [Gemini adapter](scripts/check_models.py) uses the installed CLI and its existing login. It sends a summary of training runs for diagnosis and a separate proposal. The [CLI policy](config/gemini-no-tools.toml) disables tool use. The reviewer may abstain. A failed review or a rejected edit leaves the original schedule in place.

```sh
.venv/bin/python -m scripts.operator_service --admin --archive runs/menu \
  < examples/operator-batch.jsonl
```

Inspect the final status. The [batch](examples/operator-batch.jsonl) runs two orders, inspects one trace and asks for a review. To lock the current schedule and evaluate the two reserved cases, run the following command once.

```sh
echo '{"method":"benchmark","arguments":{}}' | \
  .venv/bin/python -m scripts.operator_service --admin --archive runs/menu
.venv/bin/python -m scripts.verify_operators --operators runs/menu
```

The [512-byte experiment](examples/context_pressure.py) uses a separate archive. It restricts the choices to the requested items and applies the size check before each call. It runs the reserved cases automatically after a completed review.

```sh
.venv/bin/python -m examples.context_pressure --archive runs/limited
.venv/bin/python -m scripts.verify_operators --operators runs/limited
```

The verifier checks local receipts, source snapshots, paired inputs and selection decisions. It makes no model calls. A new review can produce different proposals and outcomes.

## Try the AppWorld alarm pilot

This optional pilot needs a separate environment. Setup downloads the [AppWorld](https://github.com/StonyBrookNLP/appworld) source and data. Keep the data, session logs and run directories private. Native logs can contain simulated account credentials.

```sh
python3.12 -m venv .venv-appworld
.venv-appworld/bin/python -m pip install -r requirements-appworld.txt
.venv-appworld/bin/python -m scripts.setup_appworld
```

The [pilot](examples/appworld_alarm_pilot.py) reads public training instructions and requires exactly three matches for the supported alarm request. It runs the two schedules in fresh worlds and calls the official evaluator. It makes local Qwen calls and uses no Gemini review.

For a setup check, compare the schedules on the first variant.

```sh
.venv-appworld/bin/python -m examples.appworld_alarm_pilot --archive runs/alarm-check --first-pair
.venv-appworld/bin/python -m scripts.verify_alarm_pilot runs/alarm-check --first-pair
```

For the full comparison, use a different directory. This runs three variants in both orders, for 12 episodes in total.

```sh
.venv-appworld/bin/python -m examples.appworld_alarm_pilot --archive runs/alarms
.venv-appworld/bin/python -m scripts.verify_alarm_pilot runs/alarms
```

The [offline verifier](scripts/verify_alarm_pilot.py) reads the local data and receipts and prints aggregate results. The original [pilot totals](appworld-pilot.json) exclude the setup pair. The original archives are private. New runs use the source hashes of this checkout.
