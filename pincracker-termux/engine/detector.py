"""Runtime capability probing and mode recommendation.

Probes ADB, Bluetooth HID, and USB serial HID in order, then recommends the
highest-priority available channel. Manual mode is always the final fallback.
"""

from __future__ import annotations

from dataclasses import dataclass

from config import (
    MODE_ADB,
    MODE_BLUETOOTH,
    MODE_DRY_RUN,
    MODE_HID_SERIAL,
    MODE_MANUAL,
)
from transports.base import ProbeResult, Transport


@dataclass(frozen=True)
class DetectionReport:
    """Ordered probe results plus the selected mode."""

    results: tuple[ProbeResult, ...]
    recommended: str
    reason: str

    def get(self, mode: str) -> ProbeResult | None:
        """Return the probe result for ``mode``, if present."""
        for result in self.results:
            if result.mode == mode:
                return result
        return None


def build_transports(
    *,
    adb_path: str = "adb",
    adb_serial: str | None = None,
    submit_key: int = 66,
    no_swipe: bool = False,
    serial_port: str | None = None,
    ble_address: str | None = None,
    bt_classic: bool = False,
    dry_run_pin: str | None = None,
    manual_io: tuple | None = None,
) -> dict[str, Transport]:
    """Instantiate all four transport implementations.

    Args:
        dry_run_pin: When set, a dry-run transport simulates a successful PIN.
        manual_io: Optional ``(input_fn, output_fn)`` pair for manual mode.

    Returns:
        Mapping of mode identifier to Transport instance.
    """
    from transports.adb import ADBTransport
    from transports.bluetooth import BluetoothHIDTransport
    from transports.hid_serial import HidSerialTransport
    from transports.manual import ManualTransport

    manual_kwargs = {}
    if manual_io:
        manual_kwargs = {"input_fn": manual_io[0], "output_fn": manual_io[1]}

    transports: dict[str, Transport] = {
        MODE_ADB: ADBTransport(
            adb_path=adb_path,
            serial=adb_serial,
            submit_key=submit_key,
            swipe_to_unlock=not no_swipe,
        ),
        MODE_HID_SERIAL: HidSerialTransport(port=serial_port),
        MODE_BLUETOOTH: BluetoothHIDTransport(address=ble_address, classic=bt_classic),
        MODE_MANUAL: ManualTransport(**manual_kwargs),
    }
    if dry_run_pin is not None:
        from transports.dry_run import DryRunTransport
        transports[MODE_DRY_RUN] = DryRunTransport(success_pin=dry_run_pin)
    return transports


def detect_modes(transports: dict[str, Transport]) -> DetectionReport:
    """Probe every candidate transport and recommend the best available mode."""
    results = [transport.probe() for transport in transports.values()]
    available = sorted(
        (r for r in results if r.available), key=lambda r: -r.priority
    )
    if not available:
        return DetectionReport(
            results=tuple(results),
            recommended=MODE_MANUAL,
            reason="No hardware channel detected; manual-assisted mode always works.",
        )
    best = available[0]
    if best.mode == MODE_ADB:
        reason = (
            "USB Debugging is ON: full automation with automatic unlock detection."
        )
    elif best.mode == MODE_HID_SERIAL:
        reason = (
            "USB Debugging is not required: HID bridge delivers keystrokes with "
            "zero target-side configuration (operator confirms hits)."
        )
    elif best.mode == MODE_BLUETOOTH:
        reason = (
            "Bluetooth HID bridge reachable; pairing must be done from the lock "
            "screen (operator confirms hits)."
        )
    else:
        reason = "Software-only fallback; prioritized list with manual hit/miss."
    return DetectionReport(results=tuple(results), recommended=best.mode, reason=reason)
