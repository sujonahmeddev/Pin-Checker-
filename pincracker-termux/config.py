"""Global defaults and tunable constants for PinCracker-Termux v2.

All values are plain constants so the CLI can override them without importing
UI or transport code. Units are seconds unless stated otherwise.
"""

from __future__ import annotations

from pathlib import Path

APP_NAME = "PinCracker-Termux"
APP_VERSION = "2.0.0"
PROJECT_ROOT = Path(__file__).resolve().parent

# Search configuration.
ALLOWED_LENGTHS = (4, 6, 8)
DEFAULT_LENGTH = 4
DEFAULT_DELAY = 1.2
DEFAULT_SETTLE_DELAY = 0.35
DEFAULT_PHASE_C_LIMIT = 5000
MAX_HISTORY_ENTRIES = 1000

# Mode identifiers.
MODE_ADB = "adb"
MODE_BLUETOOTH = "bluetooth"
MODE_HID_SERIAL = "hid-serial"
MODE_MANUAL = "manual"
MODE_DRY_RUN = "dry-run"
ALL_MODES = (MODE_ADB, MODE_BLUETOOTH, MODE_HID_SERIAL, MODE_MANUAL)

# Phase identifiers and display labels.
PHASE_WEIGHTED = "weighted"
PHASE_DICTIONARY = "dictionary"
PHASE_BRUTEFORCE = "bruteforce"
PHASE_DONE = "done"
PHASE_LABELS = {
    PHASE_WEIGHTED: "Phase C · Weighted",
    PHASE_DICTIONARY: "Phase A · Dictionary",
    PHASE_BRUTEFORCE: "Phase B · Exhaustive",
    PHASE_DONE: "Complete",
}

# Default paths.
DEFAULT_DICTIONARY = PROJECT_ROOT / "data" / "common_pins.json"
DEFAULT_LOG_PATH = Path("pincracker.jsonl")
DEFAULT_STATE_PATH = Path("pincracker.state.json")

# ADB settings.
DEFAULT_ADB_PATH = "adb"
ADB_TIMEOUT = 10.0
ADB_RETRIES = 3
ADB_BACKOFF = 1.0
ADB_RECONNECT_DELAY = 2.0
ADB_MAX_CONSECUTIVE_ERRORS = 5
KEYCODE_WAKEUP = 224
KEYCODE_POWER = 26
KEYCODE_ENTER = 66
KEYCODE_DPAD_CENTER = 23
KEYCODE_DEL = 67
CLEAR_KEY_COUNT = 16
SWIPE_DURATION_MS = 250
KEYGUARD_MARKERS = (
    "keyguard",
    "notification shade",
    "notificationshade",
    "lockscreen",
    "lock_screen",
    "statusbar",
)

# USB serial HID bridge settings.
DEFAULT_SERIAL_BAUD = 115200
SERIAL_TIMEOUT = 2.0
SERIAL_PROBE_TIMEOUT = 1.5
PICO_USB_VID_PID = (0x2E8A, 0x000A)
PRO_MICRO_USB_VID_PID = (0x2341, 0x8036)
KNOWN_SERIAL_VID_PIDS = (PICO_USB_VID_PID, PRO_MICRO_USB_VID_PID, (0x2341, 0x8037))

# Bluetooth HID settings.
BLE_HID_SERVICE_UUID = "00001812-0000-1000-8000-00805f9b34fb"
BLE_HID_REPORT_UUID = "00002a4d-0000-1000-8000-00805f9b34fb"
BLE_HID_CONTROL_UUID = "00002a4c-0000-1000-8000-00805f9b34fb"
BLE_HID_PROTOCOL_UUID = "00002a4e-0000-1000-8000-00805f9b34fb"
BLE_SCAN_TIMEOUT = 4.0
BLE_CONNECT_TIMEOUT = 8.0
# USB HID boot keyboard keycodes (HID Usage Page 0x07).
HID_KEYCODES = {
    "0": 0x27, "1": 0x1E, "2": 0x1F, "3": 0x20, "4": 0x21,
    "5": 0x22, "6": 0x23, "7": 0x24, "8": 0x25, "9": 0x26,
}
HID_ENTER = 0x28
HID_BACKSPACE = 0x2A

# Rate limiting and Android progressive lockout model.
# Android typically allows 5 attempts, then imposes 30 s, 60 s, 300 s, 900 s...
LOCKOUT_THRESHOLDS = (
    (5, 30.0),
    (10, 60.0),
    (15, 300.0),
    (20, 900.0),
    (30, 1800.0),
)
ADAPTIVE_BACKOFF_STEP = 0.15
MAX_ADAPTIVE_DELAY = 5.0

# Probe timeouts for the runtime detector.
PROBE_TIMEOUT = 5.0
