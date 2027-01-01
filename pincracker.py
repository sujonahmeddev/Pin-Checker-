#!/usr/bin/env python3
"""PinCracker-Termux: single-file, offline, resumable PIN recovery for Termux.

Runs on your primary Android phone and tests numeric PINs against your own
secondary phone over USB OTG. Works with USB Debugging ON (ADB), OFF (Bluetooth
HID / USB HID bridge), or with no hardware at all (manual-assisted).

Everything lives in this one file so it cannot break due to import paths when
cloned into an arbitrary directory on Termux. Only the terminal UI (rich),
serial bridge (pyserial), and Bluetooth HID (bleak) are optional.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib.util
import io
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
try:
    import termios
    import tty
except ImportError:  # Windows: single-key input is unavailable; waiting still works
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

# ===== CONFIG =====

APP_NAME = "PinCracker-Termux"
VERSION = "3.2.0"
LENGTHS = (4, 6, 8)
MODES = ("auto", "adb", "ble-hid", "usb-hid", "manual")

# Paths are anchored to this file, so `python pincracker.py` works from any cwd.
BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / "state"
LOGS_DIR = BASE_DIR / "logs"
STATE_FILE = STATE_DIR / "session.json"
LOG_FILE = LOGS_DIR / "attempts.jsonl"
DRY_LOG_FILE = LOGS_DIR / "dry-run.jsonl"

# Cable watcher (auto-detect on plug-in).
WATCH_INTERVAL = 1.0          # seconds between polls (also the debounce unit)
PROBE_TIMEOUT = 3.0           # timeout for each external probe command
SYSFS_USB = Path("/sys/bus/usb/devices")
USB_NODE_RE = re.compile(r"^\d+-[\d.]+$")   # device nodes, not root hubs/interfaces

DEFAULT_DELAY = 1.2
DEFAULT_STRATEGY = "full"
DEFAULT_LENGTH = 4
ADB_TIMEOUT = 8.0
ADB_RETRIES = 3
ADB_BACKOFF = 1.0
CLEAR_KEY_COUNT = 16
KEYCODE_WAKEUP = 224
KEYCODE_POWER = 26
KEYCODE_ENTER = 66
KEYCODE_DPAD_CENTER = 23
KEYCODE_DEL = 67
KEYGUARD_MARKERS = ("keyguard", "notification shade", "notificationshade",
                    "lockscreen", "lock_screen", "statusbar")
SERIAL_BAUD = 115200
BLE_HID_SERVICE = "00001812-0000-1000-8000-00805f9b34fb"
BLE_HID_REPORT = "00002a4d-0000-1000-8000-00805f9b34fb"
BLE_HID_PROTOCOL = "00002a4e-0000-1000-8000-00805f9b34fb"
HID_DIGITS = {"0": 0x27, "1": 0x1E, "2": 0x1F, "3": 0x20, "4": 0x21,
              "5": 0x22, "6": 0x23, "7": 0x24, "8": 0x25, "9": 0x26}
HID_ENTER = 0x28
HID_BACKSPACE = 0x2A
LOCKOUT_WARN_EVERY = 25
CABLE_MODES = ("adb", "usb-hid")  # modes whose channel is the physical cable

# Category justification (why humans actually choose these PINs):
#   repeated       - minimum memory load ("0000", "121212", "11111111")
#   sequential     - easy finger runs ("1234", "4321", "12345678")
#   keypad-pattern - geometric shapes on the 3x4 keypad ("2580", "8520")
#   date-based     - birth years and MMDD / YYYYMMDD anniversaries ("1998")
COMMON_PINS: dict[int, dict[str, list[str]]] = {
    4: {
        "repeated": ["0000", "1111", "2222", "3333", "4444", "5555", "6666",
                     "7777", "8888", "9999", "1212", "0101", "1010", "2323",
                     "1122", "1001", "1314"],
        "sequential": ["1234", "4321", "1112", "1231", "0123", "1345", "2345"],
        "keypad-pattern": ["2580", "8520", "1004", "1357", "2468", "8642", "7531",
                           "1379", "9753", "0369"],
        "date-based": ["1998", "2000", "2024", "1987", "1995", "1990", "1999",
                       "2001", "2010", "2015", "2020"],
    },
    6: {
        "repeated": ["000000", "111111", "696969", "121212", "101010", "202020",
                     "191919", "232323", "222222", "333333", "123123", "010101"],
        "sequential": ["123456", "654321", "112233", "123321", "161718", "010203"],
        "keypad-pattern": ["258080", "111222", "222333", "456456", "135790",
                           "159753", "246810"],
        "date-based": ["199001", "199801", "200001", "202401", "010198", "010100"],
    },
    8: {
        "repeated": ["00000000", "11111111", "12121212", "20202020", "10101010",
                     "22222222", "99999999", "11223344"],
        "sequential": ["12345678", "87654321", "12341234", "11122233", "12344321"],
        "keypad-pattern": ["25802580", "85208520", "13572468", "24681357"],
        "date-based": ["19981998", "19051905", "20002000", "20242024", "01011998",
                       "01012024"],
    },
}

# Optional dependencies — the app works even when none of these are installed.
try:
    from rich import box as rich_box
    from rich.align import Align
    from rich.console import Console, Group
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    HAS_RICH = True
except ImportError:
    HAS_RICH = False

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None

try:
    from bleak import BleakClient, BleakScanner
except ImportError:
    BleakClient = None
    BleakScanner = None

try:
    import bluetooth as pybluez
except ImportError:
    pybluez = None


def now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S%z")


def format_duration(seconds: float) -> str:
    """Format a duration in seconds as a short human-readable string."""
    seconds = max(0.0, seconds)
    if seconds < 60:
        return f"{seconds:.0f}s"
    mins, secs = divmod(int(seconds), 60)
    hours, mins = divmod(mins, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {mins}m"
    return f"{mins}m {secs}s"


def dictionary_pins(length: int) -> list[str]:
    """Return deduplicated Phase A candidates in category order."""
    seen: set[str] = set()
    pins: list[str] = []
    for category in ("repeated", "sequential", "keypad-pattern", "date-based"):
        for pin in COMMON_PINS.get(length, {}).get(category, []):
            if len(pin) == length and pin.isdigit() and pin not in seen:
                seen.add(pin)
                pins.append(pin)
    return pins


def pin_at(index: int, length: int) -> str:
    """Map exhaustive index ``index`` to its zero-padded ``length``-digit PIN.

    f"{i:0{n}d}" is a bijection from [0, 10**n) onto all n-digit strings, so
    every combination is reachable exactly once and resume is O(1).
    """
    if not 0 <= index < 10 ** length:
        raise IndexError(f"Index {index} out of range for {length} digits")
    return f"{index:0{length}d}"


# ===== UI =====

MAX_WIDTH = 60          # widest layout; fits a portrait phone screen
MILESTONE_EVERY = 100   # "still searching" line every N attempts
BAR_WIDTH = 26

ANSI = {
    "success": "\x1b[1;32m", "progress": "\x1b[33m", "warn": "\x1b[33m",
    "failure": "\x1b[1;31m", "info": "\x1b[36m", "mode": "\x1b[1;35m",
    "bright": "\x1b[1;92m", "reset": "\x1b[0m",
}
RICH_STYLE = {
    "success": "bold green", "progress": "yellow", "warn": "yellow",
    "failure": "bold red", "info": "cyan", "mode": "bold magenta",
}
SYMBOLS_UNICODE = {"success": "✓", "failure": "✗", "warn": "!", "mode": "»", "info": "·"}
SYMBOLS_ASCII = {"success": "[OK]", "failure": "[FAIL]", "warn": "[!]", "mode": ">", "info": "-"}

# Three rows of block digits, three columns each. The ASCII twin is used on
# terminals that cannot print box-drawing characters.
BIG_FONT_UNICODE = {
    "0": ("┌─┐", "│ │", "└─┘"), "1": (" ╷ ", " │ ", " ┴ "), "2": ("┌─┐", "┌─┘", "└─┘"),
    "3": ("╶─┐", " ─┤", "╶─┘"), "4": ("╷ ╷", "└─┤", "  ╵"), "5": ("┌─┘", "└─┐", "└─┘"),
    "6": ("┌─┐", "├─┐", "└─┘"), "7": ("┌─┐", "  │", "  ╵"), "8": ("┌─┐", "├─┤", "└─┘"),
    "9": ("┌─┐", "└─┤", "╶─┘"),
}
BIG_FONT_ASCII = {
    "0": (" _ ", "| |", "|_|"), "1": ("   ", " | ", " | "), "2": (" _ ", " _|", "|_ "),
    "3": (" _ ", " _|", " _|"), "4": ("   ", "|_|", "  |"), "5": (" _ ", "|_ ", " _|"),
    "6": (" _ ", "|_ ", "|_|"), "7": (" _ ", "  |", "  |"), "8": (" _ ", "|_|", "|_|"),
    "9": (" _ ", "|_|", " _|"),
}


def want_color(no_color: bool) -> bool:
    """Return True when ANSI colors should be used (honours NO_COLOR)."""
    return not no_color and not os.environ.get("NO_COLOR") and sys.stdout.isatty()


def utf8_terminal() -> bool:
    """Return True when stdout can print box-drawing characters."""
    return "utf" in (getattr(sys.stdout, "encoding", None) or "").lower()


def big_pin_lines(pin: str, unicode_ok: bool = True) -> list[str]:
    """Render a PIN as three rows of block digits (at most 31 columns)."""
    font = BIG_FONT_UNICODE if unicode_ok else BIG_FONT_ASCII
    return [" ".join(font[digit][row] for digit in pin) for row in range(3)]


def phase_label(phase: str) -> str:
    """Return the human-readable name of a search phase."""
    names = {"dictionary": "Phase A - dictionary", "exhaustive": "Phase B - exhaustive"}
    return names.get(phase, phase or "-")


def clip(text: str, limit: int) -> str:
    """Shorten ``text`` to at most ``limit`` characters."""
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "~"


@dataclass(frozen=True)
class SuccessInfo:
    """Everything the success screen needs to celebrate a found PIN."""

    pin: str
    mode: str
    pin_length: int
    attempts: int          # total attempts in the session
    run_attempts: int      # attempts made in this run
    elapsed: float         # active seconds in this run (pauses excluded)
    phase: str
    transport_errors: int


def success_stats(info: SuccessInfo) -> list[tuple[str, str]]:
    """Return the celebration statistics as ``(label, value)`` rows.

    The delivery success rate is attempts that reached the target divided by
    attempts plus transport errors; errors are retried and not counted as tries.
    """
    avg = info.elapsed / info.run_attempts if info.run_attempts else 0.0
    handled = info.attempts + info.transport_errors
    rate = 100.0 * info.attempts / handled if handled else 100.0
    return [
        ("Winning PIN", info.pin),
        ("Total attempts", str(info.attempts)),
        ("Elapsed (this run)", format_duration(info.elapsed)),
        ("Avg per attempt", f"{avg:.2f} s"),
        ("Found in", phase_label(info.phase)),
        ("Delivery success rate", f"{rate:.1f}%"),
    ]


def summary_rows(summary: dict[str, Any]) -> list[tuple[str, str]]:
    """Return the saved session summary as ``(label, value)`` rows."""
    return [
        ("Timestamp", str(summary.get("timestamp", "-"))),
        ("Mode", str(summary.get("mode", "-"))),
        ("Digit length", str(summary.get("digit_length", "-"))),
        ("Attempts", str(summary.get("attempts", "-"))),
        ("Duration", str(summary.get("duration", "-"))),
    ]


class PlainUI:
    """Stdlib-only UI with ASCII borders and optional ANSI colors.

    This is also the base class of RichUI, so both renderings share one
    interface and the engine never depends on ``rich``.
    """

    name = "plain"

    def __init__(self, color: bool = False, unicode_ok: bool = False) -> None:
        self.color = color
        self.unicode_ok = unicode_ok
        self._last_printed = -1

    def paint(self, text: str, style: str = "info") -> str:
        """Wrap ``text`` in the ANSI code for ``style`` when colors are on."""
        code = ANSI.get(style) if self.color else None
        return f"{code}{text}{ANSI['reset']}" if code else text

    def symbol(self, style: str) -> str:
        """Return the status glyph for ``style`` (ASCII-safe when needed)."""
        table = SYMBOLS_UNICODE if self.unicode_ok else SYMBOLS_ASCII
        return table.get(style, "")

    def _row(self, text: str, inner: int, style: str = "info", center: bool = False,
             content_style: Optional[str] = None) -> str:
        content = clip(text, inner)
        content = content.center(inner) if center else content.ljust(inner)
        if content_style:
            content = self.paint(content, content_style)
        bar = self.paint("|", style)
        return f"{bar} {content} {bar}"

    def box(self, title: str, lines: Iterable[str], style: str = "info",
            width: int = MAX_WIDTH, center: bool = False) -> None:
        """Print a bordered block that never exceeds ``width`` columns."""
        inner = width - 4
        body: list[str] = []
        for line in lines:
            body.extend(textwrap.wrap(line, inner) or [""])
        edge = self.paint("+" + "-" * (width - 2) + "+", style)
        print(edge)
        if title:
            print(self._row(title, inner, style, center=True))
            print(self.paint("+" + "-" * (width - 2) + "+", style))
        for line in body:
            print(self._row(line, inner, style, center))
        print(edge, flush=True)

    def banner(self) -> None:
        """Print the application title block."""
        self.box(f"{APP_NAME}  v{VERSION}", ["Single-file - offline - resumable"],
                 "info", width=44, center=True)

    def say(self, text: str, style: str = "info") -> None:
        """Print one styled line, wrapped to the phone width."""
        sym = self.symbol(style)
        prefix = f"{sym} " if sym else ""
        for line in textwrap.wrap(prefix + text, MAX_WIDTH) or [""]:
            print(self.paint(line, style), flush=True)

    def panel(self, title: str, lines: Iterable[str], style: str = "info") -> None:
        """Print a bordered block of lines."""
        self.box(title, lines, style)

    def table(self, title: str, headers: list[str], rows: list[list[str]]) -> None:
        """Print an aligned table that fits the phone width."""
        cols = len(headers)
        cell_max = max(6, (MAX_WIDTH - 2 - 2 * (cols - 1)) // cols)
        heads = [clip(str(h), cell_max) for h in headers]
        cells = [[clip(str(c), cell_max) for c in row] for row in rows]
        widths = [max([len(heads[i])] + [len(row[i]) for row in cells]) for i in range(cols)]
        print(self.paint(title, "info"))
        print(("  ".join(h.ljust(widths[i]) for i, h in enumerate(heads))).rstrip())
        print("  ".join("-" * widths[i] for i in range(cols)))
        for row in cells:
            print(("  ".join(c.ljust(widths[i]) for i, c in enumerate(row))).rstrip())
        print(flush=True)

    def progress_start(self, total: int, done: int = 0, label: str = "") -> None:
        """Announce the start of a search."""
        self._last_printed = done
        self.say(f"Starting: {done}/{total} candidates ({label})", "progress")

    def progress_update(self, done: int, total: int, label: str, pin: str, eta: float,
                        elapsed: float = 0.0, rate: float = 0.0) -> None:
        """Print a progress line every 20 attempts (no screen flooding)."""
        if done - self._last_printed >= 20 or done == total:
            self._last_printed = done
            pct = (done / total * 100) if total else 0.0
            short = label.split(" · ")[0]  # "Phase A" / "Phase B" keeps the line short
            self.say(f"{short} {done}/{total} ({pct:.1f}%) PIN {pin} "
                     f"ETA {format_duration(eta)}", "progress")

    def progress_stop(self) -> None:
        """Nothing to tear down in plain mode."""

    def rule(self, text: str) -> None:
        """Print a centred section rule no wider than MAX_WIDTH."""
        print(self.paint(f"--- {text} ".ljust(MAX_WIDTH, "-")[:MAX_WIDTH], "cyan"))

    def clear(self) -> None:
        """Clear the terminal so only the current screen is visible (ANSI)."""
        print("\033[2J\033[H", end="", flush=True)

    def icon(self, name: str) -> str:
        """Return a title prefix; emoji are skipped to keep column widths exact."""
        return ""

    def wait_view(self) -> "PlainWaitView":
        """Return the in-place view used by the connection-wait screen."""
        return PlainWaitView(tty=sys.stdout.isatty(), unicode_ok=self.unicode_ok)

    def milestone(self, attempts: int, label: str) -> None:
        """Print the small success-lite confirmation line."""
        self.say(f"{attempts} attempts - still searching ({label})", "success")

    def success(self, info: SuccessInfo) -> None:
        """Print the PIN FOUND celebration in ASCII."""
        inner = MAX_WIDTH - 4
        edge = self.paint("+" + "=" * (MAX_WIDTH - 2) + "+", "success")
        print(edge)
        print(self._row(f"{self.symbol('success')} P I N   F O U N D",
                        inner, "success", True, "bright"))
        print(self._row("", inner, "success"))
        for line in big_pin_lines(info.pin, self.unicode_ok):
            print(self._row(line, inner, "success", True, "bright"))
        print(self._row("", inner, "success"))
        for label, value in success_stats(info):
            print(self._row(f"{label:<22}{value}", inner, "success"))
        print(edge, flush=True)

    def ask(self, prompt: str, default: str = "", eof_raises: bool = False) -> str:
        """Prompt the user; return ``default`` on empty input or EOF.

        Ctrl+C always propagates as KeyboardInterrupt so the engine can save.
        """
        try:
            answer = input(prompt).strip()
        except EOFError:
            if eof_raises:
                raise
            return default
        return answer or default

    def summary(self, found: bool, pin: Optional[str], rows: list[tuple[str, str]]) -> None:
        """Print the final outcome and statistics for a run that did not succeed."""
        self.panel("RUN SUMMARY", [f"{k}: {v}" for k, v in rows],
                   "success" if found else "failure")
        self.say("No match yet — run ./run.sh --resume to keep searching.", "failure")


BaseUI = PlainUI  # name used by type hints across the file

if HAS_RICH:
    class RichWaitView:
        """Live panel for the connection wait: redrawn in place, never flickers."""

        def __init__(self, console: Console) -> None:
            self.live = Live(Text(""), console=console, refresh_per_second=4,
                             transient=False, auto_refresh=False)
            self.started = False
            self._last: list[str] = []

        def draw(self, lines: list[str]) -> None:
            """Update the panel; refresh only when the text actually changed."""
            if lines == self._last:
                return
            self._last = list(lines)
            panel = Panel(Text("\n".join(lines)), title="CONNECTION WAIT", title_align="left",
                          border_style="cyan", width=self.live.console.width,
                          box=rich_box.ROUNDED)
            if not self.started:
                self.live.start()
                self.started = True
            self.live.update(panel, refresh=True)

        def close(self) -> None:
            """Stop the live display and keep the last frame on screen."""
            if self.started:
                self.live.stop()
                self.started = False

    class RichUI(PlainUI):
        """Rich-powered UI: panels, tables, a Live progress display, and colors."""

        name = "rich"

        def __init__(self, color: bool = True) -> None:
            super().__init__(color=color, unicode_ok=True)
            self.width = MAX_WIDTH
            self.console = Console(width=self.width, highlight=False, emoji=False,
                                   color_system="standard" if color else None)
            self._live: Optional[Live] = None
            self._state: dict[str, Any] = {}

        def banner(self) -> None:
            title = Text.assemble((APP_NAME, "bold white"), f"  v{VERSION}")
            self.console.print(Panel(Align.center(title),
                                     subtitle="Single-file · offline · resumable",
                                     border_style="cyan", width=self.width,
                                     box=rich_box.ROUNDED))

        def say(self, text: str, style: str = "info") -> None:
            sym = self.symbol(style)
            self.console.print(Text(f"{sym} {text}" if sym else text,
                                    style=RICH_STYLE.get(style, "cyan")))

        def panel(self, title: str, lines: Iterable[str], style: str = "info") -> None:
            wrapped = [w for line in lines for w in (textwrap.wrap(line, self.width - 4) or [""])]
            body = Group(*[Text(line) for line in wrapped])
            self.console.print(Panel(body, title=title, title_align="left",
                                     border_style=RICH_STYLE.get(style, "cyan"),
                                     width=self.width, box=rich_box.ROUNDED))

        def table(self, title: str, headers: list[str], rows: list[list[str]]) -> None:
            table = Table(title=title, width=self.width, box=rich_box.ROUNDED,
                          header_style="bold cyan", border_style="cyan")
            for header in headers:
                table.add_column(header, overflow="fold")
            for row in rows:
                table.add_row(*[str(cell) for cell in row])
            self.console.print(table)

        def _render(self) -> Panel:
            s = self._state
            total = max(1, s["total"])
            pct = min(1.0, s["done"] / total)
            filled = int(BAR_WIDTH * pct)
            bar = Text.assemble(("█" * filled, "yellow"),
                                ("░" * (BAR_WIDTH - filled), "dim"),
                                f"  {pct * 100:5.1f}%")
            grid = Table.grid(padding=(0, 2))
            grid.add_column(style="cyan", no_wrap=True)
            grid.add_column(style="bold", no_wrap=True)
            grid.add_column(style="cyan", no_wrap=True)
            grid.add_column(style="bold", no_wrap=True)
            rate = f"{s['rate']:.2f} s/try" if s["rate"] else "-"
            grid.add_row("Attempts", str(s["done"]), "Elapsed", format_duration(s["elapsed"]))
            grid.add_row("Rate", rate, "Current PIN", s["pin"])
            grid.add_row("ETA", format_duration(s["eta"]), "Phase",
                         s["label"].replace("Phase ", ""))
            body = Group(Text(s["label"], style="bold yellow"), bar, Text(""), grid)
            return Panel(body, title="Search", title_align="left", border_style="yellow",
                         width=self.width, box=rich_box.ROUNDED)

        def wait_view(self) -> "RichWaitView":
            """Return a rich Live view for the connection-wait screen."""
            return RichWaitView(self.console)

        def progress_start(self, total: int, done: int = 0, label: str = "") -> None:
            self._state = {"total": total, "done": done, "label": label or "search",
                           "pin": "-", "elapsed": 0.0, "rate": 0.0, "eta": 0.0}
            self._live = Live(self._render(), console=self.console,
                              refresh_per_second=4, transient=False)
            self._live.start()

        def progress_update(self, done: int, total: int, label: str, pin: str, eta: float,
                            elapsed: float = 0.0, rate: float = 0.0) -> None:
            self._state.update(total=total, done=done, label=label, pin=pin,
                               eta=eta, elapsed=elapsed, rate=rate)
            if self._live is not None:
                self._live.update(self._render())

        def progress_stop(self) -> None:
            if self._live is not None:
                self._live.stop()
                self._live = None
                self.console.line()

        def success(self, info: SuccessInfo) -> None:
            heading = Text(f"{self.symbol('success')} P I N   F O U N D",
                           style="bold bright_green", justify="center")
            big = Text("\n".join(big_pin_lines(info.pin, True)),
                       style="bold bright_green", justify="center")
            grid = Table.grid(padding=(0, 2))
            grid.add_column(style="cyan", no_wrap=True)
            grid.add_column(style="bold")
            for label, value in success_stats(info):
                grid.add_row(label, value)
            body = Group(heading, Text(""), big, Text(""), grid)
            self.console.print(Panel(body, title="SUCCESS", title_align="center",
                                     border_style="bright_green", width=self.width,
                                     box=rich_box.DOUBLE))

        def ask(self, prompt: str, default: str = "", eof_raises: bool = False) -> str:
            try:
                answer = self.console.input(Text(prompt, style="cyan")).strip()
            except EOFError:
                if eof_raises:
                    raise
                return default
            return answer or default


def make_ui(plain: bool = False, no_color: bool = False) -> PlainUI:
    """Return a RichUI when rich and a UTF-8 terminal are available, else PlainUI."""
    color = want_color(no_color)
    unicode_ok = utf8_terminal()
    if HAS_RICH and not plain and unicode_ok:
        return RichUI(color=color)
    return PlainUI(color=color, unicode_ok=unicode_ok)



# ===== TRANSPORTS =====


class TransportError(RuntimeError):
    """Raised when a transport cannot be initialised or loses its channel."""


@dataclass(frozen=True)
class Probe:
    """Result of probing one operating mode."""

    mode: str
    ok: bool
    detail: str
    priority: int


class Transport:
    """Base class for all PIN delivery channels."""

    mode = "base"
    title = "Base"
    priority = 0
    can_detect_success = False
    interactive = False

    def probe(self) -> Probe:
        """Return whether this channel is currently usable."""
        return Probe(self.mode, True, "available", self.priority)

    def prepare(self) -> None:
        """Acquire any handles needed before the first attempt."""

    def send_pin(self, pin: str) -> tuple[str, str]:
        """Deliver ``pin`` and return ``(SUCCESS|FAILURE|ERROR, detail)``."""
        raise NotImplementedError

    def close(self) -> None:
        """Release any open handles."""


class AdbTransport(Transport):
    """Mode A: full automation over ``adb shell input`` with focus detection."""

    mode = "adb"
    title = "ADB (USB Debugging ON)"
    priority = 100
    can_detect_success = True

    def __init__(self, adb_path: str = "adb", serial: Optional[str] = None,
                 no_swipe: bool = False, submit_key: int = KEYCODE_ENTER) -> None:
        self.adb_path = adb_path
        self.serial = serial
        self.no_swipe = no_swipe
        self.submit_key = submit_key
        self._swiped = False
        self._consecutive_errors = 0

    def _cmd(self, args: list[str]) -> list[str]:
        cmd = [self.adb_path]
        if self.serial:
            cmd.extend(["-s", self.serial])
        return cmd + args

    def run(self, args: list[str], check: bool = True, retries: int = ADB_RETRIES) -> str:
        """Run adb with exponential backoff on timeouts and disconnects."""
        last = ""
        for attempt in range(retries + 1):
            try:
                proc = subprocess.run(self._cmd(args), capture_output=True,
                                      text=True, timeout=ADB_TIMEOUT, check=False)
            except FileNotFoundError as exc:
                raise TransportError(
                    "adb not found. Run ./install.sh (pkg install android-tools)."
                ) from exc
            except subprocess.TimeoutExpired:
                last = f"adb timed out on {' '.join(args)}"
            else:
                output = (proc.stdout or "") + (proc.stderr or "")
                if proc.returncode == 0:
                    return proc.stdout or ""
                last = output.strip()[:200] or f"adb exit {proc.returncode}"
                transient = any(t in output.lower() for t in (
                    "device not found", "offline", "unauthorized", "transport",
                    "daemon", "connection reset",
                ))
                if not transient:
                    if check:
                        raise TransportError(last)
                    return output
            if attempt < retries:
                time.sleep(ADB_BACKOFF * (2 ** attempt))
        if check:
            raise TransportError(last)
        return last

    def shell(self, command: str, check: bool = True) -> str:
        """Execute ``adb shell <command>``."""
        return self.run(["shell", command], check=check)

    def devices(self) -> list[tuple[str, str]]:
        """Parse ``adb devices`` into ``[(serial, state), ...]``."""
        found: list[tuple[str, str]] = []
        for line in self.run(["devices"]).splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2:
                found.append((parts[0], parts[1]))
        return found

    def probe(self) -> Probe:
        """Detect an authorized device and explicitly report locked state."""
        try:
            found = self.devices()
            ready = [s for s, st in found if st == "device"]
            if not ready:
                if any(st == "unauthorized" for _, st in found):
                    detail = "UNAUTHORIZED — accept 'Allow USB debugging?' on target"
                else:
                    detail = "no authorized device (USB Debugging may be OFF)"
                return Probe(self.mode, False, detail, self.priority)
            self.serial = self.serial or next((s for s in ready if ":" not in s), ready[0])
            state = self.shell("get-state", check=False).strip()
            if state != "device":
                return Probe(self.mode, False, f"get-state={state or 'unknown'}",
                             self.priority)
            try:
                locked, _ = self._locked(self.shell("dumpsys window", check=False),
                                         self.shell("dumpsys keyguard", check=False))
                status = "authorized, lock screen active" if locked else "authorized"
            except TransportError:
                status = "authorized"
            return Probe(self.mode, True, f"{self.serial} · {status}", self.priority)
        except TransportError as exc:
            return Probe(self.mode, False, str(exc), self.priority)

    @staticmethod
    def _locked(window: str, keyguard: str) -> tuple[bool, str]:
        """Decide whether the keyguard still owns focus."""
        match = re.search(r"isStatusBarKeyguard\s*=\s*(true|false)", window)
        if match:
            if match.group(1) == "false":
                return False, "keyguard not showing"
            return True, "keyguard still showing"
        match = re.search(r"\b(?:isShowing|mShowing)\s*=\s*(true|false)\b", keyguard)
        if match:
            if match.group(1) == "false":
                return False, "keyguard dismissed"
            return True, "keyguard still showing"
        focus = re.search(r"mCurrentFocus=([^\r\n]+)", window)
        if focus:
            text = focus.group(1).lower()
            if any(m in text for m in KEYGUARD_MARKERS) or "com.android.systemui" in text:
                return True, "focus on lock screen"
            return False, f"focus moved to {focus.group(1).strip()}"
        return True, "no non-keyguard focus"

    def _screen_on(self) -> bool:
        power = self.shell("dumpsys power")
        if "mWakefulness=Awake" in power or "mWakefulness=Asleep" in power:
            return "mWakefulness=Awake" in power
        return "mScreenOn=true" in power

    def _wake(self) -> None:
        if self._screen_on():
            return
        self.shell(f"input keyevent {KEYCODE_WAKEUP}")
        time.sleep(0.25)
        if not self._screen_on():
            self.shell(f"input keyevent {KEYCODE_POWER}")
            time.sleep(0.25)
        self._swiped = False

    def prepare(self) -> None:
        """Confirm the authorized device is locked and ready."""
        probe = self.probe()
        if not probe.ok:
            raise TransportError(probe.detail)
        window = self.shell("dumpsys window", check=False)
        keyguard = self.shell("dumpsys keyguard", check=False)
        locked, _ = self._locked(window, keyguard)
        if not locked:
            raise TransportError("Target is already unlocked — no lock screen to test.")
        self._consecutive_errors = 0

    def send_pin(self, pin: str) -> tuple[str, str]:
        """Wake, clear, type, submit, and inspect the keyguard."""
        start = time.monotonic()
        try:
            self._wake()
            if not self.no_swipe and not self._swiped:
                self.shell("input swipe 540 1968 540 528 250")
                self._swiped = True
            self.shell("input keyevent " +
                       " ".join([str(KEYCODE_DEL)] * CLEAR_KEY_COUNT))
            self.shell(f"input text {pin}")
            self.shell(f"input keyevent {self.submit_key}")
            time.sleep(0.35)
            window = self.shell("dumpsys window", check=False)
            keyguard = self.shell("dumpsys keyguard", check=False)
            locked, reason = self._locked(window, keyguard)
            self._consecutive_errors = 0
            return ("FAILURE" if locked else "SUCCESS",
                    f"{reason} ({time.monotonic() - start:.2f}s)")
        except TransportError as exc:
            self._consecutive_errors += 1
            if self._consecutive_errors >= ADB_RETRIES:
                raise
            time.sleep(ADB_BACKOFF * self._consecutive_errors)
            try:
                self.probe()
            except TransportError:
                pass
            return "ERROR", str(exc)


class BleHidTransport(Transport):
    """Mode B: Bluetooth HID keyboard reports (BLE GATT or Classic L2CAP)."""

    mode = "ble-hid"
    title = "Bluetooth HID"
    priority = 70
    can_detect_success = False

    def __init__(self, address: Optional[str] = None,
                 classic: bool = False) -> None:
        self.address = address
        self.classic = classic
        self._client: Any = None
        self._report: Any = None
        self._socket: Any = None

    @staticmethod
    def _report_bytes(keycode: int) -> bytes:
        return bytes([0, 0, keycode, 0, 0, 0, 0, 0])

    def _reports(self, pin: str) -> list[bytes]:
        out: list[bytes] = []
        for _ in range(CLEAR_KEY_COUNT):
            out.extend([self._report_bytes(HID_BACKSPACE), self._report_bytes(0)])
        for digit in pin:
            out.extend([self._report_bytes(HID_DIGITS[digit]), self._report_bytes(0)])
        out.extend([self._report_bytes(HID_ENTER), self._report_bytes(0)])
        return out

    def probe(self) -> Probe:
        """Look for a BLE HID peripheral or a Classic Bluetooth device."""
        if self.classic:
            if pybluez is None:
                return Probe(self.mode, False, "pybluez not installed", self.priority)
            try:
                devices = pybluez.find_devices()
                self.address = self.address or (devices[0][0] if devices else None)
            except Exception as exc:
                return Probe(self.mode, False, f"Classic scan failed: {exc}",
                             self.priority)
            if not self.address:
                return Probe(self.mode, False, "no Classic Bluetooth device found",
                             self.priority)
            return Probe(self.mode, True, f"{self.address} (Classic L2CAP PSM 18)",
                         self.priority)

        if BleakScanner is None:
            return Probe(self.mode, False, "bleak not installed (optional Mode B)",
                         self.priority)
        if self.address:
            return Probe(self.mode, True, f"{self.address} (BLE HID)", self.priority)

        async def scan() -> Optional[str]:
            devices = await BleakScanner.discover(timeout=3.0)
            for device in devices:
                uuids = [str(u).lower() for u in
                         (device.metadata or {}).get("uuids", [])]
                if BLE_HID_SERVICE.lower() in uuids:
                    return device.address
            return None

        try:
            found = asyncio.run(scan())
        except Exception as exc:
            return Probe(self.mode, False, f"BLE scan unavailable: {exc}",
                         self.priority)
        self.address = found
        if found:
            return Probe(self.mode, True, f"{found} (BLE HID)", self.priority)
        return Probe(self.mode, False,
                     "no BLE HID bridge found — pair one from the lock screen",
                     self.priority)

    def prepare(self) -> None:
        """Connect to the HID GATT report characteristic or L2CAP channel."""
        probe = self.probe()
        if not probe.ok or not self.address:
            raise TransportError(probe.detail)
        if self.classic:
            try:
                self._socket = pybluez.BluetoothSocket(pybluez.L2CAP)
                self._socket.connect((self.address, 18))
            except Exception as exc:
                raise TransportError(f"L2CAP connect failed: {exc}") from exc
            return

        async def connect() -> Any:
            client = BleakClient(self.address, timeout=8.0)
            await client.connect()
            report = None
            for service in client.services:
                for char in service.characteristics:
                    uuid = str(char.uuid).lower()
                    if BLE_HID_PROTOCOL.lower() in uuid:
                        try:
                            await client.write_gatt_char(char, b"\x00")
                        except Exception:
                            pass
                    if BLE_HID_REPORT.lower() in uuid:
                        report = char.handle if hasattr(char, "handle") else char.uuid
            if report is None:
                await client.disconnect()
                raise TransportError("HID report characteristic 0x2A4D not found.")
            return (client, report)

        try:
            self._client, self._report = asyncio.run(connect())
        except TransportError:
            raise
        except Exception as exc:
            raise TransportError(f"BLE connect failed: {exc}") from exc

    def send_pin(self, pin: str) -> tuple[str, str]:
        """Send the HID key reports for clear + digits + ENTER."""
        try:
            reports = self._reports(pin)
            if self.classic:
                for report in reports:
                    self._socket.send(report)
                    time.sleep(0.02)
            else:
                async def write_all() -> None:
                    for report in reports:
                        await self._client.write_gatt_char(self._report, report)
                        await asyncio.sleep(0.02)
                asyncio.run(write_all())
            return "FAILURE", "Bluetooth HID reports sent — confirm on screen"
        except Exception as exc:
            return "ERROR", str(exc)

    def close(self) -> None:
        if self._client is not None:
            try:
                asyncio.run(self._client.disconnect())
            except Exception:
                pass
            self._client = None
        if self._socket is not None:
            try:
                self._socket.close()
            except Exception:
                pass
            self._socket = None


class UsbHidTransport(Transport):
    """Mode C: Pico/Pro Micro HID keyboard commanded over UART with pyserial."""

    mode = "usb-hid"
    title = "USB HID Bridge (serial)"
    priority = 90
    can_detect_success = False

    def __init__(self, port: Optional[str] = None) -> None:
        self.port = port
        self._handle: Any = None

    def _ports(self) -> list[str]:
        if self.port:
            return [self.port]
        if list_ports is None:
            return []
        found = list(list_ports.comports())
        known = [(0x2E8A, 0x000A), (0x2341, 0x8036), (0x2341, 0x8037)]
        preferred = [p.device for p in found
                     if (p.vid, p.pid) in known]
        others = [p.device for p in found
                  if "ttyACM" in p.device or "ttyUSB" in p.device
                  or "cu.usb" in p.device]
        return list(dict.fromkeys(preferred + others))

    def _command(self, command: str) -> str:
        self._handle.reset_input_buffer()
        self._handle.write((command + "\n").encode("ascii"))
        self._handle.flush()
        return self._handle.readline().decode("utf-8", errors="replace").strip()

    def probe(self) -> Probe:
        """Find a serial bridge that answers PING with PONG."""
        if serial is None:
            return Probe(self.mode, False, "pyserial not installed",
                         self.priority)
        ports = self._ports()
        if not ports:
            return Probe(self.mode, False,
                         "no USB serial bridge found — connect Pico via USB-TTL",
                         self.priority)
        for path in ports:
            try:
                with serial.Serial(path, SERIAL_BAUD, timeout=1.5) as handle:
                    handle.reset_input_buffer()
                    handle.write(b"PING\n")
                    handle.flush()
                    if handle.readline().strip() == b"PONG":
                        self.port = path
                        return Probe(self.mode, True, f"{path} answered PONG",
                                     self.priority)
            except OSError:
                continue
        return Probe(self.mode, False, "serial port(s) did not answer PONG",
                     self.priority)

    def prepare(self) -> None:
        """Open the serial link and verify the firmware handshake."""
        if serial is None:
            raise TransportError("pyserial is required for usb-hid mode.")
        if not self.port:
            probe = self.probe()
            if not probe.ok or not self.port:
                raise TransportError(probe.detail)
        try:
            self._handle = serial.Serial(self.port, SERIAL_BAUD, timeout=2.0)
        except OSError as exc:
            raise TransportError(f"cannot open {self.port}: {exc}") from exc
        if self._command("PING") != "PONG":
            self.close()
            raise TransportError("firmware did not answer PING with PONG")

    def send_pin(self, pin: str) -> tuple[str, str]:
        """Ask the bridge to clear the pad and type the candidate + ENTER."""
        try:
            if self._command("CLEAR") != "OK":
                return "ERROR", "CLEAR command rejected"
            if self._command(f"TYPE:{pin}") != "OK":
                return "ERROR", "TYPE command rejected"
            return "FAILURE", "HID keystrokes sent — confirm on screen"
        except OSError as exc:
            return "ERROR", str(exc)

    def close(self) -> None:
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None


class ManualTransport(Transport):
    """Mode D: prioritized candidate list with interactive hit/miss tracking."""

    mode = "manual"
    title = "Manual-assisted (no hardware)"
    priority = 10
    can_detect_success = True
    interactive = True

    def __init__(self, ui: BaseUI) -> None:
        self.ui = ui

    def probe(self) -> Probe:
        return Probe(self.mode, True, "always available", self.priority)

    def send_pin(self, pin: str) -> tuple[str, str]:
        """Display the candidate and ask the operator for a verdict."""
        self.ui.say(f">>> TRY PIN: {pin}", "warn")
        try:
            answer = self.ui.ask("    Unlocked? [y/N/q] ", "n", eof_raises=True)
        except EOFError:  # input closed: stop cleanly, state is already saved
            raise KeyboardInterrupt from None
        answer = answer.strip().lower()
        if answer.startswith("q"):
            raise KeyboardInterrupt
        if answer.startswith("y"):
            return "SUCCESS", "operator confirmed"
        return "FAILURE", "operator: miss"


class DryRunTransport(Transport):
    """Simulation transport used by --dry-run to verify logic anywhere."""

    mode = "dry-run"
    title = "Dry run (simulated)"
    priority = 999
    can_detect_success = True

    def __init__(self, success_pin: str) -> None:
        self.success_pin = success_pin

    def probe(self) -> Probe:
        return Probe(self.mode, True, "simulation — no hardware touched",
                     self.priority)

    def send_pin(self, pin: str) -> tuple[str, str]:
        time.sleep(0.01)
        if pin == self.success_pin:
            return "SUCCESS", "simulated unlock"
        return "FAILURE", "simulated miss"


def _read_sysfs(path: Path) -> str:
    """Return a stripped sysfs attribute, or ``?`` when unreadable."""
    try:
        return path.read_text(encoding="utf-8").strip() or "?"
    except OSError:
        return "?"


class UsbWatcher:
    """Debounced USB attach/detach detector built from three probes.

    Every poll asks, in order: ``termux-usb -l`` (Android USB Host API),
    ``adb devices`` (ADB-eligible phones) and ``/sys/bus/usb/devices`` (raw
    kernel view). The union of their answers is the device signature. A new
    signature must be seen on two consecutive polls before it is committed,
    so a single physical plug-in produces exactly one ``attach`` event.
    """

    def __init__(self, interval: float = WATCH_INTERVAL, adb_path: str = "adb") -> None:
        self.interval = max(0.2, float(interval))
        self.adb_path = adb_path
        self.probes: list[Callable[[], set[str]]] = [
            self._probe_termux_usb, self._probe_adb, self._probe_sysfs,
        ]
        self.current: frozenset[str] = frozenset()
        self._candidate: Optional[frozenset[str]] = None

    def _probe_termux_usb(self) -> set[str]:
        if shutil.which("termux-usb") is None:
            return set()
        try:
            proc = subprocess.run(["termux-usb", "-l"], capture_output=True, text=True,
                                  timeout=PROBE_TIMEOUT, check=False)
            items = json.loads(proc.stdout or "[]")
        except (OSError, subprocess.SubprocessError, ValueError):
            return set()
        if not isinstance(items, list):
            return set()
        return {f"termux:{item}" for item in items if isinstance(item, str)}

    def _probe_adb(self) -> set[str]:
        if shutil.which(self.adb_path) is None:
            return set()
        try:
            proc = subprocess.run([self.adb_path, "devices"], capture_output=True,
                                  text=True, timeout=PROBE_TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError):
            return set()
        found: set[str] = set()
        for line in proc.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2:
                found.add(f"adb:{parts[0]}:{parts[1]}")
        return found

    def _probe_sysfs(self) -> set[str]:
        try:
            nodes = list(SYSFS_USB.iterdir())
        except OSError:
            return set()
        found: set[str] = set()
        for node in nodes:
            if USB_NODE_RE.match(node.name):
                vid = _read_sysfs(node / "idVendor")
                pid = _read_sysfs(node / "idProduct")
                found.add(f"sys:{node.name}:{vid}:{pid}")
        return found

    def snapshot(self) -> frozenset[str]:
        """Return the raw union of all probes, without debouncing."""
        seen: set[str] = set()
        for probe in self.probes:
            try:
                seen |= probe()
            except Exception:  # a broken probe must never stop the watcher
                continue
        return frozenset(seen)

    def present_now(self) -> bool:
        """Return True if any cable-side device is visible right now."""
        return bool(self.snapshot())

    def tick(self) -> Optional[str]:
        """Poll once; return ``attach``/``detach`` only when a change is confirmed."""
        seen = self.snapshot()
        if seen == self.current:
            self._candidate = None
            return None
        if seen != self._candidate:
            self._candidate = seen  # first sighting: confirm on the next poll
            return None
        previous, self.current = self.current, seen
        self._candidate = None
        return "attach" if seen - previous else "detach"

    def wait_for_attach(self, timeout: float) -> bool:
        """Poll until a debounced attach event or until ``timeout`` elapses."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.tick() == "attach":
                return True
            time.sleep(self.interval)
        return False

    def wait_until_present(self) -> None:
        """Block until a device is seen on two consecutive polls."""
        streak = 0
        while True:
            seen = self.snapshot()
            streak = streak + 1 if seen else 0
            if streak >= 2:
                self.current = seen
                self._candidate = None
                return
            time.sleep(self.interval)

    def report(self) -> list[tuple[str, bool, str]]:
        """Return ``(name, available, note)`` for each probe, for --diagnose."""
        rows = [
            ("termux-usb", shutil.which("termux-usb") is not None,
             "Termux:API installed" if shutil.which("termux-usb")
             else "missing — pkg install termux-api + Termux:API app"),
            ("adb devices", shutil.which(self.adb_path) is not None,
             "adb on PATH" if shutil.which(self.adb_path) else "adb not found"),
            ("sysfs usb", SYSFS_USB.is_dir() and os.access(SYSFS_USB, os.R_OK),
             "readable" if SYSFS_USB.is_dir() and os.access(SYSFS_USB, os.R_OK)
             else "not readable on this device (SELinux)"),
        ]
        return rows


def describe_device(item: str) -> str:
    """Turn a watcher device id into a short human-readable label."""
    kind, _, rest = item.partition(":")
    if kind == "termux":
        return f"USB {rest}"
    if kind == "adb":
        serial, _, state = rest.rpartition(":")
        return f"ADB {serial} ({state})"
    if kind == "sys":
        port, _, ids = rest.partition(":")
        return f"USB {ids} on port {port}"
    return item


def detect_modes(args: argparse.Namespace, ui: BaseUI) -> list[Probe]:
    """Probe ADB, USB serial HID, Bluetooth HID and manual; return sorted results."""
    transports: list[Transport] = [
        AdbTransport(adb_path=args.adb_path, serial=args.adb_serial,
                     no_swipe=args.no_swipe, submit_key=args.submit_key),
        UsbHidTransport(port=args.serial_port),
        BleHidTransport(address=args.ble_address, classic=args.bt_classic),
        ManualTransport(ui),
    ]
    probes = [t.probe() for t in transports]
    return sorted(probes, key=lambda p: -p.priority)


def recommend_mode(probes: list[Probe]) -> str:
    """Return the highest-priority available mode (manual is the floor)."""
    for probe in probes:
        if probe.ok:
            return probe.mode
    return "manual"


def decide_mode(probes: list[Probe], devices: frozenset[str]) -> tuple[str, str]:
    """Auto-select the best mode and return ``(mode, reason)``.

    Order: ADB (full automation) > USB-HID bridge (zero target config) >
    Bluetooth HID (only when no cable path is ready) > manual.
    """
    by_mode = {p.mode: p for p in probes}
    adb_p, hid_p, ble_p = by_mode["adb"], by_mode["usb-hid"], by_mode["ble-hid"]
    if adb_p.ok:
        return "adb", f"ADB is authorized ({adb_p.detail}); full automation via adb shell input."
    if hid_p.ok:
        return "usb-hid", (f"HID bridge answered PONG ({hid_p.detail}). The target needs no "
                           "settings because Android accepts keyboard input on the lock screen.")
    if ble_p.ok:
        return "ble-hid", (f"No cable path is ready (ADB: {adb_p.detail}; HID bridge: "
                           f"{hid_p.detail}); using Bluetooth HID.")
    if devices:
        why = (f"cable device(s) found but no ADB and no HID bridge (ADB: {adb_p.detail}; "
               f"HID bridge: {hid_p.detail}).")
    else:
        why = "no cable or Bluetooth device found."
    return "manual", f"{why} Using the manual candidate list."



# ===== ENGINE =====


@dataclass
class Session:
    """Checkpoint written atomically after every single attempt."""

    version: int = 1
    pin_length: int = 4
    strategy: str = DEFAULT_STRATEGY
    delay: float = DEFAULT_DELAY
    mode: str = "auto"
    phase: str = "dictionary"
    phase_index: int = 0
    attempts: int = 0
    consecutive_failures: int = 0
    found_pin: Optional[str] = None
    started_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    summary: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dict."""
        return {k: v for k, v in self.__dict__.items()}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Session":
        """Build a Session from parsed JSON, ignoring unknown keys."""
        allowed = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        session = cls(**allowed)
        if session.version != 1 or session.pin_length not in LENGTHS:
            raise ValueError("incompatible session version or PIN length")
        if session.phase not in ("dictionary", "exhaustive", "done"):
            raise ValueError("unknown session phase")
        return session

    def save(self, path: Path = STATE_FILE) -> None:
        """Atomically write the checkpoint."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, indent=2, sort_keys=True)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path = STATE_FILE) -> Optional["Session"]:
        """Load a session; quarantine a corrupt file instead of crashing."""
        if not path.is_file():
            return None
        try:
            with path.open("r", encoding="utf-8") as handle:
                return cls.from_dict(json.load(handle))
        except (OSError, ValueError, TypeError) as exc:
            backup = path.with_name("session.corrupt." + str(int(time.time())))
            try:
                shutil.move(str(path), str(backup))
            except OSError:
                pass
            print(f"[!] Corrupt session quarantined as {backup.name}: {exc}")
            return None


def log_attempt(path: Path, record: dict[str, Any]) -> None:
    """Append one structured JSONL record, flushed immediately."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
        handle.flush()


def wait_for_reconnect(ui: BaseUI, watcher: UsbWatcher, session: Session,
                       state_path: Path,
                       reconnect: Callable[[], Optional[Transport]]) -> Transport:
    """Pause safely on cable loss, then resume on re-plug without user input.

    Progress is saved first. Returns a freshly prepared transport once the
    cable is stable again and the target channel answers.
    """
    session.save(state_path)
    ui.panel("CABLE DISCONNECTED", [
        f"Paused after {session.attempts} attempts. Progress is saved.",
        "Re-plug the OTG cable and the search resumes by itself.",
        "Press Ctrl+C to quit.",
    ], "warn")
    reported = False
    while True:
        watcher.wait_until_present()
        transport = reconnect()
        if transport is not None:
            ui.say("Cable detected again — resuming from the saved position.", "success")
            return transport
        if not reported:
            ui.say("Cable is back but the target channel is not ready yet; retrying...",
                   "warn")
            reported = True
        time.sleep(watcher.interval)


@dataclass(frozen=True)
class RunResult:
    """Outcome of one search run."""

    found: bool
    pin: Optional[str]
    attempts: int          # attempts made in this run
    elapsed: float         # active seconds in this run (pauses excluded)
    phase: str             # phase where the PIN was found (or where the run stopped)
    transport_errors: int


def run_search(ui: BaseUI, transport: Transport, session: Session,
               args: argparse.Namespace, state_path: Path, log_path: Path,
               watcher: Optional[UsbWatcher] = None,
               reconnect: Optional[Callable[[], Optional[Transport]]] = None,
               ) -> RunResult:
    """Execute dictionary then exhaustive phases, checkpointing every attempt.

    When ``watcher`` and ``reconnect`` are given, a cable loss pauses the run
    (state saved) and a re-plug resumes it with a freshly selected transport.
    Pause time is excluded from the elapsed figure. Ctrl+C saves state and
    raises KeyboardInterrupt. The transport active at exit is always closed.

    Args:
        ui: Output front end (rich or plain).
        transport: Delivery channel to start with.
        session: Checkpoint object; mutated and saved after every attempt.
        args: Parsed CLI arguments (``max_attempts`` is honoured).
        state_path: Where the checkpoint is written.
        log_path: JSONL file that receives one record per attempt.
        watcher: Optional cable watcher used for pause/resume.
        reconnect: Callable that returns a ready transport after a re-plug.

    Returns:
        A RunResult describing the outcome of this run.
    """
    dictionary = dictionary_pins(session.pin_length)
    dict_set = set(dictionary)
    exhaustive_total = 10 ** session.pin_length if session.strategy == "full" else 0
    total = len(dictionary) + exhaustive_total
    start_attempts = session.attempts
    ema = max(0.05, session.delay + 0.4)
    errors = 0              # consecutive transport errors (drives backoff)
    transport_errors = 0    # all transport errors in this run
    paused = 0.0
    started = time.monotonic()

    def active_seconds() -> float:
        return max(0.0, time.monotonic() - started - paused)

    def run_attempts() -> int:
        return session.attempts - start_attempts

    def avg_seconds() -> float:
        return active_seconds() / run_attempts() if run_attempts() else 0.0

    def resume(current: Transport) -> Transport:
        nonlocal paused
        current.close()
        paused_from = time.monotonic()
        fresh = wait_for_reconnect(ui, watcher, session, state_path, reconnect)
        paused += time.monotonic() - paused_from
        return fresh

    ui.progress_start(total, session.attempts, "Phase A · dictionary")
    try:
        while True:
            if session.phase == "dictionary":
                if session.phase_index >= len(dictionary):
                    if exhaustive_total:
                        session.phase = "exhaustive"
                        session.phase_index = 0
                        continue
                    break
                pin = dictionary[session.phase_index]
                label = "Phase A · dictionary"
            elif session.phase == "exhaustive":
                if session.phase_index >= exhaustive_total:
                    break
                pin = pin_at(session.phase_index, session.pin_length)
                label = "Phase B · exhaustive"
                if pin in dict_set:  # already tried in Phase A — no duplicates
                    session.phase_index += 1
                    continue
            else:
                break

            if args.max_attempts and run_attempts() >= args.max_attempts:
                break

            watching = (watcher is not None and reconnect is not None
                        and transport.mode in CABLE_MODES)
            if watching and not watcher.present_now():
                transport = resume(transport)
                errors = 0
                continue

            cycle = time.monotonic()
            outcome, detail = transport.send_pin(pin)

            if outcome == "ERROR":
                if watching and not watcher.present_now():
                    transport = resume(transport)
                    errors = 0
                    continue
                errors += 1
                transport_errors += 1
                ui.say(f"Transport error: {detail}", "warn")
                if errors >= ADB_RETRIES:
                    session.save(state_path)
                    ui.say("Too many consecutive errors. State saved — run ./run.sh --resume.",
                           "failure")
                    return RunResult(False, None, run_attempts(), active_seconds(),
                                     session.phase, transport_errors)
                time.sleep(ADB_BACKOFF * errors)
                continue
            errors = 0

            if not transport.can_detect_success and not transport.interactive \
                    and outcome == "FAILURE":
                answer = ui.ask(f"  Did {pin} unlock the phone? [y/N] ", "n")
                if answer.strip().lower().startswith("y"):
                    outcome, detail = "SUCCESS", "operator confirmed"

            latency = time.monotonic() - cycle
            session.phase_index += 1
            session.attempts += 1
            session.updated_at = now_iso()
            log_attempt(log_path, {
                "timestamp": now_iso(),
                "mode": transport.mode,
                "phase": session.phase,
                "index": session.phase_index - 1,
                "pin": pin,
                "result": outcome,
                "detail": detail,
                "latency_ms": round(latency * 1000, 1),
            })
            session.save(state_path)

            if outcome == "SUCCESS":
                found_phase = session.phase
                session.found_pin = pin
                session.phase = "done"
                session.save(state_path)
                ui.progress_update(session.attempts, total, label, pin, 0.0,
                                   active_seconds(), avg_seconds())
                return RunResult(True, pin, run_attempts(), active_seconds(),
                                 found_phase, transport_errors)

            session.consecutive_failures += 1
            if session.attempts % MILESTONE_EVERY == 0:
                ui.milestone(session.attempts, label)
            if (session.consecutive_failures % LOCKOUT_WARN_EVERY == 0
                    and transport.mode != "dry-run"):
                ui.say(f"{session.consecutive_failures} misses in a row — Android may "
                       "now enforce a cooldown. Increase --delay or wait a few minutes.",
                       "warn")
            ema = 0.75 * ema + 0.25 * (latency + session.delay)
            remaining = max(0, total - session.attempts)
            ui.progress_update(session.attempts, total, label, pin, ema * remaining,
                               active_seconds(), avg_seconds())
            if session.delay > 0 and transport.mode != "dry-run":
                time.sleep(session.delay)
    except KeyboardInterrupt:
        session.save(state_path)
        raise
    finally:
        ui.progress_stop()
        transport.close()

    return RunResult(False, None, run_attempts(), active_seconds(),
                     session.phase, transport_errors)


# ===== CLI =====


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        prog="pincracker.py",
        description="Single-file, offline, resumable PIN recovery for Termux.",
        epilog="For personal use on your own Android devices only.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--mode", choices=MODES, default=None,
                        help="Operating mode (default auto). Giving it skips the wizard.")
    parser.add_argument("--diagnose", action="store_true",
                        help="Probe ADB / Bluetooth / serial and print a table, then exit.")
    parser.add_argument("--length", type=int, choices=LENGTHS, default=None,
                        help="Target PIN length; giving it skips the wizard.")
    parser.add_argument("--resume", action="store_true",
                        help="Continue the wizard from the screen where it was stopped.")
    parser.add_argument("--no-resume", action="store_true",
                        help="Ignore saved wizard progress and the saved search.")
    parser.add_argument("--state-path", default=None,
                        help="Session state file (default: state/session.json).")
    parser.add_argument("--log-path", default=None,
                        help="Attempt log file (default: logs/attempts.jsonl).")
    parser.add_argument("--delay", type=float, default=None,
                        help="Seconds between attempts.")
    parser.add_argument("--strategy", choices=("full", "dictionary"), default=None,
                        help="Dictionary only, or dictionary + exhaustive brute force.")
    parser.add_argument("--max-attempts", type=int, default=None,
                        help="Stop after this many attempts in this run.")
    parser.add_argument("--fresh", action="store_true",
                        help="Archive the saved session (logs/archive/) and start over.")
    parser.add_argument("--wizard", action="store_true",
                        help="Ask the PIN length again even if a session exists.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Simulate a full run with no hardware.")
    parser.add_argument("--dry-run-pin", default=None,
                        help="PIN that succeeds in --dry-run mode.")
    parser.add_argument("--plain", action="store_true",
                        help="Force stdlib-only plain-text UI (no rich).")
    parser.add_argument("--adb-path", default="adb", help="Path to adb.")
    parser.add_argument("--adb-serial", default=None, help="ADB device serial.")
    parser.add_argument("--no-swipe", action="store_true",
                        help="Skip the swipe-up gesture after waking.")
    parser.add_argument("--submit-key", choices=("enter", "dpad_center"),
                        default="enter", help="ADB submit keyevent.")
    parser.add_argument("--serial-port", default=None,
                        help="Serial device path for usb-hid mode.")
    parser.add_argument("--ble-address", default=None,
                        help="Bluetooth address for ble-hid mode.")
    parser.add_argument("--bt-classic", action="store_true",
                        help="Use Classic L2CAP HID instead of BLE GATT.")
    parser.add_argument("--watch-interval", type=float, default=WATCH_INTERVAL,
                        help="Seconds between cable polls (debounced).")
    parser.add_argument("--no-watch", action="store_true",
                        help="Disable the cable watcher: no auto-pause or auto-resume.")
    parser.add_argument("--no-color", action="store_true",
                        help="Disable colors (the NO_COLOR variable has the same effect).")
    parser.add_argument("--self-test", action="store_true",
                        help="Verify the installation (8 checks) and exit.")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    return parser


def select_transport(mode: str, ui: BaseUI, args: argparse.Namespace) -> Transport:
    """Instantiate the chosen transport."""
    if mode == "adb":
        return AdbTransport(args.adb_path, args.adb_serial, args.no_swipe,
                            KEYCODE_DPAD_CENTER if args.submit_key == "dpad_center"
                            else KEYCODE_ENTER)
    if mode == "usb-hid":
        return UsbHidTransport(args.serial_port)
    if mode == "ble-hid":
        return BleHidTransport(args.ble_address, args.bt_classic)
    if mode == "manual":
        return ManualTransport(ui)
    raise TransportError(f"Unknown mode: {mode}")


@dataclass
class Choice:
    """Outcome of one auto-detection cycle."""

    mode: str
    reason: str
    probes: list[Probe]
    devices: frozenset[str]
    transport: Optional[Transport] = None
    error: str = ""


def choose_transport(args: argparse.Namespace, ui: BaseUI,
                     watcher: Optional[UsbWatcher], forced: Optional[str],
                     note: str = "") -> Choice:
    """Probe every mode, auto-select one, and prepare it. Prints nothing.

    ``note`` explains a forced choice that the tool made itself (for example a
    startup timeout); otherwise a forced mode is reported as set with --mode.
    """
    probes = detect_modes(args, ui)
    devices = watcher.snapshot() if watcher is not None else frozenset()
    if forced:
        mode, reason = forced, note or "forced with --mode"
    else:
        mode, reason = decide_mode(probes, devices)
    choice = Choice(mode, reason, probes, devices)
    transport = select_transport(mode, ui, args)
    try:
        transport.prepare()
    except TransportError as exc:
        choice.error = str(exc)
        transport.close()
        return choice
    choice.transport = transport
    return choice


def show_decision(ui: BaseUI, choice: Choice, title: str) -> None:
    """Render the colored decision panel: devices, chosen mode, and why."""
    devices = ", ".join(describe_device(d) for d in sorted(choice.devices)) or "none"
    lines = [f"Cable devices: {devices}", f"Chosen mode:   {choice.mode}",
             f"Why:           {choice.reason}", ""]
    lines += [f"{p.mode:<9} {'READY ' if p.ok else 'no    '} {p.detail}"
              for p in choice.probes]
    ui.panel(title, lines, "success")


def run_dry(args: argparse.Namespace, ui: BaseUI) -> int:
    """Simulate a full run with no hardware (never touches the real session)."""
    length = args.length or DEFAULT_LENGTH
    dictionary = dictionary_pins(length)
    target = args.dry_run_pin or (dictionary[5] if len(dictionary) > 5
                                  else pin_at(0, length))
    session = Session(pin_length=length, strategy=args.strategy or DEFAULT_STRATEGY,
                      delay=0.0, mode="dry-run")
    state_path = STATE_DIR / "dry-run.session.json"
    if state_path.exists():
        state_path.unlink()
    ui.say("Dry run: simulated target, no hardware is touched.", "info")
    return finish_run(ui, DryRunTransport(target), session, args, state_path,
                      DRY_LOG_FILE, None, None)


def session_seconds(session: Session, fallback: float) -> float:
    """Return seconds since the session started, or ``fallback`` if unknown."""
    try:
        started = datetime.strptime(session.started_at, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return fallback
    return max(fallback, (datetime.now(timezone.utc) - started).total_seconds())


def build_session_summary(session: Session, info: SuccessInfo) -> dict[str, Any]:
    """Build the Session Summary saved to state and printed after success."""
    total = session_seconds(session, info.elapsed)
    return {
        "timestamp": now_iso(),
        "mode": session.mode,
        "digit_length": session.pin_length,
        "found_pin": info.pin,
        "phase": info.phase,
        "attempts": session.attempts,
        "duration": format_duration(total),
        "duration_seconds": round(total, 1),
    }


def celebrate(ui: BaseUI) -> None:
    """Sound cue: terminal bell, plus a notification when termux-api exists.

    Both steps are best-effort. Failure never affects the result.
    """
    try:
        sys.stdout.write("\a")
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
    if shutil.which("termux-notification") is not None:
        try:
            subprocess.run(["termux-notification", "--title", "PIN FOUND",
                            "--content", "Check the terminal for the result"],
                           capture_output=True, timeout=PROBE_TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError):
            pass


def release_wake_lock() -> None:
    """Release the Termux wake lock if it is held. Never fails."""
    if shutil.which("termux-wake-unlock") is None:
        return
    try:
        subprocess.run(["termux-wake-unlock"], capture_output=True,
                       timeout=PROBE_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def finish_run(ui: BaseUI, transport: Transport, session: Session,
               args: argparse.Namespace, state_path: Path, log_path: Path,
               watcher: Optional[UsbWatcher],
               reconnect: Optional[Callable[[], Optional[Transport]]]) -> int:
    """Run the search, then show the success screen or the run summary.

    Returns:
        0 when the PIN was found, 1 when it was not, 130 on Ctrl+C.
    """
    try:
        result = run_search(ui, transport, session, args, state_path, log_path,
                            watcher, reconnect)
    except KeyboardInterrupt:
        ui.say(f"Interrupted — progress saved to {state_path}. "
               "Run ./run.sh --resume to continue.", "warn")
        return 130

    if not result.found:
        ui.summary(False, None, [
            ("Mode", session.mode),
            ("PIN length", f"{session.pin_length} digits"),
            ("Strategy", session.strategy),
            ("Attempts this run", str(result.attempts)),
            ("Total attempts", str(session.attempts)),
            ("Elapsed (this run)", format_duration(result.elapsed)),
            ("State", str(state_path)),
            ("Log", str(log_path)),
        ])
        return 1

    info = SuccessInfo(
        pin=result.pin or "", mode=session.mode, pin_length=session.pin_length,
        attempts=session.attempts, run_attempts=result.attempts,
        elapsed=result.elapsed, phase=result.phase,
        transport_errors=result.transport_errors,
    )
    session.summary = build_session_summary(session, info)
    session.save(state_path)
    ui.success(info)
    ui.panel("SESSION SUMMARY", [f"{k}: {v}" for k, v in summary_rows(session.summary)],
             "success")
    celebrate(ui)
    ui.say("Delete ./state and ./logs when done — they contain your PINs.", "warn")
    return 0


# ===== SCREENS =====

SCREENS: tuple[str, ...] = ("welcome", "mode", "wait", "digits", "confirm", "run", "result")
# Where "b" takes the user from each screen. Welcome has nothing before it.
BACK_TARGETS: dict[str, str] = {
    "welcome": "welcome", "mode": "welcome", "wait": "mode", "digits": "wait",
    "confirm": "digits", "run": "confirm", "result": "result",
}
BACK_KEY = "0"   # number 0 goes back on every wizard menu
FOOTER = "0 = back | Ctrl+C = save and quit"
KEY_TICK = 0.1                # seconds between key checks while waiting (stays responsive)
STATUS_SECONDS = 8.0          # how long the [s] status snapshot stays on the wait screen
SPINNER_UNICODE = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
SPINNER_ASCII = "|/-\\"
PROBE_LABEL = {   # what each wait mode probes; auto runs the layered cable probes
    "auto": "termux-usb · adb · /sys",
    "adb": "adb",
    "ble-hid": "bluetooth",
    "usb-hid": "serial · /sys",
    "manual": "none (manual)",
}
WIZARD_FILE = "wizard.json"   # saved next to the state file

MODE_MENU: tuple[tuple[str, str, str], ...] = (
    ("auto", "Auto-Detect", "recommended: probe ADB, Bluetooth, USB-HID"),
    ("adb", "ADB", "USB Debugging is ON on the target"),
    ("ble-hid", "BLE-HID", "Bluetooth keyboard emulation"),
    ("usb-hid", "USB-HID", "Pico/Arduino as USB keyboard, no target setup"),
    ("manual", "Manual", "no hardware; you type each candidate"),
)
WELCOME_ART: tuple[str, ...] = (
    r"  ____  _       ____                _",
    r" |  _ \(_)_ __ / ___|_ __ __ _  ___| | _____ _ __",
    r" | |_) | | '_ \| |   | '__/ _` |/ __| |/ / _ \ '__|",
    r" |  __/| | | | | |___| | | (_| | (__|   <  __/ |",
    r" |_|   |_|_| |_|\____|_|  \__,_|\___|_|\_\___|_|",
)
WHAT_IT_DOES: tuple[str, ...] = (
    "Finds the PIN of your own locked phone over OTG.",
    "Tries common PINs first, then every combination.",
    "Saves progress after each try, so you can resume.",
)


class PlainWaitView:
    """Draws the wait panel in place (ANSI cursor moves); redraws only on change."""

    def __init__(self, tty: bool, unicode_ok: bool) -> None:
        self.tty = tty
        self.unicode_ok = unicode_ok
        self._height = 0
        self._last: list[str] = []

    def draw(self, lines: list[str]) -> None:
        """Print the panel, replacing the previous copy when writing to a terminal."""
        if lines == self._last:
            return
        self._last = list(lines)
        if self.tty:
            if self._height:
                sys.stdout.write(f"\033[{self._height}A")   # back up over the old panel
            sys.stdout.write("\033[J" + "\n".join(lines) + "\n")
            sys.stdout.flush()
            self._height = len(lines)
        elif not self._height:   # not a terminal: print once, never flood the log
            print("\n".join(lines))
            self._height = len(lines)

    def close(self) -> None:
        """Nothing to tear down; the last frame stays on screen."""


class KeyReader:
    """Reads single key presses without ENTER on a terminal; inert otherwise."""

    def __init__(self) -> None:
        self.fd: Optional[int] = None
        self._saved: Any = None

    def __enter__(self) -> "KeyReader":
        if termios is not None and sys.stdin.isatty():
            self.fd = sys.stdin.fileno()
            self._saved = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
        return self

    def __exit__(self, *exc: object) -> None:
        if self.fd is not None:
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self._saved)
            self.fd = None

    def poll(self, timeout: float) -> str:
        """Return the key pressed within ``timeout`` seconds (lower case), or ""."""
        if self.fd is None:
            time.sleep(timeout)
            return ""
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return ""
        return os.read(self.fd, 1).decode("ascii", "ignore").lower()


def mmss(seconds: float) -> str:
    """Format a wait time as MM:SS, or H:MM:SS after an hour (no upper limit)."""
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def wait_screen_lines(mode: str, elapsed: float, polls: int, result: str,
                      probes: list["Probe"], show_status: bool,
                      unicode_ok: bool) -> list[str]:
    """Text of the connection-wait panel: spinner, timer, probes, hints, footer."""
    def pick(text: str) -> str:
        return text if unicode_ok else text.replace("·", "|")

    spin = SPINNER_UNICODE if unicode_ok else SPINNER_ASCII
    info = "ℹ " if unicode_ok else "- "
    lines = [
        f"{spin[polls % len(spin)]} Waiting for device connection...",
        f"{'⏱ ' if unicode_ok else ''}Waiting: {mmss(elapsed)}",
        f"{'🔍 ' if unicode_ok else ''}Probing: {pick(PROBE_LABEL.get(mode, mode))}",
        f"Mode: {mode}",
        "",
        f"{info}Connect the target phone with an OTG cable",
        f"{info}Make sure the cable is seated firmly",
        f"{info}Try flipping the USB-C connector if not detected",
    ]
    if show_status:
        lines += ["", "Status snapshot", f"Attempts to connect: {polls}",
                  f"Last result: {clip(result, 36)}"]
        lines += [f"  {probe.mode}: {'ready' if probe.ok else clip(probe.detail, 30)}"
                  for probe in probes]
    lines += ["", pick("Press [1] to cancel · [c] to change mode"),
              "Press [s] for a status snapshot"]
    return lines


def parse_continue(raw: str) -> Optional[bool]:
    """Accept only menu number 1 (continue)."""
    return True if raw.strip() == "1" else None


class BackRequested(Exception):
    """Raised by an input helper when the user presses 0 (back)."""


@dataclass
class WizardChoices:
    """Every decision made so far. Kept across back-navigation and saved to disk."""

    mode: str = "auto"
    length: int = DEFAULT_LENGTH
    connected_mode: str = ""
    device: str = ""
    reason: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WizardChoices":
        """Rebuild choices from saved JSON, falling back to defaults for bad values."""
        mode = str(data.get("mode", "auto"))
        length = data.get("length", DEFAULT_LENGTH)
        return cls(
            mode=mode if mode in MODES else "auto",
            length=length if length in LENGTHS else DEFAULT_LENGTH,
            connected_mode=str(data.get("connected_mode", "")),
            device=str(data.get("device", "")),
            reason=str(data.get("reason", "")),
        )


def parse_mode_choice(raw: str) -> Optional[str]:
    """Map a menu number from 1 to 5 to its mode name; None when invalid."""
    text = raw.strip()
    if text.isdigit() and 1 <= int(text) <= len(MODE_MENU):
        return MODE_MENU[int(text) - 1][0]
    return None


def parse_length_choice(raw: str) -> Optional[int]:
    """Map menu number 1, 2 or 3 to 4, 6 or 8 digits; None for anything else."""
    text = raw.strip()
    if text.isdigit() and 1 <= int(text) <= len(LENGTHS):
        return LENGTHS[int(text) - 1]
    return None


def parse_confirm_choice(raw: str) -> Optional[bool]:
    """Map menu number 1 (yes) or 2 (no); None for anything else."""
    text = raw.strip()
    if text == "1":
        return True
    if text == "2":
        return False
    return None


def length_menu_default(length: int) -> str:
    """Return the menu number (as text) for a PIN length."""
    return str(LENGTHS.index(length) + 1) if length in LENGTHS else "1"


def menu_default(mode: str) -> str:
    """Return the menu number (as text) of ``mode``."""
    for index, (name, _, _) in enumerate(MODE_MENU, 1):
        if name == mode:
            return str(index)
    return "1"


def wizard_file(state_path: Path) -> Path:
    """Return where wizard progress is saved for a given state file."""
    return state_path.with_name(WIZARD_FILE)


def load_wizard_progress(state_path: Path) -> Optional[tuple[str, WizardChoices]]:
    """Load the saved wizard screen and choices; None when absent or unusable."""
    path = wizard_file(state_path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        screen = str(data["screen"])
        if screen not in SCREENS[:5]:   # "run" and "result" are never resumed
            return None
        return screen, WizardChoices.from_dict(data.get("choices", {}))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_wizard_progress(state_path: Path, screen: str, choices: WizardChoices) -> None:
    """Write the current screen and choices so a re-run lands on the same screen."""
    path = wizard_file(state_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"screen": screen, "choices": asdict(choices), "saved_at": now_iso()}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def clear_wizard_progress(state_path: Path) -> None:
    """Delete the saved wizard progress once a run has finished."""
    with contextlib.suppress(OSError):
        wizard_file(state_path).unlink()


class Wizard:
    """Screen-by-screen driver for the guided flow.

    Each screen is one method that returns the name of the next screen, or
    None to finish. ``interactive=False`` skips every prompt and uses the
    values already in ``choices`` (this is what the CLI flags do).
    """

    def __init__(self, ui: BaseUI, args: argparse.Namespace, state_path: Path,
                 log_path: Path, *, interactive: bool, choices: WizardChoices,
                 start: str = "welcome",
                 reader: Optional[Callable[[str], str]] = None,
                 connector: Optional[Callable[[str], Choice]] = None,
                 runner: Optional[Callable[["Wizard"], int]] = None) -> None:
        """Create a wizard positioned at ``start``.

        Args:
            ui: Output front end (rich or plain).
            args: Parsed CLI arguments.
            state_path: Session state file; wizard progress is saved beside it.
            log_path: Attempt log file passed to the search.
            interactive: False to run without any prompts.
            choices: Starting values; shown as defaults and kept when going back.
            start: Screen to begin on.
            reader: Function that shows a prompt and returns the typed text.
            connector: Function that returns a ready Choice for a mode.
            runner: Function that runs the search stage and returns an exit code.
        """
        self.ui = ui
        self.args = args
        self.state_path = state_path
        self.log_path = log_path
        self.interactive = interactive
        self.choices = choices
        self.screen = start
        self.visited: list[str] = []
        self.exit_code = 0
        self.paused = False
        self.transport: Optional[Transport] = None
        self.reader = reader or (lambda prompt: ui.ask(prompt, "", eof_raises=True))
        self.connector = connector or self.probe_once
        self.runner = runner or run_search_stage
        self.watcher = UsbWatcher(args.watch_interval, args.adb_path)
        self.handlers: dict[str, Callable[[], Optional[str]]] = {
            "welcome": self.screen_welcome, "mode": self.screen_mode,
            "wait": self.screen_wait, "digits": self.screen_digits,
            "confirm": self.screen_confirm, "run": self.screen_run,
            "result": self.screen_result,
        }

    # ----- input helpers -------------------------------------------------

    def _prompt(self, prompt: str) -> str:
        """Show the footer and read one line, lower-cased and stripped."""
        self.ui.say(FOOTER, "info")
        return self.reader(prompt).strip().lower()

    def press_enter(self, prompt: str, allow_back: bool = True) -> None:
        """Wait for ENTER; ``0`` goes back when allowed, anything else re-prompts."""
        while True:
            raw = self._prompt(f"{prompt}: ")
            if raw == BACK_KEY and allow_back:
                raise BackRequested()
            if raw == "":
                return
            hint = ", 0 to go back" if allow_back else ""
            self.ui.say(f"Press ENTER to continue{hint}.", "warn")

    def ask_valid(self, prompt: str, default: str, parse: Callable[[str], Any],
                  hint: str) -> Any:
        """Ask until the answer parses; ENTER takes ``default``; ``0`` goes back."""
        while True:
            raw = self._prompt(prompt)
            if raw == BACK_KEY:
                raise BackRequested()
            value = parse(raw or default)
            if value is not None:
                return value
            self.ui.say(f"'{clip(raw, 20)}' is not valid. {hint}", "warn")

    # ----- screens -------------------------------------------------------

    def screen_welcome(self) -> Optional[str]:
        """Screen 1: banner, what the tool does, press ENTER to begin."""
        if not self.interactive:
            return "mode"
        self.ui.panel(f"{self.ui.icon('config')}WELCOME",
                      [*WELCOME_ART, "", f"Version {VERSION}",
                       "Numeric PIN recovery via OTG - Termux"], "info")
        self.ui.panel("WHAT THIS TOOL DOES", list(WHAT_IT_DOES), "cyan")
        self.press_enter("Press ENTER to continue", allow_back=False)
        return "mode"

    def screen_mode(self) -> Optional[str]:
        """Screen 2: numbered mode menu. The current mode is the default."""
        self.release_transport()
        if not self.interactive:
            return "wait"
        lines: list[str] = []
        for index, (mode, name, desc) in enumerate(MODE_MENU, 1):
            marker = ">" if mode == self.choices.mode else " "
            lines.append(f"{marker} [{index}] {name}")
            lines.append(f"        {desc}")
        self.ui.panel(f"{self.ui.icon('config')}SELECT MODE", lines, "mode")
        self.choices.mode = self.ask_valid(
            "Enter your choice [1-5] (ENTER = current): ", menu_default(self.choices.mode),
            parse_mode_choice, "Type a number from 1 to 5.")
        self.choices.connected_mode = ""
        return "wait"

    def screen_wait(self) -> Optional[str]:
        """Screen 3: wait with no time limit for a device, then show the confirmation."""
        self.release_transport()
        choice, waited = self.wait_for_device(self.choices.mode)
        self.transport = choice.transport
        self.choices.connected_mode = choice.mode
        self.choices.device = (describe_device(sorted(choice.devices)[0])
                               if choice.devices else "target (not on watcher)")
        self.choices.reason = choice.reason
        if self.interactive:
            self.ui.clear()
            glyph = "🔌 " if self.ui.unicode_ok else ""
            self.ui.panel(f"{self.ui.icon('connect')}CONNECTED", [
                f"Device: {self.choices.device}",
                f"Mode:   {choice.mode}",
                f"Why:    {choice.reason}",
                f"{glyph}Connected after {mmss(waited)}",
            ], "success")
            self.ask_valid("Press [1] to continue: ", "1", parse_continue,
                           "Type 1 to continue.")
        return "digits"

    def screen_digits(self) -> Optional[str]:
        """Screen 4: choose the PIN length, with the search-space size for each."""
        if not self.interactive:
            return "confirm"
        rows = [[f"[{i}] {n}", f"{10 ** n:,}", format_duration(10 ** n * self.delay())]
                for i, n in enumerate(LENGTHS, 1)]
        self.ui.table(f"{self.ui.icon('config')}PIN LENGTH",
                      ["DIGITS", "COMBINATIONS", "FULL SEARCH"], rows)
        current = self.choices.length
        self.choices.length = self.ask_valid(
            f"Choose [1-3] (ENTER = {current} digits): ", length_menu_default(current),
            parse_length_choice, "Type 1, 2 or 3.")
        return "confirm"

    def screen_confirm(self) -> Optional[str]:
        """Screen 5: summary of every choice, then ENTER starts the search."""
        if not self.interactive:
            return "run"
        ch = self.choices
        combos, estimate = self.expected_work()
        self.ui.panel(f"{self.ui.icon('search')}READY TO START", [
            f"Mode:              {ch.connected_mode or ch.mode}",
            f"Device:            {ch.device or 'target'}",
            f"PIN length:        {ch.length} digits",
            f"Expected combos:   {combos:,}",
            f"Est. runtime:      {format_duration(estimate)} "
            f"at {self.delay():.1f} s/attempt",
        ], "info")
        self.ui.say("[1] Yes, start the search", "info")
        self.ui.say("[2] No, change the mode", "info")
        start = self.ask_valid("Choose [1-2]: ", "1", parse_confirm_choice,
                               "Type 1 to start or 2 to change the mode.")
        return "run" if start else "mode"

    def screen_run(self) -> Optional[str]:
        """Screen 6: the live search (rendered by the search engine)."""
        self.ui.say(f"{self.ui.icon('search')}Starting - Phase A: Dictionary", "mode")
        self.exit_code = self.runner(self)
        if self.exit_code == 130:
            self.paused = True
        return "result"

    def screen_result(self) -> Optional[str]:
        """Screen 7: the result panel was printed by the search stage; nothing left."""
        return None

    # ----- helpers -------------------------------------------------------

    def delay(self) -> float:
        """Seconds per attempt for this run."""
        return self.args.delay if self.args.delay is not None else DEFAULT_DELAY

    def expected_work(self) -> tuple[int, float]:
        """Return (candidate count, estimated seconds) for the chosen length."""
        if self.args.strategy == "dictionary":
            count = len(dictionary_pins(self.choices.length))
        else:
            count = 10 ** self.choices.length
        return count, count * self.delay()

    def release_transport(self) -> None:
        """Close any open transport so the next screen starts clean."""
        if self.transport is not None:
            self.transport.close()
            self.transport = None

    def probe_once(self, mode: str) -> Choice:
        """Run one detection pass. In auto mode the manual fallback counts as not ready."""
        if mode != "auto":
            return choose_transport(self.args, self.ui, self.watcher, mode,
                                    "selected in the wizard")
        choice = choose_transport(self.args, self.ui, self.watcher, None)
        if choice.transport is not None and choice.mode == "manual":
            choice.transport.close()
            return Choice(choice.mode, choice.reason, choice.probes, choice.devices,
                          None, choice.error or "no device found yet")
        return choice

    def wait_for_device(self, mode: str) -> tuple[Choice, float]:
        """Wait with NO time limit for a ready device; return it with the wait time.

        Exits only by a ready device, or a user request: [1], [c] or Ctrl+C,
        which raise BackRequested (back to mode select). Elapsed time never
        ends the wait, and the wake lock held by main() is untouched.
        """
        started = time.monotonic()
        if not self.interactive:
            while True:
                choice = self.connector(mode)
                if choice.transport is not None:
                    return choice, time.monotonic() - started
                time.sleep(self.watcher.interval)
        view = self.ui.wait_view()
        keys = KeyReader()
        polls = 0
        next_poll = started
        result, probes, status_until = "not checked yet", [], 0.0
        try:
            with keys:
                while True:
                    now = time.monotonic()
                    if now >= next_poll:
                        next_poll = now + self.watcher.interval
                        polls += 1
                        choice = self.connector(mode)
                        if choice.transport is not None:
                            return choice, time.monotonic() - started
                        result, probes = choice.error or "no device found yet", choice.probes
                    view.draw(wait_screen_lines(mode, now - started, polls, result, probes,
                                                now < status_until, self.ui.unicode_ok))
                    key = keys.poll(KEY_TICK)
                    if key in ("1", "c", "\x03"):   # \x03 = Ctrl+C when the tty passes it through
                        raise BackRequested()
                    if key == "s":
                        status_until = time.monotonic() + STATUS_SECONDS
        except KeyboardInterrupt:
            raise BackRequested() from None
        finally:
            view.close()

    def save_progress(self, screen: str) -> None:
        """Persist the screen and choices so the next run resumes here."""
        if self.interactive:
            save_wizard_progress(self.state_path, screen, self.choices)

    # ----- driver --------------------------------------------------------

    def run(self) -> int:
        """Run screens until one returns None. Returns the final exit code."""
        try:
            while self.screen is not None:
                if self.interactive and sys.stdout.isatty():
                    self.ui.clear()
                self.ui.rule(f"PinCracker-Termux v{VERSION}")
                self.visited.append(self.screen)
                try:
                    nxt = self.handlers[self.screen]()
                except BackRequested:
                    nxt = BACK_TARGETS[self.screen]
                self.screen = nxt
                if nxt is not None:
                    self.save_progress(nxt)
        except (KeyboardInterrupt, EOFError):
            self.release_transport()
            self.save_progress(self.screen or "confirm")
            self.ui.panel("PROGRESS SAVED", [
                "Stopped on the screen you were on. Nothing is lost.",
                "Run ./run.sh --resume to continue from this screen.",
            ], "warn")
            return 130
        finally:
            self.release_transport()
        if self.paused:
            self.save_progress("confirm")
            return 130
        if self.interactive or self.exit_code in (0, 1):
            clear_wizard_progress(self.state_path)
        return self.exit_code


def run_search_stage(wiz: Wizard) -> int:
    """Turn the wizard choices into a session and run the search (screens 6 and 7)."""
    args, ui, ch = wiz.args, wiz.ui, wiz.choices
    state_path = wiz.state_path
    forced = None if ch.mode == "auto" else ch.mode
    existing = None if (args.fresh or args.no_resume) else Session.load(state_path)
    if existing is not None and existing.phase == "done" and existing.found_pin:
        existing = None
    if existing is not None and existing.pin_length == ch.length:
        session = existing
        ui.say(f"Resuming: {session.phase} at index {session.phase_index} "
               f"({session.attempts} attempts so far).", "success")
    else:
        if existing is not None:
            ui.say(f"Saved session is for {existing.pin_length} digits; "
                   f"starting a new {ch.length}-digit search.", "warn")
        session = Session(pin_length=ch.length,
                          strategy=args.strategy or DEFAULT_STRATEGY,
                          delay=DEFAULT_DELAY, mode=ch.connected_mode or ch.mode)
    if args.delay is not None:
        session.delay = max(0.0, args.delay)
    if args.strategy is not None:
        session.strategy = args.strategy
    session.mode = ch.connected_mode or ch.mode
    session.save(state_path)

    active_watcher = None if args.no_watch else wiz.watcher

    def reconnect() -> Optional[Transport]:
        """Re-run detection after a re-plug; return a ready transport or None."""
        fresh = choose_transport(args, ui, active_watcher, forced)
        if fresh.transport is None:
            return None
        session.mode = fresh.mode
        session.save(state_path)
        show_decision(ui, fresh, "RE-DETECTED")
        return fresh.transport

    transport = wiz.transport
    wiz.transport = None
    if transport is None:
        raise TransportError("no connected transport at the run screen")
    return finish_run(ui, transport, session, args, state_path, wiz.log_path,
                      active_watcher, reconnect if active_watcher else None)


def archive_previous_session(args: argparse.Namespace, ui: BaseUI) -> None:
    """Fresh start: move the old session, wizard progress and logs to logs/archive/.

    Nothing is deleted, so earlier results stay recoverable. Prints one line
    only when something was archived.
    """
    logs_dir = Path(args.log_file).parent
    state_file = Path(args.state_file)
    candidates = [state_file, wizard_file(state_file), *sorted(logs_dir.glob("*.jsonl"))]
    found = [path for path in candidates if path.is_file()]
    if not found:
        return
    target = logs_dir / "archive" / datetime.now().strftime("%Y%m%d-%H%M%S")
    target.mkdir(parents=True, exist_ok=True)
    for path in found:
        shutil.move(str(path), str(target / path.name))
    ui.say("🧹 Previous session cleared (archived).", "info")


def run_live(args: argparse.Namespace, ui: BaseUI) -> int:
    """Real hardware run: the guided wizard, or straight to the search when flags are given."""
    resuming = args.resume and not (args.fresh or args.no_resume)
    if not resuming:
        archive_previous_session(args, ui)
    existing = Session.load(args.state_file) if resuming else None
    if existing is not None and existing.phase == "done" and existing.found_pin:
        ui.panel("ALREADY SOLVED", [
            f"Saved session already found PIN: {existing.found_pin}",
            "Run with --fresh to start a new search.",
            "Delete ./state and ./logs when done — they contain your PINs.",
        ], "success")
        return 0

    interactive = not (args.mode_explicit or args.length is not None)
    choices = WizardChoices(mode=args.mode, length=args.length or DEFAULT_LENGTH)
    start_screen = "welcome"
    if interactive and resuming:
        saved = load_wizard_progress(args.state_file)
        if saved is not None:
            start_screen, choices = saved
            ui.say(f"Resuming the wizard at: {start_screen}.", "info")
    wiz = Wizard(ui, args, args.state_file, args.log_file, interactive=interactive,
                 choices=choices, start=start_screen)
    return wiz.run()


def print_diagnose(args: argparse.Namespace, ui: BaseUI) -> int:
    """Print the mode table and watcher probe status, then exit."""
    probes = detect_modes(args, ui)
    watcher = UsbWatcher(args.watch_interval, args.adb_path)
    ui.table("WATCHER PROBES", ["PROBE", "STATUS", "NOTE"],
             [[name, "OK" if ok else "UNAVAILABLE", note]
              for name, ok, note in watcher.report()])
    devices = watcher.snapshot()
    ui.table("MODE DIAGNOSIS", ["MODE", "STATUS", "DETAIL"],
             [[p.mode, "READY" if p.ok else "OFFLINE", p.detail] for p in probes])
    ui.say("Cable devices now: " + (", ".join(describe_device(d) for d in sorted(devices))
                                    or "none"), "info")
    ui.say(f"Recommended mode: {recommend_mode(probes)}", "mode")
    return 0


@dataclass(frozen=True)
class CheckResult:
    """Outcome of one self-test check."""

    name: str
    status: str   # "PASS", "WARN" or "FAIL"
    reason: str
    fix: str = ""


SELF_TEST_INFO = SuccessInfo(pin="2580", mode="self-test", pin_length=4, attempts=42,
                             run_attempts=42, elapsed=3.0, phase="dictionary",
                             transport_errors=0)


def _check_python() -> CheckResult:
    """Python must be 3.11 or newer."""
    found = ".".join(str(v) for v in sys.version_info[:3])
    if sys.version_info >= (3, 11):
        return CheckResult("Python >= 3.11", "PASS", f"Python {found}")
    return CheckResult("Python >= 3.11", "FAIL", f"Python {found} is too old",
                       "pkg install -y python")


def _check_imports() -> CheckResult:
    """The UI must render with rich when present, and with the stdlib always."""
    name = "Imports (rich or stdlib fallback)"
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink):
            PlainUI(color=False, unicode_ok=False).success(SELF_TEST_INFO)
            if HAS_RICH:
                RichUI(color=False).success(SELF_TEST_INFO)
    except Exception as exc:  # any rendering error is a real failure
        return CheckResult(name, "FAIL", f"rendering failed: {exc}", "./install.sh")
    detail = "rich importable; rich and plain UIs render" if HAS_RICH \
        else "rich missing; stdlib plain UI renders"
    return CheckResult(name, "PASS", detail)


def _check_adb() -> CheckResult:
    """adb is only needed for Mode A, so a missing adb is a warning."""
    name = "adb binary"
    if shutil.which("adb") is None:
        return CheckResult(name, "WARN", "adb not found (needed only for Mode A)",
                           "pkg install -y android-tools")
    try:
        proc = subprocess.run(["adb", "version"], capture_output=True, text=True,
                              timeout=10, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult(name, "WARN", f"adb version failed: {exc}",
                           "pkg install -y android-tools")
    first = proc.stdout.splitlines()[0] if proc.stdout.strip() else "no output"
    if proc.returncode == 0:
        return CheckResult(name, "PASS", first)
    return CheckResult(name, "WARN", "adb version returned an error",
                       "pkg install -y android-tools")


def _check_dirs() -> CheckResult:
    """state/ and logs/ must exist and be writable."""
    name = "state/ and logs/ writable"
    try:
        for folder in (STATE_DIR, LOGS_DIR):
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
    except OSError as exc:
        return CheckResult(name, "FAIL", str(exc), f"mkdir -p {STATE_DIR} {LOGS_DIR}")
    return CheckResult(name, "PASS", "state/ and logs/ exist and accept writes")


def _check_requirements() -> CheckResult:
    """Every package listed in requirements.txt must import."""
    name = "requirements.txt packages"
    req = BASE_DIR / "requirements.txt"
    if not req.is_file():
        return CheckResult(name, "FAIL", "requirements.txt not found",
                           "git pull   (or re-clone the repository)")
    module_for = {"rich": "rich", "pyserial": "serial"}
    names: list[str] = []
    for raw in req.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            names.append(re.split(r"[<>=!~\[; ]", line, maxsplit=1)[0].lower())
    missing = [pkg for pkg in names
               if importlib.util.find_spec(module_for.get(pkg, pkg.replace("-", "_")))
               is None]
    if missing:  # both packages have fallbacks, so this is a warning only
        return CheckResult(name, "WARN", f"not importable: {', '.join(missing)}",
                           "pip install -r requirements.txt")
    return CheckResult(name, "PASS", f"{len(names)} package(s) importable")


def _check_dry_run() -> CheckResult:
    """A complete simulated run must finish without exceptions."""
    name = "Dry-run simulation"
    tmp = Path(tempfile.mkdtemp(prefix="pincracker-selftest-"))
    try:
        args = build_parser().parse_args(["--dry-run", "--strategy", "dictionary",
                                          "--delay", "0"])
        target = dictionary_pins(4)[5]
        session = Session(pin_length=4, strategy="dictionary", delay=0.0, mode="dry-run")
        with contextlib.redirect_stdout(io.StringIO()):
            result = run_search(PlainUI(color=False, unicode_ok=False), DryRunTransport(target),
                                session, args, tmp / "state.json", tmp / "attempts.jsonl")
        if not result.found or result.pin != target:
            return CheckResult(name, "FAIL", "simulated run did not find the target PIN",
                               "python pincracker.py --dry-run --dry-run-pin 2580")
        lines = (tmp / "attempts.jsonl").read_text(encoding="utf-8").splitlines()
        if len(lines) != result.attempts:
            return CheckResult(name, "FAIL", "attempt log and attempt count disagree",
                               "python pincracker.py --dry-run")
        return CheckResult(name, "PASS",
                           f"{result.attempts} simulated attempts, PIN {result.pin} found")
    except Exception as exc:  # any exception is a real failure
        return CheckResult(name, "FAIL", f"exception: {exc}",
                           "python pincracker.py --dry-run")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _check_state() -> CheckResult:
    """A session must be written and re-read with identical content."""
    name = "State save and re-read"
    tmp = Path(tempfile.mkdtemp(prefix="pincracker-state-"))
    try:
        path = tmp / "session.json"
        original = Session(pin_length=6, strategy="full", delay=1.2, mode="adb",
                           attempts=42, phase="exhaustive", phase_index=7)
        original.save(path)
        loaded = Session.load(path)
        if loaded is None or (loaded.attempts, loaded.pin_length, loaded.phase_index) \
                != (42, 6, 7):
            return CheckResult(name, "FAIL", "session did not round-trip intact",
                               "rm -f state/session.json")
        return CheckResult(name, "PASS", "session written, re-read, and verified")
    except (OSError, ValueError) as exc:
        return CheckResult(name, "FAIL", str(exc), "rm -f state/session.json")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _check_ctrl_c() -> CheckResult:
    """SIGINT must raise KeyboardInterrupt so the engine can save state."""
    name = "Ctrl-C (SIGINT) handler"
    if signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
        return CheckResult(name, "FAIL", "SIGINT handler was replaced by something else",
                           "python pincracker.py --self-test")
    try:
        signal.raise_signal(signal.SIGINT)
        time.sleep(0.05)
    except KeyboardInterrupt:
        return CheckResult(name, "PASS", "SIGINT raises KeyboardInterrupt; state is saved")
    return CheckResult(name, "FAIL", "SIGINT did not raise KeyboardInterrupt",
                       "python pincracker.py --self-test")


def _check_deps() -> CheckResult:
    """Imports and requirements.txt packages, reported as one check."""
    name = "Dependencies (imports and requirements.txt)"
    imp, req = _check_imports(), _check_requirements()
    statuses = (imp.status, req.status)
    worst = "FAIL" if "FAIL" in statuses else "WARN" if "WARN" in statuses else "PASS"
    fix = next((r.fix for r in (imp, req) if r.status != "PASS" and r.fix), "")
    return CheckResult(name, worst, f"imports: {imp.reason}; requirements: {req.reason}", fix)


def _check_wizard() -> CheckResult:
    """Every wizard screen renders, input is validated, and 0 keeps the choices."""
    name = "Wizard screens, input, back-navigation"
    tmp = Path(tempfile.mkdtemp(prefix="pincracker-wizard-"))
    problems: list[str] = []
    try:
        args = build_parser().parse_args([])
        args.mode_explicit = False
        args.state_file = tmp / "session.json"
        args.log_file = tmp / "attempts.jsonl"
        def connector(_mode: str) -> Choice:
            return Choice("manual", "self-test", [], frozenset(),
                          transport=DryRunTransport("000000"))

        def scripted(answers: list[str]) -> Callable[[str], str]:
            pending = list(answers)

            def reader(_prompt: str) -> str:
                if not pending:
                    raise EOFError
                return pending.pop(0)
            return reader

        def make(start: str, answers: list[str], choices: WizardChoices) -> Wizard:
            return Wizard(PlainUI(color=False), args, args.state_file, args.log_file,
                          interactive=True, choices=choices, start=start,
                          reader=scripted(answers), connector=connector,
                          runner=lambda _wiz: 0)

        sink = io.StringIO()
        with contextlib.redirect_stdout(sink):
            # 1. render: ENTER on every screen walks all seven screens in order.
            walk = make("welcome", [""] * 12, WizardChoices())
            if walk.run() != 0 or walk.visited != list(SCREENS):
                problems.append("screens did not render in order")
            # 2. input validation: bad answers are refused and the good one is kept.
            check = make("mode", ["9", "5", ""], WizardChoices())
            check.run()
            if check.choices.mode != "manual":
                problems.append("mode menu did not accept 5 after invalid 9")
            if parse_length_choice("4") is not None or parse_length_choice("2") != 6:
                problems.append("length parser accepts the wrong values")
            if parse_confirm_choice("maybe") is not None or parse_mode_choice("0") is not None:
                problems.append("yes/no or mode parser accepts invalid input")
            # 3. back-navigation: 0 on digits goes to wait, and choices survive.
            held = WizardChoices(mode="manual", length=8)
            back = make("digits", ["0"], held)
            back.run()
            if back.visited[:2] != ["digits", "wait"]:
                problems.append("b on digits did not return to connection wait")
            if (back.choices.mode, back.choices.length) != ("manual", 8):
                problems.append("choices were lost after going back")
            # 4. Ctrl+C-style stop: progress is saved on the screen being shown.
            saved = load_wizard_progress(args.state_file)
            if saved is None or saved[0] != "wait" or saved[1].length != 8:
                problems.append("wizard progress was not saved on stop")
    except (OSError, ValueError, KeyError) as exc:
        problems.append(f"unexpected error: {exc}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if problems:
        return CheckResult(name, "FAIL", "; ".join(problems),
                           "python pincracker.py (run the wizard once to see the error)")
    return CheckResult(name, "PASS", "7 screens render, input is checked, 0 keeps choices")


SELF_TESTS: tuple[tuple[str, Callable[[], CheckResult]], ...] = (
    ("Python >= 3.11", _check_python),
    ("Dependencies (imports and requirements.txt)", _check_deps),
    ("adb binary", _check_adb),
    ("state/ and logs/ writable", _check_dirs),
    ("Dry-run simulation", _check_dry_run),
    ("State save and re-read", _check_state),
    ("Wizard screens, input, back-navigation", _check_wizard),
    ("Ctrl-C (SIGINT) handler", _check_ctrl_c),
)


def run_self_test(args: argparse.Namespace) -> int:
    """Run the eight installation checks and report PASS / WARN / FAIL.

    Returns:
        0 when no check failed (warnings are allowed), 1 otherwise.
    """
    ui = PlainUI(color=want_color(args.no_color), unicode_ok=utf8_terminal())
    ui.box("SELF-TEST", [f"{APP_NAME} v{VERSION}", f"{len(SELF_TESTS)} checks"], "info",
           width=44, center=True)
    status_style = {"PASS": "success", "WARN": "warn", "FAIL": "failure"}
    status_sym = {"PASS": "success", "WARN": "warn", "FAIL": "failure"}
    failures = 0
    for name, check in SELF_TESTS:
        try:
            result = check()
        except Exception as exc:  # a crashing check is reported, never raised
            result = CheckResult(name, "FAIL", f"unexpected error: {exc}",
                                 "python pincracker.py --self-test")
        style = status_style[result.status]
        print(ui.paint(f"{ui.symbol(status_sym[result.status])} {result.status:<4}  "
                       f"{result.name}", style))
        for line in textwrap.wrap(result.reason, MAX_WIDTH - 7) or [""]:
            print(f"       {line}")
        if result.status == "FAIL":
            failures += 1
            for line in textwrap.wrap(f"Fix: {result.fix}", MAX_WIDTH - 7):
                print(ui.paint(f"       {line}", "failure"))
    print()
    if failures:
        ui.say(f"{failures} check(s) failed. Fix the items above, then run "
               "./run.sh --self-test", "failure")
        return 1
    ui.say("All checks passed. PinCracker-Termux is ready.", "success")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    """Entry point: self-test, diagnose, dry-run, or a live watched run."""
    args = build_parser().parse_args(argv)
    args.mode_explicit = args.mode is not None
    args.mode = args.mode or "auto"
    args.state_file = Path(args.state_path) if args.state_path else STATE_FILE
    args.log_file = Path(args.log_path) if args.log_path else LOG_FILE
    with contextlib.suppress(AttributeError, ValueError):
        sys.stdout.reconfigure(errors="replace")  # never crash on odd glyphs
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if args.self_test:
        return run_self_test(args)

    ui = make_ui(args.plain, args.no_color)
    ui.banner()
    if not HAS_RICH and not args.plain:
        ui.say("rich is not installed — using plain-text mode (everything still works).",
               "warn")
    if args.diagnose:
        return print_diagnose(args, ui)
    try:
        if args.dry_run:
            return run_dry(args, ui)
        return run_live(args, ui)
    except KeyboardInterrupt:  # Ctrl+C during cable wait, probes, or prompts
        ui.say("Interrupted — nothing lost. Run ./run.sh --resume to continue.", "warn")
        return 130
    finally:
        if not args.dry_run:
            release_wake_lock()


if __name__ == "__main__":
    sys.exit(main())
