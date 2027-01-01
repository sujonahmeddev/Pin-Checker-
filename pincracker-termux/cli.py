#!/usr/bin/env python3
"""Command-line entry point for PinCracker-Termux v2.

Usage: python cli.py --mode auto --length 4 --dry-run --dry-run-pin 2580
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Optional, Sequence

from config import (
    ALLOWED_LENGTHS,
    APP_NAME,
    APP_VERSION,
    DEFAULT_DELAY,
    DEFAULT_DICTIONARY,
    DEFAULT_LENGTH,
    DEFAULT_LOG_PATH,
    DEFAULT_PHASE_C_LIMIT,
    DEFAULT_SERIAL_BAUD,
    DEFAULT_STATE_PATH,
    KEYCODE_DPAD_CENTER,
    KEYCODE_ENTER,
    MODE_ADB,
    MODE_BLUETOOTH,
    MODE_DRY_RUN,
    MODE_HID_SERIAL,
    MODE_MANUAL,
)
from engine.candidates import build_plan
from engine.detector import build_transports, detect_modes
from engine.search import SearchEngine, SearchInterrupted
from engine.state import SearchState, StructuredLogger
from ui.dashboard import Dashboard, render_banner, render_config, render_mode_report, render_summary
from ui.theme import console

logger = logging.getLogger("pincracker")


def build_parser() -> argparse.ArgumentParser:
    """Construct the full argparse interface."""
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description=(
            "Four-mode, resumable numeric PIN recovery for Termux. Works with "
            "USB Debugging ON (ADB), OFF (Bluetooth/USB HID bridge), or with "
            "no hardware at all (manual-assisted)."
        ),
        epilog="Use only on Android devices you own or are authorized to test.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    # Core search options.
    parser.add_argument("-l", "--length", type=int, choices=ALLOWED_LENGTHS,
                        default=DEFAULT_LENGTH, help="PIN digit length.")
    parser.add_argument("-d", "--delay", type=float, default=DEFAULT_DELAY,
                        help="Base seconds between attempts.")
    parser.add_argument("--dictionary", type=Path, default=DEFAULT_DICTIONARY,
                        help="Phase A dictionary JSON.")
    parser.add_argument("--hint", action="append", default=[],
                        help="Phase C hint (year, lucky number, date); repeatable.")
    parser.add_argument("--hints-file", type=Path, default=None,
                        help="JSON file containing a list of hint strings.")
    parser.add_argument("--phase-c-limit", type=int, default=DEFAULT_PHASE_C_LIMIT,
                        help="Maximum number of Phase C weighted candidates.")
    parser.add_argument("--max-attempts", type=int, default=None,
                        help="Stop after this many attempts in this invocation.")
    parser.add_argument("--lockout-model", choices=("none", "warn", "wait"),
                        default="warn", help="Model Android progressive lockouts.")

    # Mode selection.
    parser.add_argument("-m", "--mode",
                        choices=("auto", MODE_ADB, MODE_BLUETOOTH, MODE_HID_SERIAL,
                                 MODE_MANUAL),
                        default="auto", help="Operating mode; auto runs diagnostics.")
    parser.add_argument("--detect-only", action="store_true",
                        help="Print the mode decision report and exit.")

    # Persistence.
    parser.add_argument("-r", "--resume", action="store_true",
                        help="Resume from checkpoint (also automatic if valid).")
    parser.add_argument("--fresh", action="store_true",
                        help="Ignore any existing checkpoint and start over.")
    parser.add_argument("--log-path", type=Path, default=DEFAULT_LOG_PATH,
                        help="Structured JSONL log path.")
    parser.add_argument("--csv-log", type=Path, default=None,
                        help="Optional CSV log path.")
    parser.add_argument("--state-path", type=Path, default=DEFAULT_STATE_PATH,
                        help="JSON checkpoint path.")

    # Mode A (ADB).
    parser.add_argument("--adb-path", default="adb", help="Path to adb binary.")
    parser.add_argument("--adb-serial", default=None, help="ADB device serial.")
    parser.add_argument("--submit-key", choices=("enter", "dpad_center"),
                        default="enter", help="ADB submit keyevent.")
    parser.add_argument("--no-swipe", action="store_true",
                        help="Skip swipe-up after waking on older launchers.")

    # Mode B (Bluetooth HID).
    parser.add_argument("--ble-address", default=None,
                        help="Bluetooth address of the HID bridge.")
    parser.add_argument("--bt-classic", action="store_true",
                        help="Use Classic Bluetooth L2CAP HID instead of BLE.")

    # Mode C (USB serial HID bridge).
    parser.add_argument("--serial-port", default=None,
                        help="Serial device path (e.g. /dev/ttyUSB0).")
    parser.add_argument("--baud", type=int, default=DEFAULT_SERIAL_BAUD,
                        help="UART baud rate for Mode C.")

    # Blind-mode confirmation & simulation.
    parser.add_argument("--confirm-every", type=int, default=1,
                        help="Ask for hit/miss every N blind HID attempts.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Simulate all attempts with zero hardware.")
    parser.add_argument("--dry-run-pin", default=None,
                        help="PIN that succeeds in dry-run mode.")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="Skip interactive start confirmation.")
    parser.add_argument("--version", action="version",
                        version=f"{APP_NAME} {APP_VERSION}")
    return parser


def resolve_path(path: Path) -> Path:
    """Resolve a relative path against CWD first, then the project root."""
    if path.exists() or path.is_absolute():
        return path
    from config import PROJECT_ROOT
    candidate = PROJECT_ROOT / path
    return candidate if candidate.exists() else path


def load_hints(args: argparse.Namespace) -> list[str]:
    """Combine --hint values with an optional --hints-file list."""
    hints = list(args.hint)
    if args.hints_file:
        with args.hints_file.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        items = data.get("hints", data) if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise ValueError("--hints-file must contain a list of hint strings")
        hints.extend(str(item) for item in items)
    return list(dict.fromkeys(h.strip() for h in hints if h.strip()))


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run diagnostics, construct the plan, and execute the search."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    render_banner()

    if args.delay < 0 or args.max_attempts is not None and args.max_attempts < 1:
        console.print("[bold red]Error:[/] --delay must be >= 0 and "
                      "--max-attempts must be >= 1.")
        return 2
    if args.dry_run_pin is not None and (
        len(args.dry_run_pin) != args.length or not args.dry_run_pin.isdigit()
    ):
        console.print(f"[bold red]Error:[/] --dry-run-pin must be {args.length} digits.")
        return 2
    if args.resume and args.fresh:
        console.print("[bold red]Error:[/] --resume and --fresh are mutually exclusive.")
        return 2

    args.dictionary = resolve_path(args.dictionary)
    try:
        hints = load_hints(args)
        plan = build_plan(
            length=args.length,
            dictionary_path=args.dictionary,
            hints=hints,
            phase_c_limit=args.phase_c_limit,
        )
    except (OSError, ValueError) as exc:
        console.print(f"[bold red]Configuration error:[/] {exc}")
        return 1

    transports = build_transports(
        adb_path=args.adb_path,
        adb_serial=args.adb_serial,
        submit_key=KEYCODE_DPAD_CENTER if args.submit_key == "dpad_center"
        else KEYCODE_ENTER,
        no_swipe=args.no_swipe,
        serial_port=args.serial_port,
        ble_address=args.ble_address,
        bt_classic=args.bt_classic,
        dry_run_pin=args.dry_run_pin if args.dry_run else None,
    )
    report = detect_modes(transports)
    chosen = MODE_DRY_RUN if args.dry_run else (
        report.recommended if args.mode == "auto" else args.mode
    )
    if chosen == MODE_DRY_RUN:
        report = type(report)(
            results=report.results,
            recommended=MODE_DRY_RUN,
            reason="Dry-run simulation: all candidate delivery is mocked.",
        )
    render_mode_report(report, forced=chosen)
    if args.detect_only:
        return 0

    transport = transports[chosen]
    try:
        transport.prepare()
    except Exception as exc:
        console.print(
            f"[bold red]Mode {chosen} failed to start:[/] {exc}\n"
            "[cyan]Try --mode manual (no hardware) or check the README.[/]"
        )
        return 1

    state = SearchState(
        mode=chosen, length=args.length, plan_fingerprint=plan.fingerprint
    )
    existing = None if args.fresh or args.dry_run else SearchState.load(args.state_path)
    if existing:
        if (
            existing.mode == chosen
            and existing.length == args.length
            and existing.plan_fingerprint == plan.fingerprint
            and existing.phase != "done"
        ):
            state = existing
            console.print(
                f"[bold magenta]Resuming[/] {state.phase} at index "
                f"{state.phase_index} ({state.total_attempts:,} attempts logged)"
            )
        else:
            console.print(
                f"[bold yellow]Ignoring incompatible checkpoint[/] "
                f"(mode={existing.mode}, len={existing.length}); starting fresh."
            )
    elif args.resume:
        console.print("[yellow]No valid checkpoint found; starting fresh.[/]")

    render_config(
        mode=chosen, length=args.length, delay=args.delay, plan_total=plan.total,
        log_path=args.log_path, state_path=args.state_path, state=state,
        lockout_model=args.lockout_model,
    )
    try:
        logger_obj = StructuredLogger(args.log_path, args.csv_log)
        engine = SearchEngine(
            transport=transport,
            plan=plan,
            state=state,
            state_path=args.state_path,
            logger=logger_obj,
            delay=args.delay,
            max_attempts=args.max_attempts,
            lockout_model=args.lockout_model,
            confirm_every=args.confirm_every,
        )
        state.save(args.state_path)
        dashboard = Dashboard(
            total=plan.total,
            initial_completed=state.total_attempts,
            mode=chosen,
        )
        try:
            with dashboard:
                engine.on_event = dashboard.update
                result = engine.run()
        except SearchInterrupted:
            console.print(
                f"[bold yellow]Interrupted — state saved at {args.state_path}.[/]\n"
                f"[cyan]Resume with: python cli.py --mode {chosen} "
                f"--length {args.length} --resume[/]"
            )
            return 130
        render_summary(result, chosen, args.log_path, args.state_path)
        return 0 if result.found else 1
    except (OSError, ValueError) as exc:
        console.print(f"[bold red]Fatal error:[/] {exc}")
        return 1
    finally:
        transport.close()


if __name__ == "__main__":
    sys.exit(main())
