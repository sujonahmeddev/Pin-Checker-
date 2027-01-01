"""Mode A: full ADB automation for targets with USB Debugging enabled.

Handles ``adb devices``, ``adb shell get-state``, explicit unauthorized/offline
states, keyevent delivery, and keyguard-focus inspection. An "authorized but
locked" device is the normal operating state for this mode.
"""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass
from typing import Optional

from config import (
    ADB_BACKOFF,
    ADB_MAX_CONSECUTIVE_ERRORS,
    ADB_RECONNECT_DELAY,
    ADB_RETRIES,
    ADB_TIMEOUT,
    CLEAR_KEY_COUNT,
    DEFAULT_ADB_PATH,
    DEFAULT_SETTLE_DELAY,
    KEYCODE_DEL,
    KEYCODE_ENTER,
    KEYCODE_POWER,
    KEYCODE_WAKEUP,
    KEYGUARD_MARKERS,
    MODE_ADB,
    SWIPE_DURATION_MS,
)
from transports.base import AttemptResult, Outcome, ProbeResult, Transport


class ADBError(RuntimeError):
    """Raised when an ADB command or device check fails."""


@dataclass(frozen=True)
class WindowState:
    """Snapshot of the target's window and keyguard focus."""

    current_focus: str = ""
    focused_app: str = ""
    resumed_activity: str = ""
    keyguard_showing: Optional[bool] = None

    @property
    def focus_summary(self) -> str:
        """Return the most informative focus field for logging."""
        for value in (self.current_focus, self.resumed_activity, self.focused_app):
            if value and value.lower() != "null":
                return value
        return "unknown"


class ADBTransport(Transport):
    """Drive the lock screen with ``adb shell input`` commands.

    Args:
        adb_path: Path to the ``adb`` executable.
        serial: Optional device serial from ``adb devices``.
        command_timeout: Per-command timeout in seconds.
        retries: Extra attempts on transient transport failures.
        submit_key: ``KEYCODE_ENTER`` (66) or ``KEYCODE_DPAD_CENTER`` (23).
        swipe_to_unlock: Whether to swipe up after waking the display.
        settle_delay: Wait after ENTER before reading window focus.
    """

    mode = MODE_ADB
    name = "ADB (USB Debugging)"
    can_detect_success = True

    def __init__(
        self,
        adb_path: str = DEFAULT_ADB_PATH,
        serial: Optional[str] = None,
        command_timeout: float = ADB_TIMEOUT,
        retries: int = ADB_RETRIES,
        submit_key: int = KEYCODE_ENTER,
        swipe_to_unlock: bool = True,
        settle_delay: float = DEFAULT_SETTLE_DELAY,
    ) -> None:
        self.adb_path = adb_path
        self.serial = serial
        self.command_timeout = command_timeout
        self.retries = retries
        self.submit_key = submit_key
        self.swipe_to_unlock = swipe_to_unlock
        self.settle_delay = settle_delay
        self._screen_prepared = False
        self._display_size: Optional[tuple[int, int]] = None
        self.consecutive_errors = 0

    # ------------------------------------------------------------------
    # Low-level command execution
    # ------------------------------------------------------------------

    def _command(self, args: list[str]) -> list[str]:
        """Build an adb argv with the optional ``-s`` selector."""
        cmd = [self.adb_path]
        if self.serial:
            cmd.extend(["-s", self.serial])
        cmd.extend(args)
        return cmd

    def run(self, args: list[str], *, check: bool = True) -> str:
        """Run an ADB command with retry/backoff on transient errors.

        Args:
            args: Arguments passed after ``adb [-s serial]``.
            check: Raise :class:`ADBError` on non-zero exit when True.

        Returns:
            Standard output (or combined output when ``check=False``).
        """
        cmd = self._command(args)
        last_error: Optional[Exception] = None
        for attempt in range(1, self.retries + 2):
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=self.command_timeout,
                    check=False,
                )
            except FileNotFoundError as exc:
                raise ADBError(
                    f"adb executable not found ({self.adb_path}). "
                    "Install with: pkg install android-tools"
                ) from exc
            except subprocess.TimeoutExpired as exc:
                last_error = ADBError(f"ADB timed out: {' '.join(args)}")
                last_error.__cause__ = exc
            else:
                output = proc.stdout or ""
                combined = output + (proc.stderr or "")
                if proc.returncode == 0:
                    return output
                last_error = ADBError(f"ADB failed: {combined.strip()[:240]}")
                transient = any(
                    token in combined.lower()
                    for token in (
                        "device not found", "device offline", "offline",
                        "unauthorized", "transport", "daemon", "connection reset",
                    )
                )
                if not transient:
                    if check:
                        raise last_error
                    return combined
            if attempt <= self.retries:
                time.sleep(ADB_BACKOFF * (2 ** (attempt - 1)))
        if check:
            assert last_error is not None
            raise last_error
        return ""

    def shell(self, command: str, *, check: bool = True) -> str:
        """Execute ``adb shell <command>``."""
        return self.run(["shell", command], check=check)

    # ------------------------------------------------------------------
    # Detection & connection health
    # ------------------------------------------------------------------

    def list_devices(self) -> list[tuple[str, str]]:
        """Parse ``adb devices`` into ``[(serial, state), ...]``."""
        output = self.run(["devices"])
        devices: list[tuple[str, str]] = []
        for line in output.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2:
                devices.append((parts[0], parts[1]))
        return devices

    def get_state(self) -> str:
        """Return ``adb shell get-state`` (device / offline / unauthorized)."""
        return self.run(["shell", "get-state"], check=False).strip()

    def detect_device(self) -> str:
        """Select an authorized device serial and verify it with get-state."""
        devices = self.list_devices()
        available = [s for s, state in devices if state == "device"]
        detailed = ", ".join(f"{s} ({st})" for s, st in devices) or "none"

        if self.serial:
            state = self.get_state()
            if state != "device" or self.serial not in available:
                raise ADBError(
                    f"Device {self.serial} state is {state or 'missing'}; "
                    f"adb devices: {detailed}. Authorize USB Debugging on target."
                )
            return self.serial

        if not available:
            if any(st == "unauthorized" for _, st in devices):
                raise ADBError(
                    "Device connected but UNAUTHORIZED. Accept the "
                    "'Allow USB debugging?' prompt on the target phone."
                )
            raise ADBError(
                f"No authorized ADB device. Connected: {detailed}. "
                "If USB Debugging is OFF, use Mode C or Mode D."
            )

        self.serial = next((s for s in available if ":" not in s), available[0])
        if self.get_state() != "device":
            raise ADBError("get-state did not confirm 'device' for " + self.serial)
        return self.serial

    def probe(self) -> ProbeResult:
        """Probe ADB availability and report locked/unauthorized state."""
        try:
            serial = self.detect_device()
        except ADBError as exc:
            return ProbeResult(
                mode=self.mode, name=self.name, available=False,
                detail=str(exc), priority=100,
            )
        try:
            state = self.get_window_state()
            locked, reason = self.is_locked(state)
            status = "authorized, lock screen active" if locked else "authorized, unlocked"
        except ADBError:
            status = "authorized (focus unavailable)"
        return ProbeResult(
            mode=self.mode,
            name=self.name,
            available=True,
            detail=f"{serial} · {status}",
            priority=100,
            extras={"serial": serial},
        )

    def prepare(self) -> None:
        """Verify the device, cache display size, and print lock state."""
        self.detect_device()
        try:
            size = self.shell("wm size")
            match = re.search(r"(\d+)\s*x\s*(\d+)", size)
            if match:
                self._display_size = (int(match.group(1)), int(match.group(2)))
        except ADBError:
            self._display_size = (1080, 2400)
        state = self.get_window_state()
        locked, _ = self.is_locked(state)
        if not locked:
            raise ADBError(
                "Target reports NO active keyguard — it may already be unlocked."
            )
        self._screen_prepared = False
        self.consecutive_errors = 0

    # ------------------------------------------------------------------
    # Screen control
    # ------------------------------------------------------------------

    def is_screen_on(self) -> bool:
        """Check ``dumpsys power`` wakefulness."""
        output = self.shell("dumpsys power")
        if "mWakefulness=Awake" in output or "mWakefulness=Asleep" in output:
            return "mWakefulness=Awake" in output
        return "mScreenOn=true" in output

    def wake(self) -> None:
        """Wake the display only when asleep, avoiding power-toggle sleep."""
        if self.is_screen_on():
            return
        self.shell(f"input keyevent {KEYCODE_WAKEUP}")
        time.sleep(0.25)
        if not self.is_screen_on():
            self.shell(f"input keyevent {KEYCODE_POWER}")
            time.sleep(0.25)
        self._screen_prepared = False

    def swipe_up(self) -> None:
        """Swipe upward to reveal the PIN pad on modern lock screens."""
        width, height = self._display_size or (1080, 2400)
        x = width // 2
        self.shell(
            f"input swipe {x} {int(height * 0.82)} {x} {int(height * 0.22)} "
            f"{SWIPE_DURATION_MS}"
        )

    def get_window_state(self) -> WindowState:
        """Read window focus, resumed activity, and keyguard flag."""
        window = self.shell("dumpsys window")
        activity = self.shell("dumpsys activity activities", check=False)
        policy = self.shell("dumpsys window policy", check=False)

        def first(pattern: str, text: str) -> str:
            match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
            return match.group(1).strip() if match else ""

        keyguard: Optional[bool] = None
        match = re.search(r"isStatusBarKeyguard\s*=\s*(true|false)", policy + window)
        if match:
            keyguard = match.group(1).lower() == "true"
        else:
            kg = self.shell("dumpsys keyguard", check=False)
            m2 = re.search(r"\b(?:isShowing|mShowing)\s*=\s*(true|false)\b", kg)
            if m2:
                keyguard = m2.group(1).lower() == "true"

        return WindowState(
            current_focus=first(r"mCurrentFocus=([^\r\n]+)", window),
            focused_app=first(r"mFocusedApp=([^\r\n]+)", window),
            resumed_activity=first(
                r"(?:mResumedActivity|topResumedActivity)=([^\r\n]+)", activity
            ),
            keyguard_showing=keyguard,
        )

    @staticmethod
    def is_locked(state: WindowState) -> tuple[bool, str]:
        """Interpret a :class:`WindowState` as locked or unlocked."""
        if state.keyguard_showing is False:
            return False, "keyguard not showing"
        if state.keyguard_showing is True:
            return True, "keyguard still showing"
        for label, value in (
            ("focus", state.current_focus),
            ("resumed activity", state.resumed_activity),
            ("focused app", state.focused_app),
        ):
            if value and value.lower() != "null":
                low = value.lower()
                if any(m in low for m in KEYGUARD_MARKERS) or "com.android.systemui" in low:
                    return True, f"lock screen in {label}"
                return False, f"focus moved to {value}"
        return True, "no non-keyguard focus"

    # ------------------------------------------------------------------
    # Transport interface
    # ------------------------------------------------------------------

    def send_pin(self, pin: str) -> AttemptResult:
        """Wake, clear, type, submit, and detect whether the keyguard closed."""
        start = time.monotonic()
        try:
            self.wake()
            if self.swipe_to_unlock and not self._screen_prepared:
                self.swipe_up()
                self._screen_prepared = True
            clear_events = " ".join([str(KEYCODE_DEL)] * CLEAR_KEY_COUNT)
            self.shell(f"input keyevent {clear_events}")
            self.shell(f"input text {pin}")
            self.shell(f"input keyevent {self.submit_key}")
            if self.settle_delay > 0:
                time.sleep(self.settle_delay)
            state = self.get_window_state()
            locked, reason = self.is_locked(state)
            self.consecutive_errors = 0
            return AttemptResult(
                outcome=Outcome.FAILURE if locked else Outcome.SUCCESS,
                detail=f"{reason} ({state.focus_summary})",
                latency=time.monotonic() - start,
            )
        except ADBError as exc:
            self.consecutive_errors += 1
            if self.consecutive_errors >= ADB_MAX_CONSECUTIVE_ERRORS:
                raise
            time.sleep(ADB_RECONNECT_DELAY)
            try:
                self.detect_device()
                self._screen_prepared = False
            except ADBError:
                pass
            return AttemptResult(
                outcome=Outcome.ERROR,
                detail=str(exc),
                latency=time.monotonic() - start,
            )
