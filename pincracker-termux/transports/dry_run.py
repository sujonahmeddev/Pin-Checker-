"""Dry-run transport: simulates the complete pipeline without any hardware."""

from __future__ import annotations

from config import MODE_DRY_RUN
from transports.base import AttemptResult, Outcome, ProbeResult, Transport


class DryRunTransport(Transport):
    """Simulate PIN delivery and unlock detection for verifiable offline tests."""

    mode = MODE_DRY_RUN
    name = "Dry run (simulated)"
    can_detect_success = True

    def __init__(self, success_pin: str | None = None) -> None:
        self.success_pin = success_pin

    def probe(self) -> ProbeResult:
        """Always report ready."""
        return ProbeResult(
            mode=self.mode, name=self.name, available=True,
            detail="Simulation only — no ADB, Bluetooth, or serial I/O",
            priority=999,
        )

    def prepare(self) -> None:
        """No resources to acquire."""

    def send_pin(self, pin: str) -> AttemptResult:
        """Return SUCCESS when ``pin`` matches the configured simulation PIN."""
        success = self.success_pin is not None and pin == self.success_pin
        return AttemptResult(
            outcome=Outcome.SUCCESS if success else Outcome.FAILURE,
            detail="dry-run success" if success else "dry-run miss",
            latency=0.0,
        )
