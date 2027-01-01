"""pytest tests for checkpoint persistence, corruption repair, and logging."""

from __future__ import annotations

import csv
import json

from engine.state import SearchState, StructuredLogger


def test_state_save_load_round_trip(tmp_path) -> None:
    path = tmp_path / "state.json"
    state = SearchState(
        mode="hid-serial", length=8, plan_fingerprint="deadbeef",
        phase="bruteforce", phase_index=42_000_000,
        total_attempts=42_000_200, consecutive_failures=3,
    )
    state.record({"candidate": "00004200", "outcome": "FAILURE"})
    state.save(path)
    loaded = SearchState.load(path)
    assert loaded is not None
    assert loaded == state
    assert loaded.phase_index == 42_000_000
    assert len(loaded.history) == 1


def test_atomic_save_leaves_no_tmp_file(tmp_path) -> None:
    path = tmp_path / "state.json"
    SearchState().save(path)
    assert list(tmp_path.iterdir()) == [path]


def test_corrupt_state_is_quarantined_and_load_returns_none(tmp_path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{broken json", encoding="utf-8")
    assert SearchState.load(path, repair=True) is None
    assert not path.exists()
    assert any(p.name.startswith("state.json.corrupt.") for p in tmp_path.iterdir())


def test_unsupported_version_is_rejected(tmp_path) -> None:
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 99}), encoding="utf-8")
    assert SearchState.load(path, repair=True) is None


def test_structured_logger_writes_jsonl_and_csv(tmp_path) -> None:
    jsonl = tmp_path / "log.jsonl"
    csv_path = tmp_path / "log.csv"
    log = StructuredLogger(jsonl, csv_path)
    log.log(mode="adb", phase="dictionary", phase_index=0, candidate="1234",
            outcome="FAILURE", detail="keyguard showing", latency_ms=321.5)
    rows = [json.loads(line) for line in jsonl.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["candidate"] == "1234"
    assert rows[0]["timestamp"] and rows[0]["latency_ms"] == 321.5
    with csv_path.open(newline="", encoding="utf-8") as handle:
        csv_rows = list(csv.DictReader(handle))
    assert len(csv_rows) == 1 and csv_rows[0]["outcome"] == "FAILURE"
