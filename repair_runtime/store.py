"""Keep episode receipts, source snapshots and schedule decisions in a local archive."""

import hashlib
import json
import os
import re
import sqlite3
import uuid
from pathlib import Path

from react_runtime.completion import fingerprint
from react_runtime.store import json_bytes, timestamp

ROOT = Path(__file__).resolve().parents[1]
MAX_OBJECT_BYTES = 2_000_000


def runtime_sources():
    """Pin executable code, explicit configuration and task definitions."""
    paths = [
        ROOT / p
        for p in (
            "warehouse.json",
            "requirements.txt",
            "requirements-appworld.txt",
            "config/models.toml",
            "config/gemini-no-tools.toml",
            "examples/warehouse-plan.json",
        )
    ]
    for package in (
        "kernel",
        "repair_runtime",
        "react_runtime",
        "examples",
        "scripts",
        "appworld_runtime",
    ):
        paths.extend((ROOT / package).glob("*.py"))
    return {
        str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(paths)
        if p.is_file()
    }


class Archive:
    def __init__(self, root, *, create=False):
        self.root = Path(root).resolve()
        if create:
            self.root.mkdir(parents=True, exist_ok=False, mode=0o700)
        if not (self.root / "archive.sqlite").exists() and not create:
            raise ValueError("Archive does not exist. Create it first.")
        self.db = sqlite3.connect(self.root / "archive.sqlite", timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")
        if create:
            self.db.executescript("""
                CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE events(seq INTEGER PRIMARY KEY, type TEXT, at TEXT, payload TEXT,
                                    previous TEXT, sha256 TEXT);
            """)
            with self.db:
                self.set("version", "react-schedules/1")
                self.set("sources", runtime_sources())
                self.set("max_cycles", 20)
                self.set("inference_requests", {})
                self.set(
                    "source_snapshots",
                    {
                        name: self.put({"path": name, "text": (ROOT / name).read_text()})
                        for name in self.meta("sources")
                    },
                )
                self.event("INITIALIZED", {"sources": self.meta("sources")})
        if self.meta("version") != "react-schedules/1" or self.meta("sources") != runtime_sources():
            self.db.close()
            raise ValueError(
                "Archive runtime revision differs; retain the old archive and initialize a new experiment"
            )

    def close(self):
        self.db.close()

    def meta(self, key):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None:
            raise KeyError(key)
        return json.loads(row[0])

    def set(self, key, value):
        self.db.execute(
            "INSERT OR REPLACE INTO meta VALUES (?,?)", (key, json_bytes(value).decode())
        )

    def put(self, value):
        data = json_bytes(value)
        if len(data) > MAX_OBJECT_BYTES:
            raise ValueError("Artifact size limit exceeded")
        key = hashlib.sha256(data).hexdigest()
        directory = self.root / "objects" / key[:2]
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (key + ".json")
        temporary = directory / (".pending-" + str(uuid.uuid4()))
        try:
            with temporary.open("xb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            temporary.chmod(0o400)
            os.link(temporary, path)
            fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != data:
                raise ValueError("Artifact integrity violation")
        finally:
            temporary.unlink(missing_ok=True)
        return key

    def get(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError("Invalid artifact key")
        path = self.root / "objects" / key[:2] / (key + ".json")
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise ValueError("Artifact path escaped archive")
        data = path.read_bytes()
        if len(data) > MAX_OBJECT_BYTES or hashlib.sha256(data).hexdigest() != key:
            raise ValueError("Artifact integrity violation")
        return json.loads(data)

    def event(self, kind, payload):
        last = self.db.execute("SELECT seq,sha256 FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        value = {
            "seq": last[0] + 1 if last else 1,
            "type": kind,
            "at": timestamp(),
            "payload": payload,
            "previous": last[1] if last else "0" * 64,
        }
        self.db.execute(
            "INSERT INTO events VALUES (?,?,?,?,?,?)",
            (
                value["seq"],
                kind,
                value["at"],
                json_bytes(payload).decode(),
                value["previous"],
                fingerprint(value),
            ),
        )

    def audit(self):
        previous = "0" * 64
        for expected, row in enumerate(self.db.execute("SELECT * FROM events ORDER BY seq"), 1):
            value = {k: row[k] for k in ("seq", "type", "at", "previous")}
            value["payload"] = json.loads(row["payload"])
            if (
                row["seq"] != expected
                or row["previous"] != previous
                or fingerprint(value) != row["sha256"]
            ):
                raise ValueError("Event chain integrity violation")
            previous = row["sha256"]
        for path in (self.root / "objects").glob("*/*.json"):
            self.get(path.stem)
        for ref in self.meta("source_snapshots").values():
            self.get(ref)
        return {"complete": True, "event_head": previous}
