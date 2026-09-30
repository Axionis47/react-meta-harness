"""Ask the configured Gemini CLI for a JSON review without tools."""

import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def parse_object(text):
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = "\n".join(text.splitlines()[1:-1])
    value = json.loads(text)
    require(isinstance(value, dict), "Expected a JSON object")
    return value


def gemini_request(config, prompt):
    executable = shutil.which(str(Path(config["executable"]).expanduser()))
    require(executable is not None, "Gemini CLI is not on PATH")
    command = [
        executable,
        "--extensions",
        "none",
        "--allowed-mcp-server-names",
        "model-check-no-servers",
        "--policy",
        str(ROOT / config["policy"]),
        "--output-format",
        "json",
        "--skip-trust",
        "--prompt",
        prompt,
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        input="",
        capture_output=True,
        text=True,
        timeout=config["timeout_seconds"],
    )
    if completed.returncode:
        # Do not persist arbitrary CLI stderr, which might contain authentication details.
        if "UNSUPPORTED_CLIENT" in completed.stderr:
            raise RuntimeError(
                "Gemini CLI default call was rejected by Google: UNSUPPORTED_CLIENT for the existing saved login"
            )
        raise RuntimeError(
            f"Gemini CLI exited {completed.returncode}; inspect authentication/model availability"
        )
    result = parse_object(completed.stdout)
    require(not result.get("error"), "Gemini CLI returned an error")
    stats = result.get("stats", {})
    require(
        stats.get("tools", {}).get("totalCalls", 0) == 0, "Model probe unexpectedly used a tool"
    )
    models = stats.get("models", {})
    require(bool(models), "CLI did not report which models were used")
    return result
