"""JSON checkpoint persistence and timestamped JSONL/CSV attempt logging."""

from __future__ import annotations

import csv
import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from config import MAX_HISTORY_ENTRIES, PHASE_DICTIONARY

STATE_VERSION = 2


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp with second precision."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S%z")


@dataclass
class SearchState:
    """Serializable checkpoint sufficient to resume any phase at any index.

    ``phase_index`` is relative to the current phase; ``total_attempts`` counts
    every attempt across the whole run including retries after resume.
    """

    version: int = STATE_VERSION
    mode: str = "unknown"
    length: int = 4
    plan_fingerprint: str = ""
    phase: str = PHASE_DICTIONARY
    phase_index: int = 0
    total_attempts: int = 0
    consecutive_failures: int = 0
    ema_latency: float = 1.5
    started_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    found_pin: Optional[str] = None
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Convert to a JSON-serializable dict without deep-copying history."""
        data = {k: v for k, v in self.__dict__.items() if k in self.__dataclass_fields__}
        data["history"] = [dict(entry) for entry in self.history]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SearchState":
        """Build a state from parsed JSON, ignoring unknown keys."""
        allowed = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        state = cls(**allowed)
        if state.version != STATE_VERSION:
            raise ValueError(
                f"Unsupported state version {state.version} (expected {STATE_VERSION})"
            )
        return state

    def save(self, path: Path) -> None:
        """Atomically write the checkpoint via temp file + os.replace."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, indent=2, sort_keys=True)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path, *, repair: bool = True) -> Optional["SearchState"]:
        """Load a checkpoint; quarantine corrupt files when ``repair`` is True.

        Returns:
            Parsed state, or None if the file is absent or corrupt.
        """
        if not path.is_file():
            return None
        try:
            with path.open("r", encoding="utf-8") as handle:
                return cls.from_dict(json.load(handle))
        except (OSError, ValueError, TypeError) as exc:
            if repair:
                backup = path.with_name(path.name + ".corrupt." + utc_now().replace(":", ""))
                try:
                    shutil.move(str(path), str(backup))
                except OSError:
                    pass
                print(f"  [warn] Corrupt state quarantined at {backup.name}: {exc}")
            return None

    def record(self, entry: dict[str, Any]) -> None:
        """Append a bounded history entry."""
        self.history.append(entry)
        if len(self.history) > MAX_HISTORY_ENTRIES:
            self.history = self.history[-MAX_HISTORY_ENTRIES:]


class StructuredLogger:
    """Write every candidate attempt to a JSONL file and an optional CSV file.

    Both files are append-only and flushed per attempt so a sudden power loss
    never loses already-completed results.
    """

    FIELDS = (
        "timestamp", "mode", "phase", "phase_index", "candidate",
        "outcome", "detail", "latency_ms",
    )

    def __init__(self, jsonl_path: Path, csv_path: Optional[Path] = None) -> None:
        self.jsonl_path = jsonl_path
        self.csv_path = csv_path
        jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        if csv_path is not None:
            csv_path.parent.mkdir(parents=True, exist_ok=True)
            if not csv_path.exists() or csv_path.stat().st_size == 0:
                with csv_path.open("w", newline="", encoding="utf-8") as handle:
                    csv.DictWriter(handle, fieldnames=self.FIELDS).writeheader()

    def log(self, **fields: Any) -> None:
        """Append one record to JSONL and CSV."""
        record = {key: fields.get(key, "") for key in self.FIELDS}
        if not record["timestamp"]:
            record["timestamp"] = utc_now()
        with self.jsonl_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
            handle.flush()
        if self.csv_path is not None:
            with self.csv_path.open("a", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=self.FIELDS)
                writer.writerow(record)
