"""state/seen.json: processed episodes, retryable failures, last successful run."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

MAX_ATTEMPTS = 3


class State:
    def __init__(self, path: Path):
        self.path = path
        data = json.loads(path.read_text()) if path.exists() else {}
        self.last_run: datetime | None = datetime.fromisoformat(data["last_run"]) if data.get("last_run") else None
        self.window_start: datetime | None = (datetime.fromisoformat(data["window_start"])
                                              if data.get("window_start") else None)
        self.episodes: dict[str, dict] = data.get("episodes", {})
        self.failures: dict[str, dict] = data.get("failures", {})

    def seen(self, key: str) -> bool:
        return key in self.episodes

    def mark_done(self, key: str, record: dict) -> None:
        self.episodes[key] = record
        self.failures.pop(key, None)
        self.save()

    def mark_failed(self, key: str, record: dict, error: str) -> int:
        """Record a failed attempt; returns the attempt count. Failures are retried until MAX_ATTEMPTS."""
        prev = self.failures.get(key, {})
        attempts = prev.get("attempts", 0) + 1
        self.failures[key] = {**record, "attempts": attempts, "last_error": error}
        self.save()
        return attempts

    def retryable(self) -> dict[str, dict]:
        return {k: v for k, v in self.failures.items() if v.get("attempts", 0) < MAX_ATTEMPTS and k not in self.episodes}

    def gave_up(self, key: str) -> bool:
        return self.failures.get(key, {}).get("attempts", 0) >= MAX_ATTEMPTS

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = {"last_run": self.last_run.isoformat() if self.last_run else None,
                "window_start": self.window_start.isoformat() if self.window_start else None,
                "episodes": self.episodes, "failures": self.failures}
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
        os.replace(tmp, self.path)
