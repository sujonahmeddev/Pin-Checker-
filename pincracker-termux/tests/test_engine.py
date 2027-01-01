"""pytest tests for the search engine, rate limiting, lockouts, and transports."""

from __future__ import annotations

import pytest

from engine.candidates import CandidatePlan, build_plan
from engine.search import SearchEngine, SearchInterrupted, adaptive_delay, lockout_penalty
from engine.state import SearchState, StructuredLogger
from transports.base import AttemptResult, Outcome, ProbeResult, Transport
from transports.bluetooth import hid_report, pin_key_reports

DICT = "data/common_pins.json"


class FakeTransport(Transport):
    """In-memory transport used to exercise the engine without hardware."""

    mode = "fake"
    name = "Fake"
    can_detect_success = True

    def __init__(self, success_pin: str | None = None, fail_at: int | None = None):
        self.success_pin = success_pin
        self.fail_at = fail_at
        self.tried: list[str] = []

    def probe(self) -> ProbeResult:
        return ProbeResult(self.mode, self.name, True, "fake")

    def prepare(self) -> None:
        pass

    def send_pin(self, pin: str) -> AttemptResult:
        self.tried.append(pin)
        if self.fail_at is not None and len(self.tried) == self.fail_at:
            raise KeyboardInterrupt
        ok = pin == self.success_pin
        return AttemptResult(
            Outcome.SUCCESS if ok else Outcome.FAILURE, "simulated", 0.01
        )


def make_engine(tmp_path, transport, plan=None, **kwargs):
    plan = plan or CandidatePlan(4, ("9999",), ("1234", "0000", "1111"), 10000)
    state = SearchState(mode=transport.mode, length=4, plan_fingerprint=plan.fingerprint)
    log = StructuredLogger(tmp_path / "attempts.jsonl")
    engine = SearchEngine(
        transport=transport, plan=plan, state=state,
        state_path=tmp_path / "state.json", logger=log, delay=0.0,
        lockout_model="none", **kwargs,
    )
    return engine


def test_dry_run_style_success_in_weighted_phase(tmp_path) -> None:
    fake = FakeTransport(success_pin="9999")
    result = make_engine(tmp_path, fake).run()
    assert result.found and result.pin == "9999" and result.attempts == 1
    assert fake.tried == ["9999"]


def test_resume_after_interrupt_across_all_phases(tmp_path) -> None:
    plan = CandidatePlan(4, ("9999",), ("1234", "0000"), 10000)
    first = FakeTransport(fail_at=5)
    engine1 = make_engine(tmp_path, first, plan=plan)
    with pytest.raises(SearchInterrupted):
        engine1.run()
    saved = SearchState.load(tmp_path / "state.json")
    assert saved is not None and saved.total_attempts == 4
    assert saved.phase == "bruteforce" and saved.phase_index == 1

    # Simulate battery death: new engine loads checkpoint and continues.
    second = FakeTransport(success_pin="0003")
    engine2 = make_engine(tmp_path, second, plan=plan)
    engine2.state = saved
    engine2._run_start_attempts = saved.total_attempts
    result = engine2.run()
    assert result.found and result.pin == "0003"
    assert second.tried == ["0001", "0002", "0003"]


def test_max_attempts_cap_and_jsonl_log(tmp_path) -> None:
    fake = FakeTransport()
    engine = make_engine(tmp_path, fake, max_attempts=5)
    result = engine.run()
    assert not result.found and result.attempts == 5
    lines = (tmp_path / "attempts.jsonl").read_text().splitlines()
    assert len(lines) == 5


def test_adaptive_delay_and_lockout_model() -> None:
    assert adaptive_delay(1.2, 0) == 1.2
    assert adaptive_delay(1.2, 10) > 1.2
    assert adaptive_delay(1.2, 100) <= 5.0
    assert lockout_penalty(4) == 0.0
    assert lockout_penalty(5) == 30.0
    assert lockout_penalty(20) == 900.0


def test_blind_transport_confirm_every(tmp_path, monkeypatch) -> None:
    class Blind(FakeTransport):
        can_detect_success = False

    blind = Blind()
    answers = iter(["n", "y"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    engine = make_engine(tmp_path, blind, confirm_every=1)
    result = engine.run()
    assert result.found and blind.tried == ["9999", "1234"]


def test_hid_key_reports_cover_enter_backspace_and_digits() -> None:
    assert hid_report(0x1E) == bytes([0, 0, 0x1E, 0, 0, 0, 0, 0])
    reports = pin_key_reports("12")
    assert len(reports) == 2 * (16 + 2 + 1)
    assert reports[-2] == hid_report(0x28)  # ENTER press
    assert reports[-1] == hid_report(0)     # release


def test_build_plan_from_shipped_dictionary() -> None:
    plan = build_plan(6, DICT, hints=["1998"])
    assert plan.bruteforce_total == 1_000_000
    assert "123456" in plan.dictionary
    assert not set(plan.weighted) & set(plan.dictionary)
