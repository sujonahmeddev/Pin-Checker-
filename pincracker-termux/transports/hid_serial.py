"""Mode C: USB HID bridge commanded over serial with pyserial.

Topology (zero configuration on the target phone)::

    Termux phone --OTG--> USB-TTL serial adapter <--UART--> Pico/Pro Micro
                                                              |
                                                            USB HID
                                                              v
                                                        Target phone

The target sees only a standard USB HID keyboard, so USB Debugging is never
needed. ``firmware/pico_hid.py`` implements the device side of the protocol.
"""

from __future__ import annotations

import time
from typing import Optional

from config import (
    DEFAULT_SERIAL_BAUD,
    KNOWN_SERIAL_VID_PIDS,
    MODE_HID_SERIAL,
    SERIAL_PROBE_TIMEOUT,
    SERIAL_TIMEOUT,
)
from transports.base import AttemptResult, Outcome, ProbeResult, Transport

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover - pyserial is a required dependency
    serial = None
    list_ports = None


class SerialBridgeError(RuntimeError):
    """Raised when the HID bridge is missing or misbehaves."""


class HidSerialTransport(Transport):
    """Send newline-delimited commands to a microcontroller HID keyboard.

    Protocol (115200 8N1, LF terminated):
        ``PING``       -> ``PONG``
        ``VER``        -> ``VER:<string>``
        ``CLEAR``      -> ``OK`` (sends 16 backspaces)
        ``TYPE:<pin>`` -> ``OK`` (types digits then ENTER)
        ``WAKE``       -> ``OK`` (presses ENTER to wake the screen)

    Args:
        port: Explicit serial device path, or None to auto-detect.
        baud: Serial baud rate (must match the firmware).
        timeout: Read timeout in seconds.
        clear_first: Send CLEAR before every candidate.
    """

    mode = MODE_HID_SERIAL
    name = "USB HID Bridge (serial)"
    can_detect_success = False

    def __init__(
        self,
        port: Optional[str] = None,
        baud: int = DEFAULT_SERIAL_BAUD,
        timeout: float = SERIAL_TIMEOUT,
        clear_first: bool = True,
    ) -> None:
        self.port = port
        self.baud = baud
        self.timeout = timeout
        self.clear_first = clear_first
        self._handle: Optional[object] = None

    def list_ports(self) -> list[str]:
        """Return candidate serial device paths, known bridges first."""
        if list_ports is None:
            return []
        found = list(list_ports.comports())
        known = [
            p.device for p in found
            if p.vid is not None
            and p.pid is not None
            and (p.vid, p.pid) in KNOWN_SERIAL_VID_PIDS
        ]
        other = [
            p.device for p in found
            if p not in known and ("ttyACM" in p.device or "ttyUSB" in p.device
                                  or "cu.usb" in p.device)
        ]
        return known + other

    def _command(self, command: str, timeout: Optional[float] = None) -> str:
        """Write one command and return the firmware's response line."""
        if self._handle is None:
            raise SerialBridgeError("Serial bridge is not open; call prepare() first.")
        handle = self._handle
        handle.reset_input_buffer()  # type: ignore[attr-defined]
        handle.write((command + "\n").encode("ascii"))  # type: ignore[attr-defined]
        handle.flush()  # type: ignore[attr-defined]
        old_timeout = handle.timeout  # type: ignore[attr-defined]
        if timeout is not None:
            handle.timeout = timeout  # type: ignore[attr-defined]
        try:
            raw = handle.readline()  # type: ignore[attr-defined]
        finally:
            if timeout is not None:
                handle.timeout = old_timeout  # type: ignore[attr-defined]
        return raw.decode("utf-8", errors="replace").strip()

    def probe(self) -> ProbeResult:
        """Look for a serial bridge that answers PING with PONG."""
        if serial is None:
            return ProbeResult(
                mode=self.mode, name=self.name, available=False,
                detail="pyserial is not installed (pip install pyserial)",
                priority=90,
            )
        candidates = [self.port] if self.port else self.list_ports()
        if not candidates:
            return ProbeResult(
                mode=self.mode, name=self.name, available=False,
                detail="No USB serial bridge found. Connect Pico/Pro Micro to Termux "
                       "via OTG + USB-TTL adapter, or pass --serial-port.",
                priority=90,
            )
        for path in candidates:
            try:
                with serial.Serial(path, self.baud, timeout=SERIAL_PROBE_TIMEOUT) as handle:
                    handle.reset_input_buffer()
                    handle.write(b"PING\n")
                    handle.flush()
                    reply = handle.readline().decode("utf-8", errors="replace").strip()
                if reply == "PONG":
                    self.port = path
                    return ProbeResult(
                        mode=self.mode, name=self.name, available=True,
                        detail=f"{path} answered PONG ({self.baud} baud)",
                        priority=90,
                        extras={"port": path},
                    )
            except (OSError, serial.SerialException):
                continue
        return ProbeResult(
            mode=self.mode, name=self.name, available=False,
            detail=f"Serial port(s) {', '.join(candidates)} did not answer PONG. "
                   "Flash firmware/pico_hid.py and check UART wiring.",
            priority=90,
        )

    def prepare(self) -> None:
        """Open the serial port and verify the firmware handshake."""
        if serial is None:
            raise SerialBridgeError("pyserial is required for Mode C.")
        if not self.port:
            result = self.probe()
            if not result.available or not self.port:
                raise SerialBridgeError(result.detail)
        self._handle = serial.Serial(self.port, self.baud, timeout=self.timeout)
        if self._command("PING", timeout=SERIAL_PROBE_TIMEOUT) != "PONG":
            self.close()
            raise SerialBridgeError("HID bridge did not respond to PING with PONG.")

    def send_pin(self, pin: str) -> AttemptResult:
        """Ask the bridge to clear the pad and type ``pin`` + ENTER."""
        start = time.monotonic()
        try:
            if self.clear_first:
                reply = self._command("CLEAR")
                if reply != "OK":
                    return AttemptResult(
                        Outcome.ERROR, f"CLEAR failed: {reply}",
                        time.monotonic() - start,
                    )
            reply = self._command(f"TYPE:{pin}")
            if reply != "OK":
                return AttemptResult(
                    Outcome.ERROR, f"TYPE failed: {reply}",
                    time.monotonic() - start,
                )
            return AttemptResult(
                Outcome.FAILURE, "HID keystrokes sent (no target feedback)",
                time.monotonic() - start,
            )
        except (OSError, SerialBridgeError) as exc:
            return AttemptResult(Outcome.ERROR, str(exc), time.monotonic() - start)

    def close(self) -> None:
        """Close the serial handle if open."""
        if self._handle is not None:
            try:
                self._handle.close()  # type: ignore[attr-defined]
            except OSError:
                pass
            self._handle = None
