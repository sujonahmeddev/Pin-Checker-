# PinCracker-Termux

```
  ____  _       ____                _
 |  _ \(_)_ __ / ___|_ __ __ _  ___| | _____ _ __
 | |_) | | '_ \| |   | '__/ _` |/ __| |/ / _ \ '__|
 |  __/| | | | | |___| | | (_| | (__|   <  __/ |
 |_|   |_|_| |_|\____|_|  \__,_|\___|_|\_\___|_|
        PinCracker-Termux  v3.2.0 · single file
```

Recover the PIN of **your own** locked Android phone from a second phone
running Termux. Offline, resumable, no root, no cloud, no telemetry.

> **Personal use on devices you own only.** Guessing PINs on someone else's
> device is illegal in most places. Read the [limitations](#11-limitations)
> before you start.

---

## 1. What it does

- Connects the **locked** target phone to your Termux phone over USB.
- Picks the best delivery channel automatically (ADB, USB keyboard, Bluetooth
  keyboard, or manual entry). You never have to choose one.
- Asks a single question: the PIN length (4, 6 or 8 digits).
- Tries a **curated dictionary** first (Phase A), then an **exhaustive**
  search (Phase B) with no duplicates and no gaps.
- Saves state after every attempt, writes a JSONL log, and resumes
  automatically after a crash, a Ctrl+C, or a cable re-plug.
- Shows a success screen with the PIN and a session summary when it finds the
  PIN, then releases the wake lock and exits cleanly.

## 2. Quick Start

```sh
pkg install -y git && git clone https://github.com/sujonahmeddev/Pin-Checker-.git
cd Pin-Checker- && chmod +x install.sh run.sh && ./install.sh
./run.sh
```

`install.sh` ends by running the self-test. You will see
`✓ Installation verified — run ./run.sh` when everything is ready.

## 3. Auto-detect explained

The watcher polls every **1.0 s** (`--watch-interval`). Each poll runs the
probes in this order, stopping at the first one that sees a cable:

```
            every 1.0 s
                 │
   ┌─────────────▼─────────────┐
   │ 1. termux-usb -l          │  USB devices the Termux:API app can see
   │ 2. adb devices            │  authorised or waiting ADB targets
   │ 3. /sys/bus/usb scan      │  raw USB IDs (works when 1 and 2 are blind)
   └─────────────┬─────────────┘
                 │ new device seen?
        ┌────────┴────────┐
        no                yes
        │                 │
  keep watching    debounce: the device must stay
                   present for 2 consecutive polls
                   (one plug-in = one cycle)
                          │
                 capability probe:
                 ADB authorised? serial HID bridge?
                 Bluetooth adapter?
                          │
                 decision panel (colored, with reason)
                          │
                 search runs ── cable removed ──▶ state saved, PAUSED
                                                         │
                                       re-plug ──▶ auto-resume
```

Debounce means a cable that flickers during plug-in produces one cycle, not a
storm of restarts. A plug followed by an unplug prints `attach` then `detach`
and nothing else. Use `--no-watch` to turn the watcher off; the run then
keeps its state and you resume manually.

## 4. Works WITHOUT USB debugging

The target phone is assumed to be locked with **USB debugging OFF**. The tool
is built to work in that state:

| Mode | Needs on target | Guaranteed? |
|---|---|---|
| **C** `usb-hid` | Nothing. The Pico appears as a normal USB keyboard. | **Yes** (with the Pico build) |
| **B** `ble-hid` | Nothing, but Bluetooth pairing may be needed | Depends on the phone |
| **A** `adb` | USB debugging ON and authorised | Only if debugging was already on |
| **D** `manual` | A person types the PIN | Always works, no hardware |

Mode C is the path that does not depend on any setting on the target. Build
it in [section 6](#6-mode-c-build-guide).

### Mode C — `usb-hid`: a keyboard the phone already trusts

A Raspberry Pi Pico running `firmware/pico_hid.py` is a USB keyboard. The
Termux phone sends it digits over a USB-TTL serial link, and the Pico types
them into the locked screen. Android accepts keyboard input on the lock
screen, so no debugging is needed.

### Mode D — `manual`: no hardware at all

The tool shows the PIN and waits for you to type it on the target, then you
answer `y` or `n`. Slow, but it works on any phone.

## 5. Mode decision tree

```
 cable seen? ──no──▶ (wait; watcher re-polls every 1.0 s)
     │yes
 ADB device authorised? ──yes──▶ Mode A  adb
     │no
 serial HID bridge (Pico) answers PING? ──yes──▶ Mode C  usb-hid
     │no
 Bluetooth adapter + HID target? ──yes──▶ Mode B  ble-hid
     │no
 ─────────────────────────────────────────▶ Mode D  manual
```

The order is ADB, then usb-hid, then ble-hid, then manual. The reason for the
chosen mode is always printed in the decision panel. `--mode` overrides the
choice; `--diagnose` prints the probe table and exits.

## 6. Mode C build guide

### Parts and prices

Prices are approximate. The BDT figures use **1 USD ≈ 125.25 BDT** (mid-market,
31 Dec 2026, valuta.exchange). Shop prices in Bangladesh vary.

| Part | USD | BDT (approx.) | Notes |
|---|---|---|---|
| Raspberry Pi Pico (RP2040) | $4 | ≈ 500 | Needs CircuitPython; from raspberrypi.com |
| Raspberry Pi Pico 2 | $5 | ≈ 625 | Works with the same firmware |
| Raspberry Pi Pico W | $6 | ≈ 750 | Works; its wireless chip is unused |
| USB-TTL serial adapter (CP2102 or CH340) | ~$2–3 | ~250–375 | Check the local market |
| Micro-USB cable (data) and 3–4 jumper wires | ~$2 | ~250 | Must carry data, not charge-only |

Sources for Pico prices: raspberrypi.com product page (Pico $4, Pico 2 $5,
Pico W $6) and raspberry.tips price table (2026-12-08). Adapter and cable
prices were not checked; they are estimates.

### Step 1 — Install CircuitPython on the Pico

1. Download the CircuitPython `.uf2` for your board from circuitpython.org.
2. Hold **BOOTSEL**, plug the Pico into your PC or Termux host, release.
3. Copy the `.uf2` onto the `RPI-RP2` drive. The board reboots as `CIRCUITPY`.

### Step 2 — Install the HID library

Copy the `adafruit_hid` folder from the CircuitPython library bundle into
`CIRCUITPY/lib/`.

### Step 3 — Flash the firmware

Copy `firmware/pico_hid.py` to the `CIRCUITPY` drive and rename it
`code.py`. The board restarts and runs it.

### Step 4 — Wire it up

```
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

### Step 5 — Connect

Plug the Termux phone into the adapter over OTG and run `./run.sh`. The
watcher detects the serial bridge, the probe answers `PONG`, and Mode C is
selected automatically.

## 7. Every CLI flag

| Flag | Default | What it does |
|---|---|---|
| `--mode {auto,adb,ble-hid,usb-hid,manual}` | `auto` | Override the automatic mode choice |
| `--diagnose` | off | Print the watcher and mode probe tables, then exit |
| `--length {4,6,8}` | ask | PIN length; skips the length question |
| `--delay SECONDS` | `1.2` | Pause between attempts |
| `--strategy {full,dictionary}` | `full` | Dictionary only, or dictionary then exhaustive |
| `--max-attempts N` | none | Stop after N attempts in this run |
| `--fresh` | off | Ignore the saved session and start over |
| `--wizard` | off | Ask the PIN length again even if a session exists |
| `--dry-run` | off | Simulate a full run; no hardware touched |
| `--dry-run-pin PIN` | dictionary[5] | PIN that the simulation accepts |
| `--plain` | off | Force the stdlib-only plain UI (no rich) |
| `--adb-path PATH` | `adb` | Path to adb |
| `--adb-serial SERIAL` | auto | ADB device serial |
| `--no-swipe` | off | Skip the swipe-up after waking (Mode A) |
| `--submit-key {enter,dpad_center}` | `enter` | Key that submits the PIN (Mode A) |
| `--serial-port PATH` | auto | Serial device for Mode C |
| `--ble-address ADDR` | none | Bluetooth address for Mode B |
| `--bt-classic` | off | Use Classic L2CAP HID instead of BLE GATT |
| `--watch-interval SECONDS` | `1.0` | Cable poll interval (debounced) |
| `--no-watch` | off | Disable auto-pause and auto-resume |
| `--no-color` | off | Disable colors (the `NO_COLOR` variable does the same) |
| `--self-test` | off | Run the 8 installation checks and exit |
| `--version` | — | Print the version |

## 8. A worked session

This is real output from `--dry-run` (a simulated target, no hardware). The
PIN `0007` is outside the dictionary, so the run reaches Phase B. Your live
session will show the same layout with your device's details.

```
+------------------------------------------+
|        PinCracker-Termux  v3.2.0         |
+------------------------------------------+
· Dry run: simulated target, no hardware is touched.
Starting: 0/10045 candidates (Phase A · dictionary)
Phase A · dictionary | 20/10045 (0.2%) | PIN 1112 | ETA 1m 53s
```

When the PIN is found:

```
+==========================================================+
|                   ✓ P I N   F O U N D                    |
|                                                          |
|                     ┌─┐ ┌─┐ ┌─┐ ┌─┐                      |
|                     │ │ │ │ │ │   │                      |
|                     └─┘ └─┘ └─┘   ╵                      |
|                                                          |
| Winning PIN           0007                               |
| Total attempts        52                                 |
| Elapsed (this run)    1s                                 |
| Avg per attempt       0.01 s                             |
| Found in              Phase B - exhaustive               |
| Delivery success rate 100.0%                             |
+==========================================================+
+----------------------------------------------------------+
|                     SESSION SUMMARY                      |
+----------------------------------------------------------+
| Timestamp: 2027-01-01T08:36:59+0000                      |
| Mode: dry-run                                            |
| Digit length: 4                                          |
| Attempts: 52                                             |
| Duration: 1s                                             |
+----------------------------------------------------------+
```

Every attempt is also written as one JSON line in `logs/`, for example:

```json
{"timestamp": "2027-01-01T08:36:59+0000", "mode": "dry-run", "phase": "exhaustive", "index": 6, "pin": "0007", "result": "SUCCESS", "detail": "simulated unlock", "latency_ms": 10.1}
```

## 9. Troubleshooting

**The watcher never fires.** Check the cable carries data, not charge-only.
Run `./run.sh --diagnose` and read the probe table. Install `termux-api` and
the Termux:API app if `termux-usb` shows as UNAVAILABLE.

**"unauthorized" in the adb probe.** Accept the RSA prompt on the target. This
only matters for Mode A, which needs USB debugging already on.

**"adb not found".** Run `pkg install -y android-tools`, or re-run
`./install.sh`.

**`pip install` fails.** Run `pkg upgrade -y` first, then
`pip install -r requirements.txt`. The tool still runs without `rich`: it
falls back to the plain UI. `pyserial` is needed only for Mode C.

**The run was killed mid-search.** Nothing is lost. Re-run `./run.sh`: the
state in `state/session.json` is loaded and the search resumes at the next
untried PIN.

**The state file is corrupt.** The tool does not guess. It moves the damaged
file aside as `state/session.corrupt.<timestamp>`, prints a warning, and
starts a fresh session. The log in `logs/` is append-only and is never
rewritten, so your attempt history is kept.

**The Termux phone sleeps during a run.** `run.sh` and `install.sh` take a
Termux wake lock, which keeps the CPU and Termux running while the screen is
off. The target phone's screen state does not stop the run, because the
keyboard input reaches the lock screen either way.

**It is too slow.** The default delay is 1.2 s. Lower `--delay` only if the
target keeps accepting attempts without a lockout. The tool prints a warning
every 25 misses in a row, which is the first sign of a cooldown.

**Re-plug does not resume.** Wait for the `attach` line in the watcher
output. If it never appears, run `--diagnose` to check the probes.

## 10. Runtime estimates

At the default delay of **1.2 s** per attempt (`--delay 1.2`):

| PIN length | Dictionary only (Phase A) | Full search (A + B) |
|---|---|---|
| 4 digits (10 000 PINs) | ≈ 54 s (45 PINs) | ≈ 3 h 20 min |
| 6 digits (1 000 000 PINs) | ≈ 37 s (31 PINs) | ≈ 13.9 days |
| 8 digits (100 000 000 PINs) | ≈ 28 s (23 PINs) | ≈ 3.8 years |

The full search makes exactly one attempt per PIN, so the totals equal the
PIN space. Phase A is a bet: it often finds common PINs within seconds.

## 11. Limitations

- **Lockout and wipe risk.** Android may lock the screen for increasing
  periods after wrong tries, and some devices wipe data after a set number.
  Check your phone's settings for a wipe threshold before you begin. This tool
  cannot see or predict that limit. Stop if you are unsure.
- **Not tested on every device.** Behaviour depends on the phone's firmware,
  the keyboard layout on the lock screen, and the Termux version.
- **No hardware is emulated.** `--dry-run` checks the logic, not the device.
- **Bluetooth (Mode B) depends on the phone.** Many phones will not accept
  input from an unpaired keyboard on the lock screen.
- **Manual mode is slow.** Every attempt needs a person at the target.
- **PIN length is a guess you must make.** Only 4, 6 and 8 digits are
  supported. Other lengths, or alphanumeric passwords, are not covered.
- **The Pico needs a data cable and a USB-TTL adapter.** Charge-only cables
  do not work.
- **Secrets on disk.** `state/` and `logs/` contain the PINs you tried. Delete
  them when you finish. `.gitignore` keeps them out of Git.
- **Single file by design.** `pincracker.py` has all sections in one file
  (`CONFIG`, `TRANSPORTS`, `ENGINE`, `UI`, `CLI`). There are no package
  folders, relative imports, or `sys.path` changes, so it runs from any
  directory in Termux without import-path breakage.

## 12. Publishing to GitHub

Replace every placeholder in angle brackets with your own value.

```sh
cd ~/Pin-Checker-
git status                       # check what will be committed
git add README.md install.sh run.sh pincracker.py requirements.txt firmware/pico_hid.py .gitignore
git commit -m "PinCracker-Termux v3.2"
git branch -M main
git remote add origin https://github.com/<your-user>/<your-repo>.git
git push -u origin main
```

Create `<your-repo>` on GitHub first, or with the GitHub CLI:
`gh repo create <your-repo> --public --source . --remote origin --push`.
Never commit `state/` or `logs/`.
