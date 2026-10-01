"""Pin native task and API inputs without exposing their contents to the actor."""

import hashlib
from pathlib import Path


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprint_inputs(root: Path, task_ids: list[str], application: str) -> dict[str, str]:
    """Pin original task/evaluator state and public API contracts, never outputs."""
    data = root.resolve() / "data"
    files = set((data / "base_dbs").rglob("*"))
    files.add(data / "datasets/train.txt")
    for task_id in task_ids:
        files.update((data / "tasks" / task_id).rglob("*"))
    for app in (application, "supervisor", "api_docs"):
        for format_ in ("standard", "function_calling"):
            files.add(data / "api_docs" / format_ / f"{app}.json")
    return {
        str(p.relative_to(data)): digest(p)
        for p in sorted(files)
        if p.is_file()
        and "__pycache__" not in p.parts
        and not p.name.endswith((".pyc", "-wal", "-shm"))
    }


def check_inputs(root: Path, fingerprints: dict[str, str]) -> None:
    data = root.resolve() / "data"
    for name, expected in fingerprints.items():
        path = (data / name).resolve()
        if not path.is_relative_to(data) or not path.is_file() or digest(path) != expected:
            raise ValueError(f"Native input changed or unavailable: {name}")
