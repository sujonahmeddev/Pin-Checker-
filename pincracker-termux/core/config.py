"""Default configuration and constants for PinCracker-Termux.

All values here can be overridden through command-line arguments in
``pincracker.py``. Keeping the defaults in one place makes the tool easy to
tune for different USB OTG / Android versions.
"""

from __future__ import annotations

from pathlib import Path

# Project root (the directory containing ``pincracker.py``).
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

APP_NAME: str = "PinCracker-Termux"
APP_VERSION: str = "1.0.0"

# Supported PIN lengths and defaults.
ALLOWED_PIN_LENGTHS: tuple[int, ...] = (4, 6, 8)
DEFAULT_PIN_LENGTH: int = 4
DEFAULT_DELAY: float = 1.2  # Seconds between attempts (UI settling time).
DEFAULT_SETTLE_DELAY: float = 0.35  # Seconds after ENTER before reading focus.

# Default file locations (relative paths are resolved against the CWD).
DEFAULT_DICTIONARY_PATH: Path = PROJECT_ROOT / "data" / "common_pins.json"
DEFAULT_LOG_PATH: Path = Path("pincracker.log")
DEFAULT_STATE_PATH: Path = Path("pincracker.state.json")

# ADB invocation / resilience settings.
DEFAULT_ADB_PATH: str = "adb"
ADB_COMMAND_TIMEOUT: float = 10.0  # Per-command timeout in seconds.
ADB_RETRY_ATTEMPTS: int = 3  # Retries for a single failing ADB command.
ADB_RETRY_BACKOFF: float = 1.0  # Base backoff in seconds (doubles per retry).
ADB_RECONNECT_DELAY: float = 2.0  # Pause before re-detecting a lost device.
MAX_CONSECUTIVE_ADB_FAILURES: int = 5  # Consecutive cycle failures before abort.

# Android keycodes used to drive the lock screen.
KEYCODE_POWER: int = 26
KEYCODE_ENTER: int = 66
KEYCODE_DPAD_CENTER: int = 23
KEYCODE_DEL: int = 67
KEYCODE_WAKEUP: int = 224
CLEAR_KEY_COUNT: int = 16  # Number of DEL keyevents sent before typing a PIN.
SWIPE_DURATION_MS: int = 250  # Duration of the optional "swipe up to unlock".

# Phase names used in logs, resume state, and the UI.
PHASE_DICTIONARY: str = "dictionary"
PHASE_BRUTEFORCE: str = "bruteforce"
PHASE_DONE: str = "done"

# Strings that indicate the keyguard / lock screen still owns input focus.
KEYGUARD_MARKERS: tuple[str, ...] = (
    "keyguard",
    "notification shade",
    "notificationshade",
    "lockscreen",
    "lock_screen",
    "statusbar",
)

# Only log timestamps in UTC ISO-8601 format for easy parsing.
LOG_TIMESTAMP_FORMAT: str = "%Y-%m-%dT%H:%M:%S%z"
