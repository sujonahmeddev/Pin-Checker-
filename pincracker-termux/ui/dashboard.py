"""Rich terminal rendering: banner, mode report, live progress, summary cards."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from rich.align import Align
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table
from rich.text import Text

from config import APP_VERSION, PHASE_LABELS
from engine.detector import DetectionReport
from engine.search import SearchEvent, SearchResult
from engine.state import SearchState
from ui.theme import (
    FAILURE,
    INFO,
    MODE_SWITCH,
    MUTED,
    PIN,
    PROGRESS,
    SUCCESS,
    console,
    format_duration,
    format_eta,
    narrow_width,
    short_path,
)


def render_banner() -> None:
    """Print the compact portrait-safe application banner."""
    title = Text("PINCRACKER", style="bold white")
    title.append(" · TERMUX", style="bold cyan")
    panel = Panel(
        Align.center(title),
        subtitle=f"v{APP_VERSION} · four-mode PIN recovery",
        border_style="cyan",
        padding=(1, 2),
        width=min(narrow_width(), 38),
    )
    console.print(Align.center(panel))
    console.print(Align.center(Text("Own devices only · fully offline", style=MUTED)))


def render_mode_report(report: DetectionReport, forced: Optional[str] = None) -> None:
    """Print the diagnostic decision report with color-coded badges."""
    table = Table.grid(padding=(0, 1), expand=False)
    table.add_column(style=INFO, no_wrap=True, width=14)
    table.add_column()
    for result in report.results:
        badge = SUCCESS if result.available else MUTED
        table.add_row(
            result.mode,
            Text(f"[{result.badge}]", style=badge) + " " + Text(result.detail, style=MUTED),
        )
    chosen = forced or report.recommended
    body = Group(
        table,
        Text(""),
        Text(f"Selected: {chosen}", style=MODE_SWITCH),
        Text(report.reason, style=INFO),
    )
    console.print(
        Panel(
            body,
            title="[bold cyan]Mode Detection Report[/]",
            border_style="cyan",
            width=narrow_width(),
        )
    )


def render_config(
    mode: str,
    length: int,
    delay: float,
    plan_total: int,
    log_path: Path,
    state_path: Path,
    state: SearchState,
    lockout_model: str,
) -> None:
    """Print a narrow two-column run configuration card."""
    table = Table.grid(padding=(0, 1))
    table.add_column(no_wrap=True, style=INFO, width=13)
    table.add_column(overflow="fold")
    rows = [
        ("Mode", mode),
        ("PIN length", f"{length} digits"),
        ("Delay", f"{delay:.2f}s"),
        ("Candidates", f"{plan_total:,}"),
        ("Lockout", lockout_model),
        ("Log", short_path(log_path)),
        ("State", short_path(state_path)),
        ("Resume", f"phase={state.phase}, idx={state.phase_index}" if state.total_attempts
         else "fresh run"),
    ]
    for label, value in rows:
        table.add_row(label, value)
    console.print(
        Panel(table, title="[bold cyan]Configuration[/]", border_style="cyan",
              width=narrow_width())
    )


class Dashboard:
    """Live progress bar plus compact statistics card, updated per attempt."""

    def __init__(self, total: int, initial_completed: int = 0, mode: str = "") -> None:
        self.progress = Progress(
            TextColumn("{task.fields[phase]}"),
            BarColumn(bar_width=12, complete_style="green", finished_style="bold green"),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            console=console,
            auto_refresh=False,
        )
        self.task_id = self.progress.add_task(
            "search", total=max(1, total), completed=initial_completed, phase=INFO
        )
        self.stats = Table.grid(padding=(0, 1))
        self.stats.add_column(no_wrap=True, width=10, style=INFO)
        self.stats.add_column(overflow="fold")
        self._set_stats(
            f"{initial_completed:,}", "starting", "—", "—", "—", "—", MUTED
        )
        self.live = Live(
            Group(
                self.progress,
                Panel(self.stats, title="Stats", border_style="cyan",
                      width=narrow_width()),
            ),
            console=console,
            refresh_per_second=4,
            transient=False,
        )

    def _set_stats(
        self,
        attempts: str,
        phase: str,
        pin: str,
        eta: str,
        rate: str,
        last: str,
        result_style: str,
    ) -> None:
        self.stats = Table.grid(padding=(0, 1))
        self.stats.add_column(no_wrap=True, width=10, style=INFO)
        self.stats.add_column(overflow="fold")
        self.stats.add_row("Attempts", attempts)
        self.stats.add_row("Phase", phase)
        self.stats.add_row("PIN", Text(pin, style=PIN))
        self.stats.add_row("ETA", eta)
        self.stats.add_row("Rate", rate)
        self.stats.add_row("Last", Text.assemble(
            (last.split("|")[0], result_style),
            (" " + last.split("|", 1)[1] if "|" in last else "", MUTED),
        ))

    def update(self, event: SearchEvent) -> None:
        """Refresh the live display from a search event."""
        phase_style = PROGRESS if event.phase == "dictionary" else MODE_SWITCH
        label = PHASE_LABELS.get(event.phase, event.phase)
        self.progress.update(
            self.task_id,
            completed=event.completed,
            total=max(1, event.total),
            phase=Text(label, style=phase_style),
        )
        result_style = SUCCESS if event.outcome.value == "SUCCESS" else (
            FAILURE if event.outcome.value == "FAILURE" else PROGRESS
        )
        tag = event.outcome.value
        self._set_stats(
            f"{event.completed:,}",
            label,
            event.candidate,
            format_eta(event.eta),
            f"{event.throughput:.2f}/s",
            f"{tag}|{event.detail[:36]}",
            result_style,
        )
        if event.lockout_notice:
            self.stats.add_row("Lockout", Text(event.lockout_notice, style=PROGRESS))
        self.live.update(
            Group(
                self.progress,
                Panel(self.stats, title="Stats", border_style="cyan",
                      width=narrow_width()),
            )
        )
        self.progress.refresh()

    def __enter__(self) -> "Dashboard":
        self.live.__enter__()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.live.__exit__(*exc_info)


def render_summary(
    result: SearchResult,
    mode: str,
    log_path: Path,
    state_path: Path,
) -> None:
    """Print the final summary card with green/red outcome semantics."""
    table = Table.grid(padding=(0, 1))
    table.add_column(no_wrap=True, width=13, style=INFO)
    table.add_column(overflow="fold")
    table.add_row("Outcome", "UNLOCKED" if result.found else "NOT FOUND")
    if result.pin:
        table.add_row("PIN", Text(result.pin, style=SUCCESS))
    table.add_row("Mode", mode)
    table.add_row("Attempts", f"{result.attempts:,}")
    table.add_row("Elapsed", format_duration(result.elapsed))
    table.add_row("Log", short_path(log_path))
    table.add_row("State", short_path(state_path))
    if result.error and not result.found:
        table.add_row("Note", result.error)
    border = "green" if result.found else "red"
    console.print(
        Panel(table, title="[bold]Run Summary[/]", border_style=border,
              width=narrow_width())
    )
    if result.found:
        console.print(Align.center(
            Text("SUCCESS — delete log & state files; they contain the PIN.",
                 style=SUCCESS)
        ))
    else:
        console.print(Align.center(
            Text("No match — re-run with --resume to continue.", style=FAILURE)
        ))
