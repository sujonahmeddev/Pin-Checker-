"""Color semantics and portrait-friendly formatting helpers.

Designed for a 5-inch Android screen in Termux (~44-56 columns). Avoids
TrueColor/256-color codes, box-drawing-heavy layouts, and wide multi-column
tables; uses the 16-color ANSI palette that every Termux build supports.
"""

from __future__ import annotations

from pathlib import Path

from rich.console import Console

# Semantic color tokens.
SUCCESS = "bold green"
PROGRESS = "bold yellow"
FAILURE = "bold red"
INFO = "cyan"
MODE_SWITCH = "bold magenta"
MUTED = "dim"
PIN = "bold white"

# Narrow portrait layout width (columns).
MAX_WIDTH = 54

console = Console(
    force_terminal=None,
    color_system="standard",
    highlight=False,
    soft_wrap=True,
    width=None,
)


def narrow_width() -> int:
    """Return a safe render width for portrait phone screens."""
    return min(console.width or MAX_WIDTH, MAX_WIDTH)


def short_path(path: Path | str, limit: int = 32) -> str:
    """Abbreviate long paths from the left so they fit narrow panels."""
    text = str(path)
    if len(text) <= limit:
        return text
    tail = text[-(limit - 1):]
    sep = tail.find("/")
    return ("…" + tail[sep + 1:]) if sep != -1 else ("…" + tail)


def format_duration(seconds: float) -> str:
    """Format seconds as a short human-readable duration."""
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


def format_eta(seconds: float) -> str:
    """Format ETA, switching to days/years for exhaustive 6/8-digit runs."""
    if seconds > 365 * 24 * 3600:
        return f"{seconds / (365 * 24 * 3600):.1f}y"
    return format_duration(seconds)
