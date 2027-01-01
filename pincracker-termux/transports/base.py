"""Transport abstraction shared by all four operating modes.

The search engine only ever calls ``send_pin`` and ``can_detect_success`` on a
Transport instance. Adding a fifth channel therefore never requires editing the
engine, candidate generator, state store, or UI.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Outcome(str, Enum):
    """Result of a single candidate submission."""

    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"


@dataclass(frozen=True)
class ProbeResult:
    """Outcome of probing one transport during runtime mode detection."""

    mode: str
    name: str
    available: bool
    detail: str
    priority: int = 0
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def badge(self) -> str:
        """Short colored status token for the decision report."""
        return "READY" if self.available else "OFFLINE"


@dataclass(frozen=True)
class AttemptResult:
    """Feedback returned from ``Transport.send_pin``."""

    outcome: Outcome
    detail: str = ""
    latency: float = 0.0


class Transport(ABC):
    """Base class for every PIN-delivery channel.

    Subclasses implement ``probe``, ``prepare``, and ``send_pin``. Transports
    that can read the target's lock-screen state (ADB, Manual) set
    ``can_detect_success = True``. Blind HID transports (Bluetooth, USB serial)
    leave it ``False`` and rely on operator confirmation or a verified ADB
    channel.
    """

    mode: str = "base"
    name: str = "Base transport"
    can_detect_success: bool = False
    interactive: bool = False

    @abstractmethod
    def probe(self) -> ProbeResult:
        """Check whether this channel is usable right now."""

    @abstractmethod
    def prepare(self) -> None:
        """Acquire resources and confirm the channel is ready for attempts."""

    @abstractmethod
    def send_pin(self, pin: str) -> AttemptResult:
        """Deliver ``pin`` to the target and report the observed outcome."""

    def confirm_success(self, pin: str, confirm_every: int = 1, index: int = 0) -> bool:
        """Ask the operator whether a blind attempt unlocked the phone.

        Args:
            pin: Candidate just submitted.
            confirm_every: Prompt every N attempts (1 = every attempt).
            index: Zero-based attempt counter for throttling prompts.

        Returns:
            True if the operator confirms the device is unlocked.
        """
        if index % max(1, confirm_every) != 0:
            return False
        print(f"  Candidate {pin} sent. Did the phone unlock? [y/N] ", end="", flush=True)
        try:
            answer = input().strip().lower()
        except EOFError:
            return False
        return answer in ("y", "yes")

    def close(self) -> None:
        """Release any open handles; subclasses override when needed."""
