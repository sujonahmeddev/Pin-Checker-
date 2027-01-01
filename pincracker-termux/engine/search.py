"""Two/three-phase search loop, rate limiting, lockout modelling, and resume."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from config import (
    ADAPTIVE_BACKOFF_STEP,
    DEFAULT_DELAY,
    LOCKOUT_THRESHOLDS,
    MAX_ADAPTIVE_DELAY,
    PHASE_BRUTEFORCE,
    PHASE_DICTIONARY,
    PHASE_DONE,
    PHASE_WEIGHTED,
)
from engine.candidates import CandidatePlan
from engine.state import SearchState, StructuredLogger, utc_now
from transports.base import AttemptResult, Outcome, Transport

PHASE_ORDER = (PHASE_WEIGHTED, PHASE_DICTIONARY, PHASE_BRUTEFORCE)


class SearchInterrupted(Exception):
    """Raised after checkpointing when the operator presses Ctrl+C."""


@dataclass(frozen=True)
class SearchEvent:
    """Snapshot emitted after each attempt for the live UI."""

    mode: str
    phase: str
    candidate: str
    outcome: Outcome
    detail: str
    phase_index: int
    phase_total: int
    completed: int
    total: int
    elapsed: float
    eta: float
    throughput: float
    delay: float
    lockout_notice: str = ""


@dataclass(frozen=True)
class SearchResult:
    """Final outcome of a run."""

    found: bool
    pin: Optional[str] = None
    phase: str = PHASE_DONE
    attempts: int = 0
    elapsed: float = 0.0
    error: Optional[str] = None


def lockout_penalty(failures: int) -> float:
    """Return the Android progressive lockout cooldown for ``failures``.

    Returns the largest threshold cooldown whose failure count is <= failures.
    Real Android builds vary; these values model typical AOSP behaviour.
    """
    penalty = 0.0
    for threshold, seconds in LOCKOUT_THRESHOLDS:
        if failures >= threshold:
            penalty = seconds
    return penalty


def adaptive_delay(base_delay: float, consecutive_failures: int) -> float:
    """Compute the rate-limited inter-attempt delay."""
    return min(
        MAX_ADAPTIVE_DELAY,
        max(0.0, base_delay) + ADAPTIVE_BACKOFF_STEP * min(consecutive_failures, 20),
    )


class SearchEngine:
    """Drive a :class:`Transport` through the ordered candidate plan.

    The engine has zero knowledge of ADB, Bluetooth, or serial I/O — it only
    calls ``transport.send_pin``. State is checkpointed after every single
    attempt so battery death, cable unplug, or Ctrl+C lose at most one attempt.

    Args:
        transport: Any Transport implementation.
        plan: Deterministic candidate plan.
        state: Loaded or fresh checkpoint.
        state_path: Path for atomic checkpoint writes.
        logger: Structured JSONL/CSV logger.
        delay: Base inter-attempt delay in seconds.
        on_event: Callback invoked after each attempt.
        max_attempts: Optional cap on attempts in this invocation.
        lockout_model: ``none``, ``warn``, or ``wait``.
        confirm_every: For blind transports, prompt every N attempts.
    """

    def __init__(
        self,
        transport: Transport,
        plan: CandidatePlan,
        state: SearchState,
        state_path: Path,
        logger: StructuredLogger,
        delay: float = DEFAULT_DELAY,
        on_event: Optional[Callable[[SearchEvent], None]] = None,
        max_attempts: Optional[int] = None,
        lockout_model: str = "warn",
        confirm_every: int = 1,
    ) -> None:
        self.transport = transport
        self.plan = plan
        self.state = state
        self.state_path = state_path
        self.logger = logger
        self.delay = max(0.0, delay)
        self.on_event = on_event
        self.max_attempts = max_attempts
        self.lockout_model = lockout_model
        self.confirm_every = max(1, confirm_every)
        self._start = time.monotonic()
        self._run_start_attempts = state.total_attempts

    def _phase_total(self, phase: str) -> int:
        if phase == PHASE_BRUTEFORCE:
            return self.plan.bruteforce_total
        return len(self.plan.phase_list(phase))  # type: ignore[arg-type]

    def _completed_before(self, phase: str) -> int:
        """Count all candidates in phases strictly preceding ``phase``."""
        total = 0
        for earlier in PHASE_ORDER:
            if earlier == phase:
                break
            total += self._phase_total(earlier)
        return total

    def _remaining(self, phase: str, index: int) -> int:
        """Exact count of candidates from (phase, index) to the end."""
        remaining = self._phase_total(phase) - index
        for later in PHASE_ORDER[PHASE_ORDER.index(phase) + 1:]:
            remaining += self._phase_total(later)
        return max(0, remaining)

    def _emit(
        self,
        phase: str,
        candidate: str,
        outcome: Outcome,
        detail: str,
        phase_index: int,
        phase_total: int,
        remaining: int,
        elapsed: float,
        delay: float,
        lockout_notice: str = "",
    ) -> None:
        if self.on_event is None:
            return
        completed = self.state.total_attempts
        eta = self.state.ema_latency * remaining
        throughput = completed / elapsed if elapsed > 0 else 0.0
        self.on_event(
            SearchEvent(
                mode=self.transport.mode,
                phase=phase,
                candidate=candidate,
                outcome=outcome,
                detail=detail,
                phase_index=phase_index,
                phase_total=phase_total,
                completed=completed,
                total=self.plan.total,
                elapsed=elapsed,
                eta=eta,
                throughput=throughput,
                delay=delay,
                lockout_notice=lockout_notice,
            )
        )

    def _first_phase(self) -> str:
        """Return the first non-empty phase, or DONE if the plan is empty."""
        for phase in PHASE_ORDER:
            if self._phase_total(phase) > 0:
                return phase
        return PHASE_DONE

    def _finish_phase(self, phase: str) -> str:
        """Advance to the next non-empty phase, or DONE."""
        idx = PHASE_ORDER.index(phase)
        for next_phase in PHASE_ORDER[idx + 1:]:
            if self._phase_total(next_phase) > 0:
                return next_phase
        return PHASE_DONE

    def run(self) -> SearchResult:
        """Execute the search from the current checkpoint."""
        self._start = time.monotonic()
        self._run_start_attempts = self.state.total_attempts

        # A fresh state always begins at the first non-empty phase (Phase C
        # when hints were supplied, otherwise Phase A).
        if self.state.total_attempts == 0:
            self.state.phase = self._first_phase()
            self.state.phase_index = 0

        # If resuming at the exact end of a phase, advance before trying.
        if self.state.phase in PHASE_ORDER:
            if self.state.phase_index >= self._phase_total(self.state.phase):
                self.state.phase = self._finish_phase(self.state.phase)
                self.state.phase_index = 0

        while self.state.phase in PHASE_ORDER:
            phase = self.state.phase
            phase_total = self._phase_total(phase)
            index = self.state.phase_index

            if index >= phase_total:
                self.state.phase = self._finish_phase(phase)
                self.state.phase_index = 0
                continue

            candidate = self.plan.candidate_at(phase, index)
            penalty = lockout_penalty(self.state.consecutive_failures)
            lockout_notice = ""
            if penalty > 0 and self.lockout_model == "wait":
                lockout_notice = f"Lockout cooldown {penalty:.0f}s"
                time.sleep(penalty)
                self.state.consecutive_failures = 0
                penalty = 0.0
            elif penalty > 0 and self.lockout_model == "warn":
                lockout_notice = f"Android lockout risk: {penalty:.0f}s penalty"

            cycle_start = time.monotonic()
            try:
                result: AttemptResult = self.transport.send_pin(candidate)
            except KeyboardInterrupt:
                self.state.save(self.state_path)
                raise SearchInterrupted("Interrupted by operator; state saved.") from None

            latency = time.monotonic() - cycle_start
            if (
                not self.transport.can_detect_success
                and not self.transport.interactive
                and result.outcome == Outcome.FAILURE
            ):
                if self.transport.confirm_success(
                    candidate, self.confirm_every, self.state.total_attempts
                ):
                    result = AttemptResult(
                        Outcome.SUCCESS, "operator-confirmed unlock", latency
                    )

            self.state.total_attempts += 1
            self.state.phase_index = index + 1
            self.state.ema_latency = 0.75 * self.state.ema_latency + 0.25 * (
                latency + adaptive_delay(self.delay, self.state.consecutive_failures)
            )

            if result.outcome == Outcome.SUCCESS:
                self.state.consecutive_failures = 0
                self.state.found_pin = candidate
                self.state.phase = PHASE_DONE
            elif result.outcome == Outcome.FAILURE:
                self.state.consecutive_failures += 1
            # ERROR does not advance the failure lockout counter, but the
            # phase_index advances so a broken transport cannot loop forever.

            entry = {
                "timestamp": utc_now(),
                "mode": self.transport.mode,
                "phase": phase,
                "phase_index": index,
                "candidate": candidate,
                "outcome": result.outcome.value,
                "detail": result.detail,
                "latency_ms": round(latency * 1000, 1),
            }
            self.logger.log(**entry)
            self.state.record(entry)
            self.state.updated_at = utc_now()
            self.state.save(self.state_path)

            remaining = 0 if self.state.phase == PHASE_DONE else self._remaining(
                self.state.phase, self.state.phase_index
            )
            elapsed = time.monotonic() - self._start
            self._emit(
                phase,
                candidate,
                result.outcome,
                result.detail,
                index,
                phase_total,
                remaining,
                elapsed,
                adaptive_delay(self.delay, self.state.consecutive_failures),
                lockout_notice,
            )

            if result.outcome == Outcome.SUCCESS:
                return SearchResult(
                    found=True,
                    pin=candidate,
                    phase=phase,
                    attempts=self.state.total_attempts,
                    elapsed=elapsed,
                )

            if (
                self.max_attempts is not None
                and self.state.total_attempts - self._run_start_attempts
                >= self.max_attempts
            ):
                return SearchResult(
                    found=False,
                    phase=self.state.phase,
                    attempts=self.state.total_attempts,
                    elapsed=elapsed,
                    error=f"Reached --max-attempts ({self.max_attempts}).",
                )

            if self.delay > 0 and self.state.phase in PHASE_ORDER:
                time.sleep(adaptive_delay(self.delay, self.state.consecutive_failures))

        return SearchResult(
            found=False,
            phase=PHASE_DONE,
            attempts=self.state.total_attempts,
            elapsed=time.monotonic() - self._start,
            error="All candidate phases exhausted without a match.",
        )

