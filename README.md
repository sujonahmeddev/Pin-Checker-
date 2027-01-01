# PinCracker-Termux

```
  ____  _       ____                _
 |  _ \(_)_ __ / ___|_ __ __ _  ___| | _____ _ __
 | |_) | | '_ \| |   | '__/ _` |/ __| |/ / _ \ '__|
 |  __/| | | | | |___| | | (_| | (__|   <  __/ |
 |_|   |_|_| |_|\____|_|  \__,_|\___|_|\_\___|_|
        PinCracker-Termux  v3.2.0 · single file
```

Recover the lock-screen PIN of **your own** Android phone from a second phone
running Termux. Offline, resumable, no root, no cloud, no telemetry.

> **Personal use on devices you own only.** Guessing PINs on someone else's
> device is illegal in most places. Read [Limitations](#limitations) first.

## Table of Contents

- [What it does](#what-it-does)
- [Quick Start](#quick-start)
- [Commands by Lifecycle](#commands-by-lifecycle)
  - [A. One-Time Setup](#a-one-time-setup)
  - [B. Running the Tool](#b-running-the-tool)
  - [C. Mode-Specific Commands](#c-mode-specific-commands)
  - [D. Health Checks](#d-health-checks)
  - [E. Session Control](#e-session-control)
  - [F. Logs, State and Cleanup](#f-logs-state-and-cleanup)
  - [G. Troubleshooting Commands](#g-troubleshooting-commands)
  - [H. Uninstall, Reset and Reinstall](#h-uninstall-reset-and-reinstall)
- [After Installation](#after-installation)
- [Exiting & Stopping](#exiting--stopping)
- [Guided wizard](#guided-wizard)
- [Auto-detect](#auto-detect)
- [Works WITHOUT USB Debugging](#works-without-usb-debugging)
- [Mode decision tree](#mode-decision-tree)
- [Mode C build guide](#mode-c-build-guide)
- [Worked example](#worked-example)
- [Troubleshooting](#troubleshooting)
- [Runtime estimates](#runtime-estimates)
- [Limitations](#limitations)
- [Command Reference](#command-reference)
- [Publishing to GitHub](#publishing-to-github)
- [Command Cheat Sheet](#command-cheat-sheet)

## What it does

PinCracker-Termux connects your locked secondary phone to your Termux phone
over a USB OTG cable. It picks a way to type PINs into the lock screen, chosen
automatically from the hardware it finds. It tries a short list of common PINs
first, then every PIN of your chosen length, and saves progress after each try
so you can stop and continue later.

## Quick Start

**1. Install** (one command, run once; it sets up everything and runs the self-test):

```bash
bash <(curl -s https://raw.githubusercontent.com/sujonahmeddev/Pin-Checker-/main/install.sh)
```

**2. Run** (one command; starts a fresh search):

```bash
~/Pin-Checker-/run.sh
```

Expected output after install:

```text
✓ Installation verified — run /data/data/com.termux/files/home/Pin-Checker-/run.sh
```

Expected output when the tool starts:

```text
Press ENTER to continue
Enter your choice [1-5] (ENTER = current):
```

## Commands by Lifecycle

### A. One-Time Setup

Use this once, on a new Termux install. It is safe to run again later.

```bash
cd Pin-Checker- && bash install.sh
```

Use this after `install.sh` if you skipped it and only need the launcher.

```bash
chmod +x run.sh install.sh
```

Use this to let Termux read shared storage (optional, not required by the tool).

```bash
termux-setup-storage
```

### B. Running the Tool

Use this for every normal run. It auto-detects the cable and mode, and asks
only the PIN length the first time.

```bash
./run.sh
```

Use this to skip the length question, for a 4, 6 or 8 digit PIN.

```bash
./run.sh --length 6
```

Use this to archive the saved session and start from the beginning. Nothing is deleted; the old files go to `logs/archive/`.

```bash
./run.sh --fresh
```

Use this to ask the length again even though a session already exists.

```bash
./run.sh --wizard
```

Use this to search only the short common-PIN list, which takes about a minute.

```bash
./run.sh --strategy dictionary
```

Use this to slow down or speed up attempts (default 1.2 seconds).

```bash
./run.sh --delay 1.5
```

Use this to stop after a fixed number of attempts in this run.

```bash
./run.sh --max-attempts 500
```

Use this to turn the cable watcher off. Use it only if auto-detect misbehaves.

```bash
./run.sh --no-watch
```

Use this to poll the cable every 2 seconds instead of every 1 second.

```bash
./run.sh --watch-interval 2
```

Use this to turn colors off, for logs or a plain terminal.

```bash
./run.sh --no-color
```

### C. Mode-Specific Commands

Use this to force Mode A (ADB) and skip auto-detect. Needs USB debugging ON.

```bash
./run.sh --mode adb
```

Use this to pick the ADB device when more than one is attached.

```bash
./run.sh --mode adb --adb-serial "$(adb devices | awk 'NR==2{print $1}')"
```

Use this if `adb` is not on your PATH. It points to the binary directly.

```bash
./run.sh --mode adb --adb-path "$(command -v adb)"
```

Use this to skip the swipe-up gesture after waking the screen (Mode A).

```bash
./run.sh --mode adb --no-swipe
```

Use this to submit each PIN with the D-pad centre key instead of Enter (Mode A).

```bash
./run.sh --mode adb --submit-key dpad_center
```

Use this to force Mode C (USB HID keyboard, Pico firmware) and skip auto-detect.

```bash
./run.sh --mode usb-hid
```

Use this when the Pico's serial port is not found automatically.

```bash
./run.sh --mode usb-hid --serial-port /dev/ttyUSB0
```

Use this to force Mode B (Bluetooth keyboard). An address is optional.

```bash
./run.sh --mode ble-hid
```

Use this to use Classic Bluetooth HID instead of BLE (Mode B).

```bash
./run.sh --mode ble-hid --bt-classic
```

Use this to force Mode D (manual): the tool shows each PIN and you type it.

```bash
./run.sh --mode manual
```

Use this on terminals where rich is unavailable; it forces the plain UI.

```bash
./run.sh --plain
```

### D. Health Checks

Use this right after installing, to verify all 8 checks pass.

```bash
./run.sh --self-test
```

Use this to see which modes are ready right now, and which one is chosen.

```bash
./run.sh --diagnose
```

Use this to see whether the target is visible. `device` means ready; see
[After Installation](#after-installation) for the other states.

```bash
adb devices
```

Use this to check that adb itself works.

```bash
adb version
```

Use this to check that Python is the version the tool needs (3.11 or newer).

```bash
python --version
```

### E. Session Control

Use this to pause: press Ctrl+C. Progress is saved and you can resume later.

```bash
# Press Ctrl+C in the running terminal. Then resume with:
./run.sh --resume
```

Use this to resume after a pause, crash, or unplug. The `--resume` flag keeps the
saved session and logs. Without it, every start is a fresh search and the previous
session is moved to `logs/archive/`.

```bash
./run.sh --resume
```

Use this to stop a run that is not responding to Ctrl+C (from a second session).
`pkill` and `ps` come from the procps package.

```bash
pkg install -y procps && pkill -f pincracker.py
```

Use this to see which PinCracker processes are running, with their IDs.

```bash
ps -ef | grep "[p]incracker.py"
```

Use this as a last resort if a process ignores the normal stop. It force-stops the
first matching process and prints no message.

```bash
kill -9 "$(pgrep -f pincracker.py | head -n 1)"
```

Use this to release the wake lock if the run was stopped abnormally.

```bash
termux-wake-unlock
```

### F. Logs, State and Cleanup

Use this to see the saved progress: the PIN index, phase and attempt count.

```bash
cat state/session.json
```

Use this to see the last 5 attempts in the log.

```bash
tail -n 5 logs/attempts.jsonl
```

Use this to count how many attempts have been logged so far.

```bash
wc -l logs/attempts.jsonl
```

Use this to see the dry-run files separately. Dry runs never touch the real session.

```bash
cat state/dry-run.session.json && tail -n 3 logs/dry-run.jsonl
```

Use this to delete the saved session and start the search from zero next time.

```bash
rm -f state/session.json
```

Use this to delete every saved state and log. They contain the PINs you tried.

```bash
rm -rf state logs
```

### G. Troubleshooting Commands

These are diagnostic only. They change nothing on the device.

```bash
./run.sh --diagnose
```

```bash
./run.sh --self-test
```

Use this to run the whole pipeline with no hardware. If this fails, the tool is broken.

```bash
./run.sh --dry-run
```

Use this to check whether the Termux:API cable probe can see USB devices.

```bash
termux-usb -l
```

Use this to list USB devices the Linux kernel exposes to Termux.

```bash
ls /sys/bus/usb/devices
```

Use this to check the Python that the launcher runs.

```bash
python --version
```

### H. Uninstall, Reset and Reinstall

Use this to reset progress but keep the tool installed.

```bash
rm -rf state logs
```

Use this to reinstall the tool: update the code, then run the installer again.

```bash
git pull && bash install.sh
```

Use this to remove the Python packages the tool installed.

```bash
pip uninstall -y rich pyserial
```

Use this to remove the tool completely. This deletes all saved PINs and logs.

```bash
cd ~ && rm -rf Pin-Checker-
```

## After Installation

Work through these steps in order on a new install. Each one is a single
command.

**1. Verify it installed correctly.** Expect a ✓ PASS line for each check.

```bash
./run.sh --self-test
```

```text
✓ PASS  Python >= 3.11
✓ PASS  Imports (rich or stdlib fallback)
! WARN  adb binary
✓ PASS  state/ and logs/ writable
✓ PASS  requirements.txt packages
✓ PASS  Dry-run simulation
✓ PASS  State save and re-read
✓ PASS  Ctrl-C (SIGINT) handler

✓ All checks passed. PinCracker-Termux is ready.
```

A WARN is not a failure. The `adb` WARN only matters for Mode A.

**2. Confirm the device is detected.** Only needed if you plan to use Mode A.

```bash
adb devices
```

```text
List of devices attached
R58M12ABCDE	device
```

- `device` means the target is authorised and ready for Mode A.
- `unauthorized` means the target asks "Allow USB debugging?". Accept it on the
  target screen, then run `adb devices` again.
- `offline` means the link dropped. Unplug, re-plug, and run `adb devices` again.
- An empty list means no target is visible. Modes C and D still work without it.

**3. Start your first run.** The tool picks a mode and asks the PIN length.

```bash
./run.sh
```

**4. Do a safe practice run with no hardware.** It simulates a target and
touches nothing on a phone.

```bash
./run.sh --dry-run
```

**5. Check what mode was auto-selected.** It prints the probe table and the
recommended mode, without starting a search.

```bash
./run.sh --diagnose
```

**6. Find where the results live.** The session holds progress; the log holds
one line per attempt.

```bash
cat state/session.json
```

```bash
cat logs/attempts.jsonl
```

**7. Know what happens at the end.** When the PIN is found, the tool shows the
success screen (see the [worked example](#worked-example)). The same data is
saved under the `summary` key in `state/session.json`, and printed. The tool
sounds a terminal bell and releases the wake lock. It exits with code 0.
If the search runs out of candidates without a match, it prints a run summary
and exits with code 1. Re-running the tool continues from where it stopped.

## Exiting & Stopping

Every way to leave the tool, with the exact key or command.

| Action | Command / Keystroke | What Happens |
|---|---|---|
| Graceful exit | `Ctrl + C` | Saves state, prints "progress saved", releases wake lock, exits 130 |
| Leave at the PIN prompt | `Ctrl + D` at "Unlocked?" | Same as Ctrl+C: saves and exits 130 |
| Quit at the PIN prompt | `q` at "Unlocked? [y/N/q]" | Same as Ctrl+C (manual mode only) |
| Accept default length | `Ctrl + D` at "PIN length" | Not an exit: it takes the default 4 |
| Stop from another session | `pkill -f pincracker.py` | Hard stop; state is already saved |
| Force-stop a stuck process | `pkill -9 -f pincracker.py` | Last resort; no message |
| Release wake lock | `termux-wake-unlock` | Lets Android sleep the phone again |
| Close Termux | Swipe it away from recents | Process dies; state is safe |

**Closing Termux is safe.** The state file is written after every attempt.
At most one attempt in flight is lost, and it is retried on the next run.
To resume, run `~/Pin-Checker-/run.sh --resume`.

**Why the wake lock matters.** If Termux closes while the wake lock is held,
Android may keep the phone awake. Run `termux-wake-unlock` to release it.

**Exit codes.** `0` means the PIN was found. `1` means the search ended with
no match. `130` means you interrupted the run (Ctrl+C, Ctrl+D or `q`).

## Auto-detect

Plug the cable in and the tool takes it from there. Nothing is typed until you
answer the length question.

```text
  plug the OTG cable in
          │
          ▼
  watcher polls every 1.0 s
  (probes: termux-usb -l → adb devices → /sys/bus/usb)
          │
          ▼  the same device seen twice in a row = one event (debounce)
  capability probe: ADB authorised? Pico serial? Bluetooth?
          │
          ▼
  decision panel: mode chosen, with the reason
          │
          ▼
  "PIN length: 4 / 6 / 8 (default 4):"  ← the only question
          │
          ▼
  search runs ── cable removed ──▶ state saved, PAUSED
                                          │
                       re-plug ──▶ auto-resume
```

A single plug-in produces one event, not a restart storm. Pull the cable and
the run pauses with its state saved. Plug it back in and the run resumes on
its own. Use `--no-watch` to turn this off.

## Works WITHOUT USB Debugging

The target phone is assumed to be locked with USB debugging OFF. The tool
works in that state.

```bash
./run.sh --mode usb-hid
```

- **Mode C (`usb-hid`)** — a Raspberry Pi Pico running `firmware/pico_hid.py`
  appears to the target as a normal USB keyboard. Nothing is set on the target.
  This is the path that does not depend on any setting. See the
  [Mode C build guide](#mode-c-build-guide).
- **Mode D (`manual`)** — no hardware at all. The tool shows each PIN; you
  type it on the target and answer `y` or `n`.

```bash
./run.sh --mode manual
```

## Mode decision tree

Debugging state and extra hardware decide the mode. The order is fixed:
ADB, then usb-hid, then ble-hid, then manual.

| USB debugging on target | Pico HID plugged in | Bluetooth HID ready | Mode chosen |
|---|---|---|---|
| ON and authorised | any | any | A `adb` |
| OFF | yes | any | C `usb-hid` |
| OFF | no | yes | B `ble-hid` |
| OFF | no | no | D `manual` |

Force any mode with `--mode`. Check the choice with `./run.sh --diagnose`.

## Mode C build guide

```bash
./run.sh --mode usb-hid --serial-port /dev/ttyUSB0
```

### Hardware and prices

Prices are approximate. BDT uses **1 USD ≈ 125.25 BDT** (mid-market, 31 Dec 2026,
valuta.exchange). Shop prices in Bangladesh vary.

| Part | USD | BDT (approx.) | Notes |
|---|---|---|---|
| Raspberry Pi Pico (RP2040) | $4 | ≈ 500 | Needs CircuitPython |
| Raspberry Pi Pico 2 | $5 | ≈ 625 | Works with the same firmware |
| Raspberry Pi Pico W | $6 | ≈ 750 | Works; wireless chip unused |
| USB-TTL adapter (CP2102 or CH340) | ~$2–3 | ~250–375 | Check local market |
| Micro-USB data cable, 3–4 jumpers | ~$2 | ~250 | Must carry data, not charge-only |

Pico prices: raspberrypi.com product page (Pico $4, Pico 2 $5, Pico W $6) and
the raspberry.tips price table (2026-12-08). Adapter and cable prices are
estimates, not checked.

### Step 1 — Install CircuitPython

Download the CircuitPython `.uf2` for your board from circuitpython.org. Hold
BOOTSEL, plug the Pico into a computer, release BOOTSEL, then copy the `.uf2`
onto the `RPI-RP2` drive. The board reboots as `CIRCUITPY`.

### Step 2 — Add the HID library

Copy the `adafruit_hid` folder from the CircuitPython library bundle into
`CIRCUITPY/lib/`.

### Step 3 — Flash the firmware

Copy `firmware/pico_hid.py` to the `CIRCUITPY` drive and rename it `code.py`.
The board restarts and runs it.

### Step 4 — Wire it to the Termux phone

```text
 Termux phone (OTG)          Pico (CircuitPython)
 ┌──────────────┐            ┌───────────────┐
 │ USB-TTL      │  TX  ────▶ │ GP1  (UART RX)│
 │ adapter      │  RX  ◀──── │ GP0  (UART TX)│
 │              │  GND ────▶ │ GND           │
 └──────────────┘            │               │
   (VCC not connected)       │ micro-USB ────┼──▶ TARGET phone
                             └───────────────┘
```

Power the Pico from the **target** phone through its micro-USB port. Do not
connect the adapter's 5 V pin.

### Step 5 — Connect and run

Plug the Termux phone into the adapter over OTG, then run the tool. The probe
finds the bridge and selects Mode C.

```bash
./run.sh
```

## Worked example

A simulated run from `--dry-run`: no hardware, PIN `0007` (outside the short
list, so the run continues into the full search phase). Your live session looks the same
but with your device's details.

```bash
./run.sh --dry-run --dry-run-pin 0007 --delay 0 --strategy full
```

```text
+------------------------------------------+
|        PinCracker-Termux  v3.2.0         |
+------------------------------------------+
· Dry run: simulated target, no hardware is touched.
Starting: 0/10045 candidates (Phase A · dictionary)
Phase A 20/10045 (0.2%) PIN 1112 ETA 1m 53s
```

When the PIN is found, the success screen appears (rich version; plain uses
ASCII borders):

```text
╔════════════════════════ SUCCESS ═════════════════════════╗
║                   ✓ P I N   F O U N D                    ║
║                                                          ║
║                     ┌─┐ ┌─┐ ┌─┐ ┌─┐                      ║
║                     │ │ │ │ │ │   │                      ║
║                     └─┘ └─┘ └─┘   ╵                      ║
║                                                          ║
║ Winning PIN           0007                               ║
║ Total attempts        52                                 ║
║ Elapsed (this run)    1s                                 ║
║ Avg per attempt       0.01 s                             ║
║ Found in              Phase B - exhaustive               ║
║ Delivery success rate 100.0%                             ║
╚══════════════════════════════════════════════════════════╝
```

Then the session summary is printed and saved:

```text
╭─ SESSION SUMMARY ────────────────────────────────────────╮
│ Timestamp: 2027-01-01T08:36:59+0000                      │
│ Mode: dry-run                                            │
│ Digit length: 4                                          │
│ Attempts: 52                                             │
│ Duration: 1s                                             │
╰──────────────────────────────────────────────────────────╯
```

Each attempt is also one line in the log:

```json
{
  "timestamp": "2027-01-01T08:36:59+0000",
  "mode": "dry-run",
  "phase": "exhaustive",
  "index": 6,
  "pin": "0007",
  "result": "SUCCESS",
  "detail": "simulated unlock",
  "latency_ms": 10.1
}
```

The log file holds one such object per line, with no pretty-printing.

## Troubleshooting

Start with the command in the second column; the fix is in the third.

| Symptom | Command to run | Fix |
|---|---|---|
| Watcher never fires | `termux-usb -l` | Use a data cable; install Termux:API |
| `unauthorized` device | `adb devices` | Accept "Allow USB debugging?" on the target, then re-run |
| `adb: command not found` | `command -v adb` | Run `pkg install -y android-tools` |
| `pip install` fails | `pkg upgrade -y` | Then retry `pip install -r requirements.txt` |
| Process killed mid-run | `./run.sh --resume` | Nothing is lost; the run resumes at the next untried PIN |
| Resume file corrupted | `ls state` | Bad file is renamed `session.corrupt...`; fresh start |
| Screen stays off | `termux-wake-lock` | Keep the Termux phone awake; the wake lock holds the CPU |
| Attempts too fast | `./run.sh --delay 2` | Slow down if the target locks out |
| Attempts too slow | `./run.sh --delay 1.0` | Lower only if the target keeps accepting attempts |
| Re-plug does not resume | `./run.sh --diagnose` | Wait for the attach line; check probes |

Details for the two most common cases:

```bash
./run.sh --diagnose
```

The probe table shows each channel as READY, UNAVAILABLE or OFFLINE, with a
note. Follow the note.

```bash
ls state
```

A corrupt session is never guessed at. It is renamed to
`state/session.corrupt` followed by a timestamp, a warning is printed, and a fresh
session starts. Your log in `logs/` is append-only and is not rewritten.

## Runtime estimates

At the default delay of **1.2 s** per attempt:

| PIN length | Short list only (Phase A) | Full search (A + B) |
|---|---|---|
| 4 digits (10 000 PINs) | about 54 s (45 PINs) | about 3 h 20 min |
| 6 digits (1 000 000 PINs) | about 37 s (31 PINs) | about 13.9 days |
| 8 digits (100 000 000 PINs) | about 28 s (23 PINs) | about 3.8 years |

The full search makes one attempt per PIN, so its total equals the PIN space.
The short list is a bet: it often finds common PINs within seconds.

## Limitations

- **Lockout and wipe risk.** Android may lock for longer after each wrong try,
  and some devices wipe data after a set number. Check your phone's settings
  for a wipe threshold first. The tool cannot see that limit.
- **Not tested on every device.** Behaviour depends on the phone, the lock
  screen keyboard, and the Termux version.
- **Dry run checks logic, not hardware.** `--dry-run` never touches a device.
- **Bluetooth (Mode B) depends on the phone.** Many phones ignore an unpaired
  keyboard on the lock screen.
- **Manual mode is slow.** Every attempt needs a person at the target.
- **Only 4, 6 and 8 digits.** Other lengths and alphanumeric passwords are not
  supported.
- **Cables matter.** A charge-only cable does not work for Mode C.
- **Secrets on disk.** `state/` and `logs/` contain the PINs you tried. Delete
  them when you finish (`rm -rf state logs`). `.gitignore` keeps them out of Git.
- **Single file by design.** `pincracker.py` holds all sections (CONFIG,
  TRANSPORTS, ENGINE, UI, CLI). There are no package folders or relative
  imports, so it runs from any directory in Termux.

## Guided wizard

Running `./run.sh` with no mode or length flag opens a seven-screen wizard. Each screen
is shown once, in this order:

```
Welcome -> Mode -> Connection Wait -> Digit Select -> Confirm -> Live Run -> Result
```

| Key | Action |
|---|---|
| ENTER | Accept the default and continue |
| `0` | Go back one screen; choices you already made are kept |
| Ctrl+C | Save wizard progress to `state/wizard.json` and exit (code 130) |

Every menu uses numbers only: type the number shown and press ENTER. Any other
key gets a friendly re-prompt. Run `./run.sh --resume` after a Ctrl+C to continue
at the same screen. A plain `./run.sh` starts fresh and archives the old session.
Using `--mode` or `--length` skips the wizard, so the run starts at once.
### Connection Wait (no time limit)

The Connection Wait screen has **no timeout**. It polls every second (termux-usb,
adb and /sys) until a device is ready, and it never gives up or switches to manual
mode by itself. The panel shows a spinner, the elapsed time (`⏱ Waiting: 02:47`),
the active probes and the OTG hints. Keys that work during the wait:

| Key | Action |
|---|---|
| `1` or Ctrl+C | Cancel the wait and return to mode select (progress saved) |
| `c` | Return to mode select to pick a different mode |
| `s` | Show a status snapshot (attempts, last result, probe results) for 8 seconds; the wait keeps running |
| any other key | Ignored |

When a device connects, the screen clears and shows the device, the chosen mode,
the reason and `Connected after MM:SS`. Press `1` to continue to digit select.
The stdlib fallback shows the same lines with a plain ASCII spinner.

## Command Reference

Every script and flag the tool exposes. Examples show the flag only; put
`./run.sh` in front of them, for example `./run.sh --mode adb --no-swipe`.
Any flag that sets a wizard value (`--mode`, `--length`) skips the guided wizard and runs
the same search non-interactively. The only row marked *planned* is `--stop`; it does not
exist yet and is not used in any command above.

| Command / Flag | Default | Purpose | Example |
|---|---|---|---|
| `./install.sh` | — | Install packages, then self-test | `bash install.sh` |
| `./run.sh` | — | Launch the tool | `./run.sh` |
| `--length {4,6,8}` | ask | Skip the length question; giving it skips the wizard | `--length 6` |
| `--mode {auto,adb,ble-hid,usb-hid,manual}` | auto | Force a mode; giving it skips the wizard | `--mode manual` |
| `--delay SECONDS` | 1.2 | Pause between attempts | `--delay 1.5` |
| `--strategy {full,dictionary}` | full | Short list or full search | `--strategy dictionary` |
| `--max-attempts N` | none | Stop after N attempts | `--max-attempts 500` |
| `--fresh` | off | Archive the saved session and start over (default) | `--fresh` |
| `--wizard` | off | Ask length again | `--wizard` |
| `--dry-run` | off | Simulate, no hardware | `--dry-run` |
| `--dry-run-pin PIN` | built-in | PIN the simulation accepts | `--dry-run-pin 0007` |
| `--diagnose` | off | Probe table, then exit | `--diagnose` |
| `--self-test` | off | 8 install checks, then exit | `--self-test` |
| `--no-watch` | off | Disable auto-pause/resume | `--no-watch` |
| `--watch-interval SECONDS` | 1.0 | Cable poll interval | `--watch-interval 2` |
| `--no-color` | off | Disable colours | `--no-color` |
| `--plain` | off | Plain UI, no rich | `--plain` |
| `--adb-path PATH` | adb | Path to adb (Mode A) | `--adb-path $PREFIX/bin/adb` |
| `--adb-serial SERIAL` | auto | Pick an ADB device (A) | `--adb-serial emulator-5554` |
| `--no-swipe` | off | Skip swipe-up (Mode A) | `--no-swipe` |
| `--submit-key {enter,dpad_center}` | enter | Submit key (Mode A) | `--submit-key dpad_center` |
| `--serial-port PATH` | auto | Serial device (Mode C) | `--serial-port /dev/ttyUSB0` |
| `--ble-address ADDR` | none | Bluetooth address (Mode B) | `--ble-address 00:11:22:33:44:55` |
| `--bt-classic` | off | Classic Bluetooth HID (B) | `--bt-classic` |
| `--version` | — | Print version, then exit | `--version` |
| `--help` | — | Print all flags, then exit | `--help` |
| `--resume` | off | Keep the saved session; continue the wizard at its saved screen | `--resume` |
| `--no-resume` | off | Ignore saved wizard progress and saved search | `--no-resume` |
| `--stop` | planned | Stop a background session | not implemented |
| `--log-path PATH` | logs/attempts.jsonl | Choose the attempt log file | `--log-path ./my.jsonl` |
| `--state-path PATH` | state/session.json | Choose the session file (wizard progress is saved beside it) | `--state-path ./s.json` |

## Publishing to GitHub

This repository is already published at
`https://github.com/sujonahmeddev/Pin-Checker-.git`. To publish a fresh copy of
your own work, run these steps inside the project folder:

```bash
git init
git add README.md install.sh run.sh pincracker.py requirements.txt firmware/pico_hid.py .gitignore
git commit -m "PinCracker-Termux v3.2"
git branch -M main
git remote add origin https://github.com/sujonahmeddev/Pin-Checker-.git
git push -u origin main
```

Never commit `state/` or `logs/`. `.gitignore` already excludes them.

## Command Cheat Sheet

```bash
# Install
bash install.sh                 # one-time setup, ends with self-test
./run.sh --self-test            # verify install (8 checks)

# Run
./run.sh                        # start a fresh search (auto-detect)
./run.sh --resume               # continue the saved session
./run.sh --dry-run              # practice with no hardware
./run.sh --diagnose             # show probes and chosen mode

# Control
Ctrl+C                          # pause and save (exit 130)
termux-wake-unlock              # release wake lock

# Check
adb devices                     # device = ready, unauthorized = accept prompt
cat state/session.json          # saved progress
tail -n 5 logs/attempts.jsonl   # last attempts
```
