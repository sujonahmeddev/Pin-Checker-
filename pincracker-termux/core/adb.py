"""ADB wrapper used to drive the target Android device's lock screen.

This module is deliberately isolated from the search logic: it only knows how
to run ``adb`` commands, wake the device, type digits, submit them, and inspect
the focused window to determine whether the keyguard was dismissed.
"""

from __future__ import annotations

import logging
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Optional

from . import config

logger = logging.getLogger(__name__)


class ADBError(RuntimeError):
    """Base exception for all ADB-related failures."""


class ADBNotFoundError(ADBError):
    """The ``adb`` executable could not be found."""


class ADBDeviceNotFoundError(ADBError):
    """No authorized USB-debugging device is connected."""


class ADBCommandError(ADBError):
    """An ADB command failed after all retries."""


class ADBTimeoutError(ADBError):
    """An ADB command exceeded its timeout."""


@dataclass(frozen=True)
class WindowState:
    """Snapshot of the target device's current window / activity focus."""

    current_focus: str = ""
    focused_app: str = ""
    resumed_activity: str = ""
    keyguard_showing: Optional[bool] = None
    raw_window: str = ""
    raw_activity: str = ""

    @property
    def focus_summary(self) -> str:
        """Return a short one-line description suitable for logging."""
        for candidate in (self.current_focus, self.resumed_activity, self.focused_app):
            if candidate and candidate.lower() != "null":
                return candidate
        return "unknown"


@dataclass(frozen=True)
class UnlockResult:
    """Outcome of a single PIN submission."""

    unlocked: bool
    focus: str
    reason: str


class ADBClient:
    """Thin, retry-capable wrapper around the Android Debug Bridge.

    Parameters
    ----------
    adb_path:
        Name or absolute path of the ``adb`` executable.
    serial:
        Optional device serial (from ``adb devices``). If omitted, the first
        connected device in state ``device`` is selected automatically.
    command_timeout:
        Timeout applied to each individual ADB invocation.
    retries:
        Number of extra attempts for transient ADB failures.
    retry_backoff:
        Initial delay between retries (doubled on each subsequent retry).
    submit_key:
        Keycode used to submit a PIN (``KEYCODE_ENTER`` or ``DPAD_CENTER``).
    swipe_to_unlock:
        Whether to perform a vertical swipe after waking the screen (needed
        on many modern Android builds to reveal the PIN pad).
    dry_run:
        When ``True``, no subprocesses are launched; attempts are simulated.
    dry_run_pin:
        Optional PIN that succeeds in dry-run mode (used by tests/demos).
    """

    def __init__(
        self,
        adb_path: str = config.DEFAULT_ADB_PATH,
        serial: Optional[str] = None,
        command_timeout: float = config.ADB_COMMAND_TIMEOUT,
        retries: int = config.ADB_RETRY_ATTEMPTS,
        retry_backoff: float = config.ADB_RETRY_BACKOFF,
        submit_key: int = config.KEYCODE_ENTER,
        swipe_to_unlock: bool = True,
        dry_run: bool = False,
        dry_run_pin: Optional[str] = None,
    ) -> None:
        self.adb_path = adb_path
        self.serial = serial
        self.command_timeout = command_timeout
        self.retries = retries
        self.retry_backoff = retry_backoff
        self.submit_key = submit_key
        self.swipe_to_unlock = swipe_to_unlock
        self.dry_run = dry_run
        self.dry_run_pin = dry_run_pin
        self._screen_ready = False
        self._screen_prepared = False
        self._display_size: Optional[tuple[int, int]] = None

    # ------------------------------------------------------------------
    # Low-level command execution
    # ------------------------------------------------------------------

    def _build_command(self, args: list[str]) -> list[str]:
        """Prepend the adb executable and optional ``-s <serial>`` selector."""
        command = [self.adb_path]
        if self.serial:
            command.extend(["-s", self.serial])
        command.extend(args)
        return command

    def run(
        self,
        args: list[str],
        *,
        check: bool = True,
        retries: Optional[int] = None,
    ) -> str:
        """Execute an ADB command with retry / backoff on transient errors.

        Returns combined stdout on success. Raises :class:`ADBError` subclasses
        when ``check`` is ``True`` and the command cannot be completed.
        """
        if self.dry_run:
            return ""

        command = self._build_command(args)
        attempts = 1 + (self.retries if retries is None else retries)
        last_error: Optional[Exception] = None

        for attempt in range(1, attempts + 1):
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=self.command_timeout,
                    check=False,
                )
            except FileNotFoundError as exc:
                raise ADBNotFoundError(
                    f"ADB executable not found: {self.adb_path!r}. "
                    "Install it with 'pkg install android-tools'."
                ) from exc
            except subprocess.TimeoutExpired:
                last_error = ADBTimeoutError(
                    f"ADB command timed out after {self.command_timeout}s: "
                    f"{' '.join(args)}"
                )
                logger.warning("%s (attempt %d/%d)", last_error, attempt, attempts)
            else:
                output = (result.stdout or "") + (result.stderr or "")
                if result.returncode == 0:
                    return result.stdout or ""
                last_error = ADBCommandError(
                    f"ADB command failed (exit {result.returncode}): "
                    f"{' '.join(args)} -> {output.strip()[:300]}"
                )
                # Only retry errors that are plausibly transient connection issues.
                transient = any(
                    token in output.lower()
                    for token in (
                        "device not found",
                        "device offline",
                        "offline",
                        "unauthorized",
                        "connection reset",
                        "broken pipe",
                        "no devices",
                        "daemon",
                        "transport",
                    )
                )
                if not transient:
                    if check:
                        raise last_error
                    return output
                logger.warning("%s (attempt %d/%d)", last_error, attempt, attempts)

            if attempt < attempts:
                time.sleep(self.retry_backoff * (2 ** (attempt - 1)))

        if check:
            assert last_error is not None
            raise last_error
        return ""

    def shell(self, command: str, **kwargs: object) -> str:
        """Run ``adb shell <command>`` and return stdout."""
        return self.run(["shell", command], **kwargs)  # type: ignore[arg-type]

    # ------------------------------------------------------------------
    # Device discovery & health checks
    # ------------------------------------------------------------------

    def list_devices(self) -> list[tuple[str, str]]:
        """Return ``[(serial, state), ...]`` from ``adb devices``."""
        output = self.run(["devices"])
        devices: list[tuple[str, str]] = []
        for line in output.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2:
                devices.append((parts[0], parts[1]))
        return devices

    def detect_device(self) -> str:
        """Find and store the serial of an authorized USB OTG device."""
        if self.dry_run:
            self.serial = self.serial or "dry-run-device"
            return self.serial

        devices = self.list_devices()
        available = [serial for serial, state in devices if state == "device"]

        if self.serial:
            if self.serial not in available:
                raise ADBDeviceNotFoundError(
                    f"Requested device {self.serial!r} is not available. "
                    f"Connected devices: {devices}"
                )
            return self.serial

        if not available:
            states = ", ".join(f"{s} ({st})" for s, st in devices) or "none"
            raise ADBDeviceNotFoundError(
                "No authorized ADB device found. Check the OTG cable and USB "
                "debugging authorization on the target phone. "
                f"adb devices reported: {states}"
            )

        # Prefer a physical USB serial over an emulator/network address.
        self.serial = next((s for s in available if ":" not in s), available[0])
        return self.serial

    def ensure_connected(self) -> None:
        """Verify the selected device responds to a shell command."""
        self.detect_device()
        if not self.dry_run:
            self.shell("echo ok")
        self._screen_ready = False
        self._screen_prepared = False

    def get_device_info(self) -> dict[str, str]:
        """Return model, Android version, and SDK level of the target device."""
        if self.dry_run:
            return {
                "model": "Simulated Device",
                "release": "14 (dry-run)",
                "sdk": "34",
            }
        props = {
            "model": "ro.product.model",
            "release": "ro.build.version.release",
            "sdk": "ro.build.version.sdk",
        }
        info: dict[str, str] = {}
        for label, prop in props.items():
            info[label] = self.shell(f"getprop {prop}").strip() or "unknown"
        return info

    # ------------------------------------------------------------------
    # Screen & keyguard manipulation
    # ------------------------------------------------------------------

    def is_screen_on(self) -> bool:
        """Return ``True`` if the target display is awake."""
        if self.dry_run:
            return True
        output = self.shell("dumpsys power")
        if "mWakefulness=Awake" in output or "mWakefulness=Asleep" in output:
            return "mWakefulness=Awake" in output
        return "mScreenOn=true" in output

    def wake(self) -> bool:
        """Wake the device without toggling an already-awake screen to sleep.

        Returns ``True`` if the display had to be woken (meaning the swipe
        overlay may need to be dismissed again).
        """
        if self.dry_run:
            return False
        woke = False
        if not self.is_screen_on():
            woke = True
            self.shell(f"input keyevent {config.KEYCODE_WAKEUP}")
            time.sleep(0.25)
        if not self.is_screen_on():
            self.shell(f"input keyevent {config.KEYCODE_POWER}")
            time.sleep(0.25)
        self._screen_ready = True
        if woke:
            self._screen_prepared = False
        return woke

    def _get_display_size(self) -> tuple[int, int]:
        """Read display resolution once, falling back to 1080x2400."""
        if self._display_size is not None:
            return self._display_size
        output = self.shell("wm size")
        match = re.search(r"(\d+)\s*x\s*(\d+)", output)
        self._display_size = (
            (int(match.group(1)), int(match.group(2))) if match else (1080, 2400)
        )
        return self._display_size

    def swipe_up_to_unlock(self) -> None:
        """Swipe upward to dismiss the "swipe to unlock" overlay."""
        if self.dry_run or not self.swipe_to_unlock:
            return
        width, height = self._get_display_size()
        x = width // 2
        y_start = int(height * 0.82)
        y_end = int(height * 0.22)
        self.shell(
            f"input swipe {x} {y_start} {x} {y_end} {config.SWIPE_DURATION_MS}"
        )

    def clear_input(self) -> None:
        """Erase any digits already typed on the PIN pad."""
        if self.dry_run:
            return
        keyevents = " ".join([str(config.KEYCODE_DEL)] * config.CLEAR_KEY_COUNT)
        self.shell(f"input keyevent {keyevents}")

    def type_pin(self, pin: str) -> None:
        """Type a numeric PIN via ``input text``."""
        if not pin.isdigit():
            raise ValueError(f"PIN must contain digits only: {pin!r}")
        if self.dry_run:
            return
        self.shell(f"input text {pin}")

    def submit(self) -> None:
        """Press ENTER (or DPAD_CENTER) to submit the typed PIN."""
        if self.dry_run:
            return
        self.shell(f"input keyevent {self.submit_key}")

    # ------------------------------------------------------------------
    # Focus inspection / unlock detection
    # ------------------------------------------------------------------

    @staticmethod
    def _first_match(pattern: str, text: str) -> str:
        """Return the first capture group of ``pattern`` or an empty string."""
        match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        return match.group(1).strip() if match else ""

    def get_window_state(self) -> WindowState:
        """Query ``dumpsys window`` and ``dumpsys activity activities``."""
        if self.dry_run:
            return WindowState(current_focus="com.android.keyguard/Keyguard")

        window_output = self.shell("dumpsys window")
        activity_output = self.shell("dumpsys activity activities", check=False)

        current_focus = self._first_match(
            r"mCurrentFocus=([^\r\n]+)", window_output
        )
        focused_app = self._first_match(
            r"mFocusedApp=([^\r\n]+)", window_output
        )
        resumed_activity = self._first_match(
            r"(?:mResumedActivity|topResumedActivity)=([^\r\n]+)", activity_output
        )

        keyguard_showing: Optional[bool] = None
        policy_output = self.shell("dumpsys window policy", check=False)
        for text in (policy_output, window_output):
            match = re.search(r"isStatusBarKeyguard\s*=\s*(true|false)", text)
            if match:
                keyguard_showing = match.group(1).lower() == "true"
                break
        if keyguard_showing is None:
            keyguard_output = self.shell("dumpsys keyguard", check=False)
            match = re.search(r"\b(?:isShowing|mShowing)\s*=\s*(true|false)\b", keyguard_output)
            if match:
                keyguard_showing = match.group(1).lower() == "true"

        return WindowState(
            current_focus=current_focus,
            focused_app=focused_app,
            resumed_activity=resumed_activity,
            keyguard_showing=keyguard_showing,
            raw_window=window_output,
            raw_activity=activity_output,
        )

    @staticmethod
    def _has_keyguard_marker(text: str) -> bool:
        """Check whether a focus string mentions the keyguard / lock screen."""
        lowered = text.lower()
        return any(marker in lowered for marker in config.KEYGUARD_MARKERS)

    @classmethod
    def is_locked(cls, state: WindowState) -> tuple[bool, str]:
        """Interpret a :class:`WindowState` as locked or unlocked.

        Returns ``(is_locked, reason)``. The keyguard flag from ``dumpsys
        keyguard`` / ``dumpsys window policy`` is trusted first; otherwise the
        focused window and resumed activity are inspected. Unknown/empty focus
        is treated conservatively as locked to avoid false positives.
        """
        if state.keyguard_showing is False:
            return False, "keyguard not showing"
        if state.keyguard_showing is True:
            return True, "keyguard still showing"

        focus = state.current_focus
        if focus and focus.lower() != "null":
            if cls._has_keyguard_marker(focus) or "com.android.systemui" in focus.lower():
                return True, f"focus still on lock screen ({focus})"
            return False, f"focus moved to {focus}"

        for label, value in (
            ("resumed activity", state.resumed_activity),
            ("focused app", state.focused_app),
        ):
            if value and value.lower() != "null":
                if cls._has_keyguard_marker(value) or "com.android.systemui" in value.lower():
                    return True, f"{label} still on lock screen ({value})"
                return False, f"{label} is {value}"

        return True, "no non-keyguard window focus detected"

    def detect_unlock(self, settle_delay: float = config.DEFAULT_SETTLE_DELAY) -> UnlockResult:
        """Wait briefly, then determine whether the lock screen was dismissed."""
        if settle_delay > 0 and not self.dry_run:
            time.sleep(settle_delay)
        state = self.get_window_state()
        if self.dry_run:
            unlocked = self.dry_run_pin is not None
            return UnlockResult(
                unlocked=unlocked,
                focus="com.android.launcher3/.Launcher" if unlocked else state.focus_summary,
                reason="dry-run simulation",
            )
        locked, reason = self.is_locked(state)
        return UnlockResult(unlocked=not locked, focus=state.focus_summary, reason=reason)

    # ------------------------------------------------------------------
    # Combined attempt
    # ------------------------------------------------------------------

    def attempt_pin(
        self,
        pin: str,
        *,
        settle_delay: float = config.DEFAULT_SETTLE_DELAY,
        clear_first: bool = True,
        prepare_screen: bool = True,
    ) -> UnlockResult:
        """Perform a full PIN attempt and return the unlock detection result.

        Steps: wake/swipe -> clear input -> type digits -> submit -> inspect
        focused window. Screen preparation can be skipped after the first
        attempt because the display normally stays awake during the run.
        """
        if prepare_screen:
            self.wake()
            if not self._screen_prepared:
                self.swipe_up_to_unlock()
                self._screen_prepared = True
        if clear_first:
            self.clear_input()
        self.type_pin(pin)
        self.submit()
        return self.detect_unlock(settle_delay=settle_delay)
