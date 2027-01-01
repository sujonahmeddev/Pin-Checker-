"""Transport plugins for PinCracker-Termux.

Each module exposes one :class:`~transports.base.Transport` implementation.
The search engine depends only on the abstract base class.
"""

from transports.adb import ADBTransport
from transports.base import AttemptResult, Outcome, ProbeResult, Transport
from transports.bluetooth import BluetoothHIDTransport
from transports.dry_run import DryRunTransport
from transports.hid_serial import HidSerialTransport
from transports.manual import ManualTransport

__all__ = [
    "ADBTransport",
    "AttemptResult",
    "BluetoothHIDTransport",
    "DryRunTransport",
    "HidSerialTransport",
    "ManualTransport",
    "Outcome",
    "ProbeResult",
    "Transport",
]
