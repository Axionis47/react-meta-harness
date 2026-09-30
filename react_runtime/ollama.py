"""Run a single structured action choice and return the Ollama usage receipt."""

import json
import sys
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def configuration():
    return tomllib.loads((ROOT / "config/models.toml").read_text())["ollama"]


def payload(context, config):
    body = dict(context)
    body.pop("_response_schema", None)
    instructions = body.pop(
        "system_instructions",
        "Return only one JSON object following the supplied protocol. Do not execute tools.",
    )
    result = {
        "model": config["model"],
        "stream": False,
        "think": config["think"],
        "format": context.get("_response_schema", "json"),
        "options": {key: config[key] for key in ("num_ctx", "num_predict", "temperature")},
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps(body, ensure_ascii=False, allow_nan=False)},
        ],
    }
    return result


def main():
    config = configuration()
    context = json.load(sys.stdin)
    body = payload(context, config)
    endpoint = config["base_url"].rstrip("/")
    receipt = {"transport": "ollama-http/1", "endpoint": endpoint + "/api/chat", "request": body}
    try:
        if (
            "context_limit_chars" in context
            and len(json.dumps(body, ensure_ascii=False, allow_nan=False))
            > context["context_limit_chars"]
        ):
            raise ValueError("Rendered provider request exceeds context cap")
        request = urllib.request.Request(
            receipt["endpoint"],
            data=json.dumps(body, ensure_ascii=False, allow_nan=False).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=config["timeout_seconds"]) as response:
            result = json.load(response)
        receipt["response"] = result
        with urllib.request.urlopen(endpoint + "/api/ps", timeout=10) as response:
            runtimes = json.load(response).get("models", [])
        receipt["runtime"] = [
            {k: row.get(k) for k in ("name", "digest", "context_length")}
            for row in runtimes
            if row.get("name") == config["model"]
        ]
        if result.get("model") != config["model"] or not result.get("done"):
            raise ValueError("Unexpected model or unfinished response")
        if result.get("done_reason") == "length":
            raise ValueError("Model output limit reached")
        if result.get("message", {}).get("tool_calls"):
            raise ValueError("Unexpected tool proposal in action selection")
        if (
            not receipt["runtime"]
            or receipt["runtime"][0].get("context_length", 0) < config["num_ctx"]
        ):
            raise ValueError("Provider did not apply the configured context size")
        print(result["message"]["content"])
        return 0
    except Exception as error:
        receipt["error"] = {"type": type(error).__name__, "message": str(error)[:1000]}
        return 1
    finally:
        print(json.dumps(receipt, ensure_ascii=False, allow_nan=False), file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
