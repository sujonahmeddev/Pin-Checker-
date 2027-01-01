"""Mode D: pure-software manual-assisted search.

No hardware or pairing is required. The engine generates a prioritized,
deduplicated, resumable candidate list and this transport displays each
candidate; the operator marks hit/miss interactively.
"""

from __future__ import annotations

from typing import Callable, Optional

from config import MODE_MANUAL
from transports.base import AttemptResult, Outcome, ProbeResult, Transport


class ManualTransport(Transport):
    """Display candidates and collect the operator's hit/miss verdict.

    Args:
        input_fn: Injectable input callable for tests (defaults to ``input``).
        output_fn: Injectable display callable (defaults to ``print``).
    """

    mode = MODE_MANUAL
    name = "Manual-assisted (software only)"
    can_detect_success = True
    interactive = True

    def __init__(
        self,
        input_fn: Optional[Callable[[str], str]] = None,
        output_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._input = input_fn or input
        self._output = output_fn or print

    def probe(self) -> ProbeResult:
        """Manual mode is always available — it needs no device."""
        return ProbeResult(
            mode=self.mode,
            name=self.name,
            available=True,
            detail="Always available: no hardware or Android settings required",
            priority=10,
        )

    def prepare(self) -> None:
        """No resources to acquire."""

    def send_pin(self, pin: str) -> AttemptResult:
        """Show ``pin`` and read the operator's verdict.

        Accepted answers: ``y``/``yes`` (success), ``n``/``no`` or bare Enter
        (failure), ``q``/``quit`` (abort via KeyboardInterrupt so state saves).
        """
        self._output(f"\n  >>> TRY PIN: {pin}\n")
        try:
            answer = self._input("  Unlocked? [y/N/q] ").strip().lower()
        except EOFError:
            raise KeyboardInterrupt from None
        if answer in ("q", "quit", "exit"):
            raise KeyboardInterrupt
        return AttemptResult(
            outcome=Outcome.SUCCESS if answer in ("y", "yes") else Outcome.FAILURE,
            detail="operator-confirmed" if answer in ("y", "yes") else "operator: miss",
        )
