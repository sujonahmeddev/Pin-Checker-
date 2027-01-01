# PinCracker-Termux

A resumable, two-phase numeric PIN recovery utility built for **Termux on Android**.
It runs on your primary phone and drives a **second Android phone you own** over a
USB OTG cable using ADB (Android Debug Bridge).

> **Important:** This is a personal-use utility for recovering access to your own
> device. Only use it on hardware you own or have explicit, written permission to
> test. Android enforces rate limiting and may wipe data after too many failed
> unlock attempts; use at your own risk and back up important data first.

---

## Table of contents

- [What it does](#what-it-does)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Setting up the target phone (OTG + USB debugging)](#setting-up-the-target-phone-otg--usb-debugging)
- [Quick start](#quick-start)
- [Command-line options](#command-line-options)
- [How the two-phase strategy works](#how-the-two-phase-strategy-works)
- [Resume, logs, and progress](#resume-logs-and-progress)
- [Dry run and tests](#dry-run-and-tests)
- [Expected runtime estimates](#expected-runtime-estimates)
- [Troubleshooting](#troubleshooting)
- [Project structure](#project-structure)
- [Getting started on GitHub](#getting-started-on-github)

---

## What it does

For every candidate PIN, PinCracker-Termux:

1. Wakes the target screen (and swipes up to reveal the PIN pad if needed).
2. Clears any existing input with repeated `KEYCODE_DEL` events.
3. Types the candidate digits with `input text`.
4. Submits with `KEYCODE_ENTER` (or `KEYCODE_DPAD_CENTER`).
5. Inspects `dumpsys window` / `dumpsys activity activities` / `dumpsys keyguard`
   to decide whether the lock screen was dismissed.
6. Writes a timestamped `SUCCESS` or `FAIL` line to the log and atomically saves
   a resume checkpoint.

The interface is built with `rich`: a colored banner, configuration table, live
progress bar, live statistics panel (attempts, phase, current PIN, ETA, last
focus), and a final summary table.

## Prerequisites

| Requirement | Notes |
| --- | --- |
| **Termux** (primary phone) | Install from [F-Droid](https://f-droid.org/packages/com.termux/) or the official GitHub releases. The Play Store build is outdated. |
| **Python 3.9+** | `pkg install python` |
| **ADB (`android-tools`)** | `pkg install android-tools` provides the `adb` binary in Termux. |
| **USB OTG cable / adapter** | Connects the target phone (USB-C or micro-USB) to the primary phone. Some phones need OTG enabled in Settings. |
| **USB Debugging on target** | Enabled in Developer options; the target must authorize the primary phone's ADB key. |
| **Rich** | `pip install -r requirements.txt` |

## Installation

On the **primary phone in Termux**:

```bash
pkg update && pkg upgrade
pkg install python android-tools git
pip install -r requirements.txt
```

Verify ADB works:

```bash
adb version
```

If `pip` complains about externally managed packages, create a virtual
environment:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Setting up the target phone (OTG + USB debugging)

1. On the **target** phone, open **Settings → About phone** and tap **Build number**
   7 times until "You are now a developer" appears.
2. Go to **Settings → Developer options** and enable **USB debugging**.
   (If offered, also enable **USB debugging (Security settings)** only if you
   understand its implications; standard USB debugging is sufficient.)
3. Set the screen lock to a **numeric PIN** of 4, 6, or 8 digits (patterns,
   passwords, and biometrics are not tested by this tool).
4. Connect the two phones with the **OTG cable**: target phone → OTG adapter →
   primary phone. If the target prompts for USB mode, choose **File transfer /
   MTP** or **Charge only** (debugging works in either mode on most devices).
5. On the primary phone, run `adb devices`. The target should appear with state
   `device`. On the target phone, accept the **"Allow USB debugging?"** dialog
   (tick "Always allow from this computer" to avoid re-prompting).
6. Keep the target phone awake enough for the first connection, and disable
   automatic screen lock timeouts if the screen turns off between attempts
   (the tool re-wakes it automatically, but a very short timeout slows things
   down).

Example:

```bash
$ adb devices
List of devices attached
R58M1234567    device
```

If the state is `unauthorized`, re-check the dialog on the target phone. If the
state is `offline`, unplug and reconnect the OTG cable.

## Quick start

From inside the `pincracker-termux` directory:

```bash
# Most common 4-digit PINs first, then all 10,000 combinations
python pincracker.py

# 6-digit PIN with a slower cadence for a laggy device
python pincracker.py --length 6 --delay 1.5

# 8-digit PIN, resuming an interrupted run
python pincracker.py --length 8 --resume

# Preview the UI and logic without touching any device
python pincracker.py --dry-run --dry-run-pin 1234 --delay 0
```

Press **Ctrl+C** at any time; the current checkpoint is saved and you can
resume with `--resume`.

## Command-line options

| Option | Default | Description |
| --- | --- | --- |
| `-l, --length {4,6,8}` | `4` | Number of digits in the target PIN. |
| `-d, --delay SECONDS` | `1.2` | Pause between attempts (raise to `1.5–2.0` if the target UI lags). |
| `--dictionary, --dict-path PATH` | `data/common_pins.json` | Phase A JSON dictionary (mapping of length → PIN list, or a flat list). |
| `-r, --resume` | off | Continue from the last tested index in the state file. |
| `--log-path, --log PATH` | `pincracker.log` | Timestamped attempt log. |
| `--state-path PATH` | `<log stem>.state.json` | Resume checkpoint file. |
| `-s, --serial SERIAL` | auto | ADB serial when more than one device is attached. |
| `--adb-path PATH` | `adb` | Path to the `adb` executable. |
| `--submit-key {enter,dpad_center}` | `enter` | Keyevent used to submit the PIN. |
| `--no-swipe` | off | Skip the "swipe up to unlock" gesture after waking. |
| `--max-attempts N` | unlimited | Stop after N attempts in this run (handy for testing). |
| `--dry-run` | off | Simulate all attempts; no ADB commands are executed. |
| `--dry-run-pin PIN` | none | PIN that succeeds in `--dry-run` mode. |
| `-y, --yes` | off | Skip the interactive "Begin search?" confirmation. |
| `--version` | — | Print version and exit. |

## How the two-phase strategy works

- **Phase A — curated dictionary (fast wins).** Loads `data/common_pins.json`,
  keeps entries matching the chosen length, removes duplicates, and tries them
  in order. The shipped lists include all classic patterns (`1234`, `0000`,
  `2580`, `123456`, `12345678`, …), repeated digits, years, keypad walks, and
  common date formats. You can edit the JSON to add guesses about your own PIN
  (birthdays, anniversaries, etc.) before running.
- **Phase B — exhaustive brute force (guaranteed coverage).** Lazily walks
  every zero-padded combination from `000…0` to `999…9` using
  `itertools.product`, starting at the exact saved index on resume. Nothing is
  materialized in memory, so even 100 million candidates use a constant amount
  of RAM.

Each attempt takes roughly `--delay` + 0.3–0.8 s of ADB/dumpsys overhead.
Transient ADB errors (device offline, transport reset, timeouts) are retried
with exponential backoff, and the device is re-detected automatically; after
5 consecutive failed cycles the run stops cleanly and saves progress.

## Resume, logs, and progress

- **Log (`pincracker.log`)** — one line per attempt:
  ```
  # timestamp | result | phase | index | pin | detail
  2027-01-01T06:12:33+0000 | FAIL | dictionary | 0 | 1234 | keyguard still showing
  2027-01-01T06:12:35+0000 | SUCCESS | dictionary | 7 | 2580 | keyguard not showing
  ```
- **State (`pincracker.state.json`)** — written atomically after every attempt:
  phase, dictionary index, brute-force index, total attempts, elapsed seconds,
  smoothed latency, and found PIN. Running with `--resume` restores the exact
  position. Running without `--resume` deletes the old checkpoint and starts
  over (the log is appended to).
- **Progress / ETA** — the live bar covers both phases; ETA is computed from an
  exponentially smoothed per-attempt latency and the exact number of remaining
  candidates. For large lengths it is displayed in days or years.

> **Privacy:** the log and state files contain every tested PIN, including the
> successful one. Delete them when you are done:
> `rm -f pincracker.log pincracker.state.json`

## Dry run and tests

Validate the installation on your computer or phone without an OTG device:

```bash
python pincracker.py --dry-run --dry-run-pin 2580 --delay 0
python pincracker.py --dry-run --length 6 --max-attempts 10 --delay 0
python -m unittest discover -s tests -v
```

## Expected runtime estimates

Assuming `--delay 1.2` plus ~0.5 s of ADB overhead ≈ **1.7 s per attempt**
(24/7 continuous operation, no lockouts):

| PIN length | Phase A | Phase B combinations | Worst-case total time |
| --- | --- | --- | --- |
| 4 digits | 118 common PINs | 10,000 | **~4.7 hours** |
| 6 digits | 88 common PINs | 1,000,000 | **~20 days** |
| 8 digits | 52 common PINs | 100,000,000 | **~5.4 years** |

Formula: `total_seconds ≈ (10^length + dictionary_size) × (delay + 0.5)`.
Phase A takes only a few minutes and covers a large share of real-world PINs.
Because 6- and 8-digit exhaustive searches are impractical on battery power,
start with Phase A and targeted custom dictionary entries before committing to
Phase B. Note also that Android enforces progressive lockout after repeated
wrong PINs (e.g. 30 s, 1 min, 5 min, or factory reset), so real runs can be
slower than the estimates — increase `--delay` accordingly or add longer
pauses if your device throttles attempts.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `adb` not found | `pkg install android-tools`, then `adb version`. |
| `No authorized ADB device found` | Check the OTG cable/adapter (data-capable, not charge-only), enable **USB debugging** on the target, and accept the RSA authorization dialog. Run `adb devices` to inspect state. |
| Device shows `unauthorized` | Revoke USB debugging authorizations in Developer options on the target, reconnect, and accept the prompt again. |
| Device shows `offline` | Unplug/replug the OTG cable, `adb kill-server && adb start-server`, and restart Termux. |
| Attempts always report FAIL even for the right PIN | Increase `--delay` to `1.5–2.0`; try `--submit-key dpad_center`; try `--no-swipe` on older Android versions; check `pincracker.log` to see the reported focus (`Last focus` in the stats panel). Some OEM lock screens require an extra tap on "OK" — add it via `input keyevent 23` in `core/adb.py:submit()`. |
| Screen keeps turning off | In target Settings, extend "Screen timeout" to 5–10 minutes or enable "Stay awake while charging". The tool calls `KEYCODE_WAKEUP` / `KEYCODE_POWER` whenever the display is asleep. |
| Attempts are slow | Lower `--delay` (minimum ~0.6 s on fast devices). Each cycle runs several `adb shell` calls; USB OTG latency adds up. |
| Timestamps stop / daemon errors | Re-seat the OTG cable. The engine retries transient errors with backoff and re-detects the device. |
| Want to start over | Run without `--resume`; the stale state file is removed automatically. To also clear history: `rm -f pincracker.log pincracker.state.json`. |
| Wrong PIN length chosen | Re-run with the correct `--length` (without `--resume`); a state file from another length is ignored. |

## Project structure

```
pincracker-termux/
├── pincracker.py          # CLI entry point, argparse, rich UI
├── core/
│   ├── __init__.py
│   ├── adb.py             # ADB wrapper: connect, keyevents, unlock detection
│   ├── engine.py          # dictionary + brute force, logging, resume state
│   └── config.py          # defaults, keycodes, constants
├── data/
│   └── common_pins.json   # Phase A dictionary
├── tests/
│   └── test_pincracker.py # unit tests (no device needed)
├── requirements.txt       # rich
├── README.md              # this guide
└── .gitignore
```

## Getting started on GitHub

To publish this folder as its own repository, run from inside
`pincracker-termux/`:

```bash
cd pincracker-termux

git init
git add .
git commit -m "Initial release: PinCracker-Termux"

# Create an empty repository on GitHub first, then:
git remote add origin https://github.com/<YOUR_USERNAME>/<YOUR_REPO>.git
git branch -M main
git push -u origin main
```

To get the code onto your primary phone later:

```bash
pkg install git
git clone https://github.com/<YOUR_USERNAME>/<YOUR_REPO>.git
cd <YOUR_REPO>
pip install -r requirements.txt
python pincracker.py --dry-run
```
