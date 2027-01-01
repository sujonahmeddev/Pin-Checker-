#!/usr/bin/env python3
"""PinCracker-Termux: resumable, two-phase PIN recovery utility for Termux.

Runs on a primary Android phone inside Termux and drives a second, personally
owned Android phone over USB OTG using ADB. Use only on devices you own or are
explicitly authorized to test.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Optional, Sequence

from rich.align import Align
from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.prompt import Confirm
from rich.table import Table
from rich.text import Text

from core import config
from core.adb import ADBClient, ADBDeviceNotFoundError, ADBError, ADBNotFoundError
from core.engine import (
    AttemptInfo,
    ResumeState,
    SearchEngine,
    SearchInterrupted,
    SearchResult,
    load_dictionary_pins,
)

console = Console()
logger = logging.getLogger("pincracker")


def build_parser() -> argparse.ArgumentParser:
    """Construct the command-line argument parser."""
    parser = argparse.ArgumentParser(
        prog="pincracker.py",
        description=(
            "Two-phase (dictionary + exhaustive) numeric PIN recovery over ADB "
            "for personal use on your own Android devices."
        ),
        epilog=(
            "Example: python pincracker.py --length 4 --delay 1.2 --resume\n"
            "Dry run: python pincracker.py --dry-run --dry-run-pin 1234"
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "-l", "--length",
        type=int,
        choices=config.ALLOWED_PIN_LENGTHS,
        default=config.DEFAULT_PIN_LENGTH,
        help="Number of digits in the target PIN.",
    )
    parser.add_argument(
        "-d", "--delay",
        type=float,
        default=config.DEFAULT_DELAY,
        help="Delay in seconds between attempts (increase if the UI lags).",
    )
    parser.add_argument(
        "--dictionary", "--dict-path",
        type=Path,
        default=config.DEFAULT_DICTIONARY_PATH,
        dest="dictionary",
        help="Path to the Phase A JSON dictionary.",
    )
    parser.add_argument(
        "-r", "--resume",
        action="store_true",
        help="Continue from the last tested index stored in the state file.",
    )
    parser.add_argument(
        "--log-path", "--log",
        type=Path,
        default=config.DEFAULT_LOG_PATH,
        dest="log_path",
        help="Path to the timestamped attempt log.",
    )
    parser.add_argument(
        "--state-path",
        type=Path,
        default=None,
        help="Path to the resume checkpoint (default: <log>.state.json).",
    )
    parser.add_argument(
        "-s", "--serial",
        default=None,
        help="ADB device serial (from 'adb devices'); auto-detected if omitted.",
    )
    parser.add_argument(
        "--adb-path",
        default=config.DEFAULT_ADB_PATH,
        help="Path to the adb executable.",
    )
    parser.add_argument(
        "--submit-key",
        choices=("enter", "dpad_center"),
        default="enter",
        help="Keyevent used to submit the typed PIN.",
    )
    parser.add_argument(
        "--no-swipe",
        action="store_true",
        help="Do not swipe up after waking (for older lock screens).",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=None,
        help="Stop after this many attempts in the current run (useful for tests).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate attempts without any ADB device.",
    )
    parser.add_argument(
        "--dry-run-pin",
        default=None,
        help="PIN that succeeds in --dry-run mode (for testing).",
    )
    parser.add_argument(
        "-y", "--yes",
        action="store_true",
        help="Skip the interactive start confirmation.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{config.APP_NAME} {config.APP_VERSION}",
    )
    return parser


def format_duration(seconds: float) -> str:
    """Format a duration in seconds as a compact human-readable string."""
    seconds = max(0.0, seconds)
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    return f"{minutes}m {secs}s"


def format_eta(seconds: float) -> str:
    """Return a nicer ETA string for very long exhaustive searches."""
    if seconds > 365 * 24 * 3600:
        return f"{seconds / (365 * 24 * 3600):.1f} years"
    return format_duration(seconds)


def resolve_dictionary_path(raw_path: Path) -> Path:
    """Resolve a dictionary path against CWD first, then the project root."""
    if raw_path.exists():
        return raw_path
    candidate = config.PROJECT_ROOT / raw_path
    return candidate if candidate.exists() else raw_path


def render_banner() -> None:
    """Print the colored Termux banner."""
    title = Text()
    title.append("P I N C R A C K E R", style="bold white")
    title.append("  ·  TERMUX", style="bold cyan")
    console.print(
        Panel(
            Align.center(title),
            border_style="cyan",
            padding=(1, 4),
            expand=False,
        )
    )
    console.print(
        Text.assemble(
            (f"  v{config.APP_VERSION} · Two-Phase ADB Lock-Screen Utility", "bold green"),
            ("  |  Personal use only", "dim"),
        )
    )


def render_config_table(
    args: argparse.Namespace,
    dictionary_count: int,
    device_info: Optional[dict[str, str]],
    state_path: Path,
    saved: Optional[ResumeState],
) -> Table:
    """Build the pre-run configuration summary table."""
    table = Table(title="Run Configuration", border_style="blue", show_header=False)
    table.add_column("Setting", style="bold cyan", no_wrap=True)
    table.add_column("Value")
    table.add_row("PIN length", f"{args.length} digits")
    table.add_row("Delay between attempts", f"{args.delay:.2f}s")
    table.add_row("Phase A dictionary", f"{dictionary_count} unique PINs")
    table.add_row("Phase B brute force", f"{10 ** args.length:,} combinations")
    table.add_row("Dictionary file", str(args.dictionary))
    table.add_row("Log file", str(args.log_path))
    table.add_row("Resume state", str(state_path))
    table.add_row("Resume mode", "[green]ENABLED[/]" if args.resume else "[dim]disabled[/]")
    table.add_row("Mode", "[yellow]DRY RUN[/]" if args.dry_run else "ADB (live)")
    if device_info:
        table.add_row(
            "Target device",
            f"{escape(device_info['model'])} · Android "
            f"{escape(device_info['release'])} (SDK {escape(device_info['sdk'])})",
        )
    if saved and args.resume:
        table.add_row(
            "Checkpoint",
            f"phase={saved.phase}, {saved.total_attempts:,} attempts already logged",
        )
    return table


class LiveDashboard:
    """Live progress bar plus a rich stats panel updated after each attempt."""

    def __init__(
        self,
        total: int,
        initial_completed: int = 0,
        initial_phase: str = config.PHASE_DICTIONARY,
    ) -> None:
        phase_label = (
            "[yellow]Phase A · Dict[/]" if initial_phase == config.PHASE_DICTIONARY
            else "[magenta]Phase B · Brute[/]"
        )
        self.progress = Progress(
            TextColumn("{task.fields[phase]}"),
            BarColumn(bar_width=None, complete_style="green", finished_style="bold green"),
            TextColumn("{task.completed}/{task.total}"),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            TimeRemainingColumn(),
            console=console,
            auto_refresh=False,
        )
        self.task_id = self.progress.add_task(
            "search",
            total=total,
            completed=initial_completed,
            phase=phase_label,
        )
        self._set_stats(f"{initial_completed:,}", phase_label, "—", "—", "ready")
        self.panel = Panel(self.stats, title="Live Statistics", border_style="cyan")
        self.live = Live(
            Group(self.progress, self.panel),
            console=console,
            refresh_per_second=4,
            transient=False,
        )

    def _set_stats(
        self, attempts: str, phase: str, current_pin: str, eta: str, last: str
    ) -> None:
        self.stats = Table.grid(padding=(0, 2))
        self.stats.add_column(style="bold cyan", no_wrap=True)
        self.stats.add_column()
        self.stats.add_row("Attempts", attempts)
        self.stats.add_row("Phase", phase)
        self.stats.add_row("Current PIN", current_pin)
        self.stats.add_row("ETA", eta)
        self.stats.add_row("Last focus", last)

    def update(self, info: AttemptInfo) -> None:
        """Refresh the progress bar and statistics from an attempt event."""
        phase_label = (
            "[yellow]Phase A · Dict[/]" if info.phase == config.PHASE_DICTIONARY
            else "[magenta]Phase B · Brute[/]"
        )
        self.progress.update(
            self.task_id,
            completed=info.total_attempts,
            phase=phase_label,
        )
        result_style = "bold green" if info.success else "bold red"
        self._set_stats(
            f"{info.total_attempts:,}",
            phase_label,
            f"[bold white]{info.pin}[/]",
            format_eta(info.eta),
            f"[{result_style}]{'SUCCESS' if info.success else 'FAIL'}[/] "
            f"[dim]{escape(info.detail)}[/]",
        )
        self.live.update(Group(self.progress, self.panel))
        self.progress.refresh()

    def __enter__(self) -> "LiveDashboard":
        self.live.__enter__()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.live.__exit__(*exc_info)


def render_summary(result: SearchResult, args: argparse.Namespace) -> None:
    """Print the final summary table and a clear success/failure banner."""
    table = Table(title="Run Summary", border_style="green" if result.found else "red")
    table.add_column("Metric", style="bold cyan")
    table.add_column("Value", justify="right")
    outcome = "[bold green]UNLOCKED[/]" if result.found else "[bold red]NOT FOUND[/]"
    table.add_row("Outcome", outcome)
    if result.found:
        table.add_row("PIN", f"[bold green]{result.pin}[/]")
    table.add_row("Total attempts", f"{result.total_attempts:,}")
    table.add_row("Phase A (dictionary)", f"{result.dictionary_attempts:,}")
    table.add_row("Phase B (brute force)", f"{result.bruteforce_attempts:,}")
    table.add_row("Elapsed", format_duration(result.elapsed))
    table.add_row(
        "Average / attempt",
        f"{result.elapsed / result.total_attempts:.2f}s"
        if result.total_attempts else "—",
    )
    table.add_row("Log file", str(args.log_path))
    console.print(table)

    if result.found:
        console.print(
            Panel(
                f"[bold green]SUCCESS![/] The lock screen was dismissed with PIN "
                f"[bold white]{result.pin}[/].\n"
                "[dim]Tip: delete the log and state files when you are done — "
                "they contain the PIN.[/]",
                title="Unlock Confirmed",
                border_style="green",
            )
        )
    else:
        message = result.error or "No matching PIN was found."
        console.print(
            Panel(
                f"[bold red]SEARCH STOPPED[/]\n{message}\n"
                f"[dim]Resume later with:[/] "
                f"[cyan]python pincracker.py --length {args.length} --resume[/]",
                title="No Unlock",
                border_style="red",
            )
        )


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point: parse options, verify the device, and run the search."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    render_banner()

    if args.delay < 0:
        console.print("[bold red]Error:[/] --delay cannot be negative.")
        return 2
    if args.max_attempts is not None and args.max_attempts < 1:
        console.print("[bold red]Error:[/] --max-attempts must be positive.")
        return 2
    if args.dry_run_pin is not None:
        if len(args.dry_run_pin) != args.length or not args.dry_run_pin.isdigit():
            console.print(
                f"[bold red]Error:[/] --dry-run-pin must be exactly "
                f"{args.length} digits."
            )
            return 2

    args.dictionary = resolve_dictionary_path(args.dictionary)
    try:
        dictionary_pins = load_dictionary_pins(args.dictionary, args.length)
    except (OSError, ValueError) as exc:
        console.print(Panel(f"[bold red]Dictionary error:[/] {exc}", border_style="red"))
        return 1
    if not dictionary_pins:
        console.print(
            f"[yellow]Warning:[/] no {args.length}-digit PINs found in "
            f"{args.dictionary}; starting directly with Phase B."
        )

    state_path = args.state_path or args.log_path.with_name(
        f"{args.log_path.stem}.state.json"
    )
    submit_key = (
        config.KEYCODE_DPAD_CENTER if args.submit_key == "dpad_center"
        else config.KEYCODE_ENTER
    )

    adb = ADBClient(
        adb_path=args.adb_path,
        serial=args.serial,
        submit_key=submit_key,
        swipe_to_unlock=not args.no_swipe,
        dry_run=args.dry_run,
        dry_run_pin=args.dry_run_pin,
    )

    device_info: Optional[dict[str, str]] = None
    if args.dry_run:
        console.print(
            Panel(
                "[yellow]DRY RUN[/] — simulating ADB attempts; no device is touched.",
                border_style="yellow",
            )
        )
    else:
        try:
            adb.ensure_connected()
            device_info = adb.get_device_info()
        except (ADBNotFoundError, ADBDeviceNotFoundError, ADBError) as exc:
            console.print(
                Panel(
                    f"[bold red]ADB setup error:[/] {exc}\n\n"
                    "[dim]Check 'adb devices', USB debugging authorization, and "
                    "the OTG cable. See the README troubleshooting section.[/]",
                    title="Device Not Ready",
                    border_style="red",
                )
            )
            return 1
        console.print(
            f"[green]✓[/] Connected to [bold]{escape(device_info['model'])}[/] "
            f"([dim]{adb.serial}[/])"
        )

    saved = None
    if args.resume and not args.dry_run:
        saved = ResumeState.load(state_path)
        if saved and saved.pin_length == args.length:
            console.print(
                f"[yellow]↻[/] Resuming from [bold]{saved.phase}[/] "
                f"({saved.total_attempts:,} attempts already logged)."
            )
        elif saved:
            console.print(
                "[yellow]Existing state has a different PIN length; "
                "starting fresh.[/]"
            )

    console.print(
        render_config_table(args, len(dictionary_pins), device_info, state_path, saved)
    )
    total_candidates = len(dictionary_pins) + 10 ** args.length
    if not args.dry_run and not args.yes and sys.stdin.isatty():
        if not Confirm.ask(
            f"Begin search over {total_candidates:,} candidates?",
            default=True,
            console=console,
        ):
            console.print("[dim]Aborted by user.[/]")
            return 0

    engine = SearchEngine(
        adb=adb,
        pin_length=args.length,
        delay=args.delay,
        dictionary_path=args.dictionary,
        log_path=args.log_path,
        state_path=state_path,
        resume=args.resume,
        max_attempts=args.max_attempts,
    )
    dashboard = LiveDashboard(
        total=total_candidates,
        initial_completed=engine.state.total_attempts,
        initial_phase=engine.state.phase,
    )

    try:
        with dashboard:
            try:
                result = engine.run()
            except SearchInterrupted:
                console.print(
                    Panel(
                        "[bold yellow]Interrupted.[/] Progress saved.\n"
                        f"Resume with: [cyan]python pincracker.py --length "
                        f"{args.length} --resume[/]",
                        title="Ctrl+C",
                        border_style="yellow",
                    )
                )
                return 130
    except (OSError, ValueError, ADBError) as exc:
        console.print(Panel(f"[bold red]Fatal error:[/] {exc}", border_style="red"))
        return 1

    render_summary(result, args)
    return 0 if result.found else 1


if __name__ == "__main__":
    sys.exit(main())
