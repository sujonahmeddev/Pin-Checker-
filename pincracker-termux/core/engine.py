"""Search engine: two-phase PIN generation, logging, and resume state.

The engine owns *what* to try next and *where* we stopped; :mod:`core.adb`
owns *how* to interact with the target phone. Keeping these responsibilities
separate makes the search logic fully testable without a device.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional

from . import config
from .adb import ADBClient, ADBError, UnlockResult

logger = logging.getLogger(__name__)


class SearchInterrupted(Exception):
    """Raised when the user aborts a run (Ctrl+C) after saving resume state."""


@dataclass(frozen=True)
class AttemptInfo:
    """Snapshot passed to the UI callback after every candidate."""

    pin: str
    phase: str
    phase_index: int
    phase_total: int
    total_attempts: int
    remaining: int
    elapsed: float
    eta: float
    success: bool
    detail: str


@dataclass(frozen=True)
class SearchResult:
    """Final outcome of a search run."""

    found: bool
    pin: Optional[str] = None
    phase: str = config.PHASE_DICTIONARY
    total_attempts: int = 0
    dictionary_attempts: int = 0
    bruteforce_attempts: int = 0
    elapsed: float = 0.0
    error: Optional[str] = None


@dataclass
class ResumeState:
    """Serializable checkpoint written after every single attempt."""

    pin_length: int = config.DEFAULT_PIN_LENGTH
    phase: str = config.PHASE_DICTIONARY
    dictionary_index: int = 0
    bruteforce_index: int = 0
    total_attempts: int = 0
    elapsed_seconds: float = 0.0
    ema_latency: float = config.DEFAULT_DELAY + 0.4
    success_pin: Optional[str] = None
    started_at: str = field(default_factory=lambda: _now_iso())
    updated_at: str = field(default_factory=lambda: _now_iso())

    def to_dict(self) -> dict[str, object]:
        """Convert to a JSON-serializable dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "ResumeState":
        """Build a state object from a parsed JSON dictionary."""
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)  # type: ignore[arg-type]

    def save(self, path: Path) -> None:
        """Atomically write the checkpoint so a crash cannot corrupt it."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, indent=2, sort_keys=True)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path) -> Optional["ResumeState"]:
        """Load a checkpoint, or return ``None`` if absent/unreadable."""
        if not path.is_file():
            return None
        try:
            with path.open("r", encoding="utf-8") as handle:
                return cls.from_dict(json.load(handle))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Ignoring unreadable resume state %s: %s", path, exc)
            return None


def _now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime(config.LOG_TIMESTAMP_FORMAT)


class AttemptLogger:
    """Append-only, timestamped attempt log."""

    HEADER = "# timestamp | result | phase | index | pin | detail"

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists() or self.path.stat().st_size == 0:
            with self.path.open("w", encoding="utf-8") as handle:
                handle.write(self.HEADER + "\n")

    def log(
        self,
        result: str,
        phase: str,
        index: int,
        pin: str,
        detail: str = "",
    ) -> None:
        """Append one log line and flush immediately for crash safety."""
        clean_detail = detail.replace("\n", " ").replace("|", "/")
        line = f"{_now_iso()} | {result} | {phase} | {index} | {pin} | {clean_detail}\n"
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()


def load_dictionary_pins(path: Path, pin_length: int) -> list[str]:
    """Load and normalize Phase A candidates for ``pin_length``.

    Entries are deduplicated while preserving order, non-digit entries and
    entries of the wrong length are dropped, and the path may be either a
    JSON mapping keyed by length (the shipped format) or a flat list of PINs.
    """
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)

    if isinstance(data, dict):
        raw = data.get(str(pin_length), [])
    elif isinstance(data, list):
        raw = data
    else:
        raise ValueError(f"Unsupported dictionary format in {path}")

    if not isinstance(raw, list):
        raise ValueError(f"Expected a list of PINs under key {pin_length!r} in {path}")

    pins: list[str] = []
    seen: set[str] = set()
    for item in raw:
        pin = str(item).strip()
        if len(pin) != pin_length or not pin.isdigit() or pin in seen:
            continue
        seen.add(pin)
        pins.append(pin)
    return pins


def brute_force_candidates(pin_length: int, start_index: int = 0) -> Iterator[str]:
    """Lazily yield every ``pin_length``-digit PIN from ``start_index``.

    ``itertools.islice`` advances the product stream without materializing the
    (potentially 100-million element) space in memory.
    """
    if pin_length not in config.ALLOWED_PIN_LENGTHS:
        raise ValueError(f"Unsupported PIN length: {pin_length}")
    if start_index < 0:
        raise ValueError("start_index must be non-negative")
    digits = "0123456789"
    stream = ("".join(pair) for pair in itertools.product(digits, repeat=pin_length))
    return itertools.islice(stream, start_index, None)


class SearchEngine:
    """Coordinate dictionary + exhaustive search, logging, and checkpoints."""

    def __init__(
        self,
        adb: ADBClient,
        pin_length: int,
        delay: float = config.DEFAULT_DELAY,
        dictionary_path: Path = config.DEFAULT_DICTIONARY_PATH,
        log_path: Path = config.DEFAULT_LOG_PATH,
        state_path: Optional[Path] = None,
        resume: bool = False,
        max_attempts: Optional[int] = None,
        on_attempt: Optional[Callable[[AttemptInfo], None]] = None,
    ) -> None:
        if pin_length not in config.ALLOWED_PIN_LENGTHS:
            raise ValueError(
                f"PIN length must be one of {config.ALLOWED_PIN_LENGTHS}, "
                f"got {pin_length}"
            )
        self.adb = adb
        self.pin_length = pin_length
        self.delay = max(0.0, delay)
        self.dictionary_path = dictionary_path
        self.log_path = log_path
        self.state_path = state_path or log_path.with_name(
            f"{log_path.stem}.state.json"
        )
        self.resume = resume
        self.max_attempts = max_attempts
        self.on_attempt = on_attempt

        self.dictionary_pins = load_dictionary_pins(dictionary_path, pin_length)
        self.brute_force_total = 10 ** pin_length
        self.logger = AttemptLogger(log_path)
        self.state = self._initialize_state()

    def _initialize_state(self) -> ResumeState:
        """Load a compatible checkpoint when ``resume`` is enabled."""
        if not self.resume or self.adb.dry_run:
            if self.state_path.exists():
                self.state_path.unlink()
            return ResumeState(pin_length=self.pin_length)

        saved = ResumeState.load(self.state_path)
        if saved is None or saved.pin_length != self.pin_length:
            if saved is not None:
                logger.warning(
                    "Existing state uses %d-digit PINs; starting a fresh run.",
                    saved.pin_length,
                )
            return ResumeState(pin_length=self.pin_length)

        saved.success_pin = None  # A completed run is restarted only on request.
        if saved.phase == config.PHASE_DONE:
            saved.phase = config.PHASE_DICTIONARY
            saved.dictionary_index = 0
            saved.bruteforce_index = 0
        return saved

    @property
    def total_candidates(self) -> int:
        """Total number of candidates across both phases."""
        return len(self.dictionary_pins) + self.brute_force_total

    def remaining_candidates(self) -> int:
        """Number of untested candidates from the current checkpoint onward."""
        if self.state.phase == config.PHASE_DICTIONARY:
            dict_left = max(0, len(self.dictionary_pins) - self.state.dictionary_index)
            return dict_left + self.brute_force_total
        return max(0, self.brute_force_total - self.state.bruteforce_index)

    def _candidate_stream(self) -> Iterator[tuple[str, str, int, int]]:
        """Yield ``(pin, phase, phase_index, phase_total)`` from the checkpoint."""
        state = self.state
        if state.phase == config.PHASE_DICTIONARY:
            start = state.dictionary_index
            for index, pin in enumerate(self.dictionary_pins[start:], start=start):
                yield pin, config.PHASE_DICTIONARY, index, len(self.dictionary_pins)
            state.phase = config.PHASE_BRUTEFORCE
            state.dictionary_index = len(self.dictionary_pins)
            state.save(self.state_path)

        start = state.bruteforce_index
        for index, pin in enumerate(
            brute_force_candidates(self.pin_length, start), start=start
        ):
            yield pin, config.PHASE_BRUTEFORCE, index, self.brute_force_total

    def run(self) -> SearchResult:
        """Execute the search until a PIN succeeds, the limit is hit, or error.

        Saves the checkpoint after every candidate, so Ctrl+C or a power loss
        never loses more than one attempt of progress.
        """
        start_time = time.monotonic()
        run_start_attempts = self.state.total_attempts
        consecutive_errors = 0
        dict_attempts = 0
        bf_attempts = 0

        for pin, phase, phase_index, phase_total in self._candidate_stream():
            cycle_start = time.monotonic()
            try:
                result: UnlockResult = self.adb.attempt_pin(pin)
            except KeyboardInterrupt:
                self.state.save(self.state_path)
                raise SearchInterrupted("Search interrupted by user") from None
            except ADBError as exc:
                consecutive_errors += 1
                logger.warning("ADB failure on PIN %s: %s", pin, exc)
                if consecutive_errors < config.MAX_CONSECUTIVE_ADB_FAILURES:
                    time.sleep(config.ADB_RECONNECT_DELAY)
                    try:
                        self.adb.ensure_connected()
                    except ADBError:
                        pass
                    continue
                self.state.save(self.state_path)
                return SearchResult(
                    found=False,
                    phase=phase,
                    total_attempts=self.state.total_attempts,
                    dictionary_attempts=dict_attempts,
                    bruteforce_attempts=bf_attempts,
                    elapsed=time.monotonic() - start_time,
                    error=(
                        f"ADB kept failing ({consecutive_errors} consecutive errors): "
                        f"{exc}. Progress saved; re-run with --resume."
                    ),
                )

            consecutive_errors = 0
            self.state.total_attempts += 1
            if phase == config.PHASE_DICTIONARY:
                self.state.dictionary_index = phase_index + 1
                dict_attempts += 1
            else:
                self.state.bruteforce_index = phase_index + 1
                bf_attempts += 1

            status = "SUCCESS" if result.unlocked else "FAIL"
            self.logger.log(status, phase, phase_index, pin, result.reason)
            if result.unlocked:
                self.state.phase = config.PHASE_DONE
                self.state.success_pin = pin
                self.state.elapsed_seconds += time.monotonic() - cycle_start
                self.state.updated_at = _now_iso()
                self.state.save(self.state_path)
                self._notify(
                    AttemptInfo(
                        pin=pin,
                        phase=phase,
                        phase_index=phase_index,
                        phase_total=phase_total,
                        total_attempts=self.state.total_attempts,
                        remaining=0,
                        elapsed=time.monotonic() - start_time,
                        eta=0.0,
                        success=True,
                        detail=result.reason,
                    )
                )
                return SearchResult(
                    found=True,
                    pin=pin,
                    phase=phase,
                    total_attempts=self.state.total_attempts,
                    dictionary_attempts=dict_attempts,
                    bruteforce_attempts=bf_attempts,
                    elapsed=time.monotonic() - start_time,
                )

            measured = time.monotonic() - cycle_start + self.delay
            self.state.ema_latency = 0.7 * self.state.ema_latency + 0.3 * measured
            self.state.elapsed_seconds += time.monotonic() - cycle_start
            self.state.updated_at = _now_iso()
            self.state.save(self.state_path)

            self._notify(
                AttemptInfo(
                    pin=pin,
                    phase=phase,
                    phase_index=phase_index,
                    phase_total=phase_total,
                    total_attempts=self.state.total_attempts,
                    remaining=self.remaining_candidates(),
                    elapsed=time.monotonic() - start_time,
                    eta=self.state.ema_latency * self.remaining_candidates(),
                    success=False,
                    detail=result.reason,
                )
            )

            if self.max_attempts is not None:
                if self.state.total_attempts - run_start_attempts >= self.max_attempts:
                    self.state.save(self.state_path)
                    return SearchResult(
                        found=False,
                        phase=phase,
                        total_attempts=self.state.total_attempts,
                        dictionary_attempts=dict_attempts,
                        bruteforce_attempts=bf_attempts,
                        elapsed=time.monotonic() - start_time,
                        error=f"Reached --max-attempts ({self.max_attempts}).",
                    )

            if self.delay > 0:
                time.sleep(self.delay)

        return SearchResult(
            found=False,
            total_attempts=self.state.total_attempts,
            dictionary_attempts=dict_attempts,
            bruteforce_attempts=bf_attempts,
            elapsed=time.monotonic() - start_time,
            error="Exhausted all candidates without unlocking the device.",
        )

    def _notify(self, info: AttemptInfo) -> None:
        """Invoke the UI callback without letting UI errors abort the search."""
        if self.on_attempt is None:
            return
        try:
            self.on_attempt(info)
        except Exception as exc:  # pragma: no cover - defensive UI isolation
            logger.warning("Progress callback failed: %s", exc)
