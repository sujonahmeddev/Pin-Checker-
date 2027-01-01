# PinCracker-Termux v2

A **four-mode, fully offline, resumable** numeric PIN recovery tool built for
**Termux on Android**. It recovers the lock-screen PIN of your **own secondary
phone**, whether or not USB Debugging is enabled on that phone.

> **Authorization & safety:** Use only on devices you own or have explicit
> written permission to test. Android enforces progressive rate limiting and
> may wipe data after repeated failures. Back up everything important first.

---

## Contents

1. [Overview and mode decision tree](#overview-and-mode-decision-tree)
2. [Architecture rationale](#architecture-rationale)
3. [Hardware shopping list](#hardware-shopping-list)
4. [Installation](#installation)
5. [Per-mode setup walkthroughs](#per-mode-setup-walkthroughs)
6. [Flashing the Pico (Mode C)](#flashing-the-pico-mode-c)
7. [Usage examples](#usage-examples)
8. [Persistence, logging, and rate limiting](#persistence-logging-and-rate-limiting)
9. [Troubleshooting](#troubleshooting)
10. [Runtime estimates](#runtime-estimates)
11. [Limitations and honest caveats](#limitations-and-honest-caveats)
12. [Verification checklist](#verification-checklist)
13. [Getting started on GitHub](#getting-started-on-github)

---

## Overview and mode decision tree

`cli.py --mode auto` probes three hardware channels on startup, prints a
color-coded **Mode Detection Report**, and picks the best available one:

```
                         python cli.py --mode auto
                                    |
                        [ runtime mode detection ]
                                    |
        +---------------------------+---------------------------+
        |                           |                           |
   adb devices +             serial PING/PONG             BLE HID scan
   get-state == device       on USB-TTL bridge         (HID service 0x1812)
        |                           |                           |
     [YES]                       [YES]                       [YES]
        |                           |                           |
  Mode A: ADB               Mode C: USB HID            Mode B: BT HID
  Full automation           Keyboard bridge            Keyboard reports
  auto unlock detect        zero target config         pair from lock screen
  (priority 100)            operator confirms          operator confirms
        |                           |                           |
     [NO]                       [NO]                        [NO]
        |                           |                           |
        +------------+--------------+---------------------------+
                     |
                     v
        Mode D: Manual-Assisted (priority 10, ALWAYS available)
        Prioritized candidate list + hit/miss tracking, no hardware
```

Why this order? ADB is preferred because it is the only mode that can *read*
the lock-screen state directly. If USB Debugging is OFF — the hard case, since
turning it on normally requires unlocking the phone — Mode C is preferred
because it is debugging-independent and reliable. Bluetooth is convenient but
fragile (pairing and HID host support vary by OEM). Mode D never fails.

## Architecture rationale

The engine is deliberately independent of every hardware protocol:

```
cli.py  ──►  engine/detector.py ──►  transports/  (ADB | BT HID | Serial HID | Manual | DryRun)
   │                                      ▲
   ├──►  engine/candidates.py             │ send_pin(pin) only
   ├──►  engine/state.py                  │
   └──►  engine/search.py ────────────────┘
                │
                └──►  ui/  (rich portrait-safe rendering)
```

`transports/base.py` defines `Transport`, an ABC with three methods:
`probe() -> ProbeResult`, `prepare()`, and `send_pin(pin) -> AttemptResult`,
plus a `can_detect_success` flag. `SearchEngine` never imports `adb`,
`serial`, or `bleak`; it only calls `send_pin`. **Adding a fifth mode (for
example NFC or IR) means adding one file in `transports/` and registering it
in `engine/detector.py` — the search loop, checkpoint format, log schema, and
UI remain untouched.** Unit tests inject a `FakeTransport` to verify the whole
engine without hardware.

### Mode trade-off table

| Mode | USB Debugging on target? | Target-side setup | Success detection | Speed | Reliability |
| --- | --- | --- | --- | --- | --- |
| **A · ADB** | Required (ON) | Authorize RSA prompt once | Automatic (`dumpsys window`) | ~1.5–2 s/try | High |
| **B · Bluetooth HID** | Not needed | Pair BLE/Classic HID bridge from lock screen | Operator confirms (or ADB if available) | ~1–3 s/try + confirm | Medium-low |
| **C · USB HID Bridge** | **Not needed** | **Zero** — target sees a USB keyboard | Operator confirms | ~0.4–1 s/try + confirm | High |
| **D · Manual-Assisted** | Not needed | None | Operator marks hit/miss | Human-paced | Always works |

## Hardware shopping list

Approximate prices (USD / BDT, using ≈ 120 BDT per USD; street prices vary):

| Item | Purpose | Approx. USD | Approx. BDT |
| --- | --- | --- | --- |
| Raspberry Pi Pico (or Pico H) | Mode C HID MCU | $4–5 | 480–600 |
| Pico W (alternative for Mode B BLE HID) | Mode B/C MCU with WiFi/BLE | $6–8 | 720–960 |
| Arduino Pro Micro (ATmega32U4, alternative) | Mode C HID MCU | $4–6 | 480–720 |
| USB-TTL serial adapter (CH340 / CP2102 / PL2303, 3.3 V) | Termux ↔ Pico UART link | $2–4 | 240–480 |
| USB OTG adapter (USB-C or micro-USB → USB-A) | Termux acts as USB host | $1–2 | 120–240 |
| Short USB data cable (target phone ↔ Pico) | HID keyboard connection | $2–3 | 240–360 |
| 3 female-to-female jumper wires | UART TX/RX/GND | $1 | 120 |
| Optional: HC-05 / HM-10 module | Wireless UART variant | $3–5 | 360–600 |

**Minimum Mode C kit:** Pico + USB-TTL adapter + OTG adapter + cable +
jumpers ≈ **$10–14 / 1,200–1,700 BDT**.

## Installation

On the **primary phone in Termux** (install Termux from F-Droid or GitHub
releases, not the outdated Play Store build):

```bash
pkg update && pkg upgrade
pkg install python android-tools git
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`requirements.txt` pins pure-Python packages that install on Android/aarch64:

- `rich==13.9.4` — portrait-safe terminal UI
- `pyserial==3.5` — Mode C serial bridge
- `pytest==8.3.5` — unit tests

Mode B is opt-in (`bleak` needs a BlueZ D-Bus stack that may not build on
Termux aarch64):

```bash
pip install -r requirements-bluetooth.txt
```

Verify the installation offline:

```bash
python -m pytest -q
python cli.py --detect-only
python cli.py --dry-run --dry-run-pin 2580 --delay 0
```

## Per-mode setup walkthroughs

### Mode A — ADB (USB Debugging ON)

1. Target phone: **Settings → About phone → tap Build number 7 times**.
2. **Developer options → USB debugging → ON**.
3. Connect target → OTG adapter → primary phone; accept **"Allow USB
   debugging?"** on the target.
4. Check `adb devices` — state must be `device` (not `unauthorized`/`offline`).
5. Run:

```bash
python cli.py --mode adb --length 4 --delay 1.2
```

An *authorized but locked* device is expected and handled explicitly: `probe()`
runs `adb devices` + `adb shell get-state` and reports
`"authorized, lock screen active"`. Each attempt calls `wake()` (only when the
display is asleep), optional `input swipe`, 16× `KEYCODE_DEL`,
`input text <pin>`, `input keyevent 66`, then `dumpsys window` /
`dumpsys activity activities` / `dumpsys keyguard`.

### Mode B — Bluetooth HID (USB Debugging OFF)

The target must pair with a **Bluetooth HID keyboard bridge** from its lock
screen (Quick Settings → Bluetooth often remains reachable before unlock on
many Android builds; some OEMs disable this — see caveats). Either:

- a Pico W / nRF52 flashed with a BLE HID keyboard service that Termux can
  write boot-mode HID reports to, or
- a Classic Bluetooth HID keyboard bridge reachable over L2CAP PSM 18.

```bash
pip install -r requirements-bluetooth.txt
python cli.py --mode bluetooth --ble-address AA:BB:CC:DD:EE:FF --confirm-every 1
python cli.py --mode bluetooth --bt-classic --ble-address AA:BB:CC:DD:EE:FF
```

`transports/bluetooth.py` builds 8-byte USB HID boot keyboard reports
(`HID_KEYCODES` 0x1E–0x27 for digits, 0x28 ENTER, 0x2A BACKSPACE), writes
them to the HID Report characteristic `0x2A4D`, and switches to boot protocol
mode `0x2A4E` when available. If no HID bridge is discovered, `probe()`
returns `OFFLINE` and the detector falls back to Mode C or D.

### Mode C — USB HID Bridge (recommended, USB Debugging OFF)

**Topology:**

```
 Termux phone  --USB OTG-->  USB-TTL adapter  <--UART-->  Pico / Pro Micro  --USB-->  Target phone
   (pyserial)                 TX/RX/GND                    USB HID keyboard    (no settings)
```

Wiring (Pico):

| USB-TTL adapter | Pico |
| --- | --- |
| TX | GP1 (UART0 RX) |
| RX | GP0 (UART0 TX) |
| GND | GND |
| VCC | **leave disconnected** (power the Pico from the target's USB port) |

The target phone sees a standard USB HID keyboard and needs **zero
configuration**: no USB Debugging, no app, no pairing, no RSA dialog. Termux
talks to the microcontroller's UART over `pyserial` at 115200 baud using
`PING`, `CLEAR`, `TYPE:<pin>`, `WAKE`, `VER`.

```bash
# Auto-detect the USB serial bridge
python cli.py --mode hid-serial --length 4

# Explicit port and confirmation cadence
python cli.py --mode hid-serial --serial-port /dev/ttyUSB0 --baud 115200 \
    --length 6 --confirm-every 3
```

Test the bridge manually before a full run:

```bash
python -c "import serial; s=serial.Serial('/dev/ttyUSB0',115200,timeout=2); \
s.write(b'PING\n'); print(s.readline()); s.close()"
# expected: b'PONG\r\n'
```

### Mode D — Manual-Assisted (no hardware at all)

```bash
python cli.py --mode manual --length 6 --hint 1998 --hint 7
```

The tool prints each prioritized candidate; type `y` for hit, Enter/`n` for
miss, `q` to quit (state is saved). It is the only mode that works with zero
hardware and still benefits from Phase C weighting and checkpointing.

## Flashing the Pico (Mode C)

1. Download CircuitPython UF2 for Raspberry Pi Pico from
   `https://circuitpython.org/board/raspberry_pi_pico/`.
2. Hold **BOOTSEL** while plugging the Pico into a computer; it mounts as
   `RPI-RP2`. Copy the `.uf2` file onto it.
3. Download the **Adafruit CircuitPython Bundle** matching your CircuitPython
   major version and copy the `adafruit_hid/` folder into `lib/` on the
   `CIRCUITPY` drive.
4. Copy `firmware/pico_hid.py` to `CIRCUITPY/code.py`. The Pico reboots and
   starts answering `PING` on UART0.
5. For an Arduino Pro Micro instead, open `firmware/promicro_hid.ino` in the
   Arduino IDE, select **SparkFun Pro Micro (5V, 16 MHz)**, and click Upload.

## Usage examples

```bash
# Diagnostics only — no attempts
python cli.py --detect-only

# 4-digit default, automatic mode detection, 1.2 s delay
python cli.py

# 6-digit with personal Phase C hints (highest probability first)
python cli.py --length 6 --hint 1998 --hint 1990-05-19 --hint 7

# Hints from a JSON file: {"hints": ["1998", "2580", "7"]}
python cli.py --length 8 --hints-file hints.json --phase-c-limit 2000

# Custom dictionary and JSONL + CSV logs
python cli.py --dictionary data/common_pins.json --log-path run.jsonl \
    --csv-log run.csv --state-path run.state.json

# Force a specific mode / serial port / ADB submit key
python cli.py --mode hid-serial --serial-port /dev/ttyUSB0 --confirm-every 5
python cli.py --mode adb --adb-serial R58M1234567 --submit-key dpad_center --no-swipe

# Rate limiting & lockout behaviour
python cli.py --delay 2.0 --lockout-model wait
python cli.py --delay 1.0 --lockout-model none

# Resume / fresh start / bounded test run
python cli.py --resume
python cli.py --fresh
python cli.py --max-attempts 25

# Full offline simulation (no hardware required)
python cli.py --dry-run --dry-run-pin 2580 --delay 0
python cli.py --dry-run --length 8 --dry-run-pin 19981998 --max-attempts 500 --delay 0
```

All flags: `--length`, `--delay`, `--dictionary`, `--hint`, `--hints-file`,
`--phase-c-limit`, `--max-attempts`, `--lockout-model`, `--mode`,
`--detect-only`, `--resume`, `--fresh`, `--log-path`, `--csv-log`,
`--state-path`, `--adb-path`, `--adb-serial`, `--submit-key`, `--no-swipe`,
`--ble-address`, `--bt-classic`, `--serial-port`, `--baud`, `--confirm-every`,
`--dry-run`, `--dry-run-pin`, `-y/--yes`, `--version`.

## Persistence, logging, and rate limiting

- **Phases:** Phase C (weighted hints, optional) → Phase A (dictionary) →
  Phase B (exhaustive). Ordering puts the highest-probability candidates first
  while still guaranteeing full exhaustive coverage at the end.
- **Checkpoint (`pincracker.state.json`):** written atomically (`.tmp` +
  `os.replace`) after **every** attempt. Stores `version`, `mode`, `length`,
  `plan_fingerprint`, `phase`, `phase_index`, `total_attempts`,
  `consecutive_failures`, `ema_latency`, `found_pin`, and a bounded 1,000-entry
  history. Resume is automatic when a valid checkpoint matches the mode,
  length, and candidate-plan fingerprint; `--fresh` discards it. A corrupt
  file is quarantined as `*.corrupt.<timestamp>` rather than crashing.
- **Logs:** `pincracker.jsonl` (and optional `--csv-log`) record
  `timestamp, mode, phase, phase_index, candidate, outcome, detail,
  latency_ms` per attempt, flushed immediately. **These files contain the
  PIN — delete them when finished.**
- **Rate limiting:** base `--delay` plus an adaptive backoff of 0.15 s per
  consecutive failure (capped at 5 s). `--lockout-model warn` (default)
  estimates Android's progressive lockout (30 s after 5 failures, 60 s after
  10, 300 s after 15, 900 s after 20, 1800 s after 30) and shows a warning;
  `wait` actually sleeps those cooldowns; `none` disables the model.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `adb executable not found` | `android-tools` missing | `pkg install android-tools` |
| `No authorized ADB device` / `unauthorized` | USB Debugging OFF or RSA not accepted | Accept the prompt on target; if debugging is OFF, use Mode C or D |
| `get-state` says `offline` | Bad OTG cable or stale daemon | Replug cable; `adb kill-server && adb start-server` |
| Serial port not listed | Missing OTG / USB-TTL driver or VCC back-feed | Check `dmesg`, use a 3.3 V CH340/CP2102 adapter, connect TX/RX/GND only |
| `PING` gets no `PONG` | Wrong baud, swapped TX/RX, or firmware not flashed | Swap TX/RX, verify 115200 8N1, reflash `firmware/pico_hid.py` |
| Bluetooth pairing fails | Lock screen blocks Bluetooth on this OEM | Pair before locking if possible; otherwise use Mode C (zero config) |
| `bleak` / `pybluez` will not install | Missing BlueZ/D-Bus build deps on Termux | Skip Mode B; Modes A/C/D need neither package |
| Attempts never register | Screen off, wrong submit key, or swipe needed | Extend screen timeout; try `--submit-key dpad_center` or `--no-swipe`; increase `--delay 2.0` |
| Attempts are slow | Many `adb shell` round-trips over OTG | Lower `--delay` to ~0.8 on fast phones, or use Mode C |
| Lockout / "Try again in 30 s" triggered | Android rate limiting | Stop (`Ctrl+C`), wait 5+ minutes, resume with `--lockout-model wait --delay 3.0`; consider `--fresh` only if you want to reset counters (Android's counter is on-device, not in the tool) |
| Resume state corrupted | Battery death mid-write | Handled automatically: corrupt file is quarantined; run again (or pass `--state-path` to the backup to recover history) |
| Wrong PIN length selected | State from another length | Re-run with correct `--length` (incompatible state is ignored) |

## Runtime estimates

Worst case, exhaustive Phase B only, assuming **1.7 s per attempt**
(`--delay 1.2` + ~0.5 s ADB/dumpsys overhead), running continuously:

| Length | Combinations | Worst-case time |
| --- | --- | --- |
| 4 digits | 10,000 | **~4.7 hours** |
| 6 digits | 1,000,000 | **~19.7 days** |
| 8 digits | 100,000,000 | **~5.4 years** |

Formula: `seconds ≈ (10^length + dictionary + weighted) × (delay + overhead)`.
Phase C + Phase A usually resolve common PINs within minutes. Mode C's HID
delivery is faster per keystroke, but operator hit/miss confirmation dominates.
Android lockouts make real-world 6/8-digit runs slower still — see caveats.

## Limitations and honest caveats

**What CANNOT be automated:**

1. **Turning on USB Debugging while the device is locked.** It is gated behind
   the lock screen; this is precisely why Modes B/C/D exist.
2. **Biometric (fingerprint/face), pattern, or alphabetic passwords.** This
   tool only generates and types numeric PINs.
3. **Detecting success in Modes B and C without help.** A USB/Bluetooth HID
   keyboard is output-only; the microcontroller receives no lock-screen state.
   The operator must confirm hits (or grant temporary ADB access for
   verification). Mode A and Mode D detect success automatically.
4. **Bypassing Android's anti-brute-force countermeasures.** Progressive
   delays, cooldowns, SIM/Google lock, and factory-reset-after-N-failures are
   enforced by the target OS and cannot be disabled from Termux. On many
   modern Android builds, exhaustive 6/8-digit search is simply not feasible;
   highly secured devices (e.g. Titan M / StrongBox rate limiting) may lock
   permanently long before 10^6 attempts.
5. **Termux acting directly as a BLE HID keyboard to stock Android.** Android
   has no documented API for registering a phone as a BLE HID peripheral from
   an unrooted app; Mode B therefore requires an external HID bridge that the
   target pairs with, and pairing from the lock screen depends on the OEM.
6. **Hardware failure or cable unplug mid-run.** The command that was in
   flight is lost; state is saved after each completed attempt, so re-running
   with `--resume` continues from the next candidate.
7. **E2EE data.** Even after unlocking, encrypted data that requires a
   separate password or hardware key is outside this tool's scope.

## Verification checklist

- [x] **Works with USB Debugging OFF?** Yes — Mode C sends HID keystrokes
  through a Pico/Pro Micro that the target sees as a USB keyboard; Mode B uses
  Bluetooth HID reports; Mode D needs no hardware at all.
- [x] **Mode C requires zero target-side configuration?** Yes — Android has
  built-in USB HID host drivers; the target only sees a keyboard, never an ADB
  interface or pairing dialog.
- [x] **Can resume an interrupted 8-digit run?** Yes — `pincracker.state.json`
  stores `phase`, `phase_index` (up to 99,999,999), and a plan fingerprint;
  `candidate_at(i, 8) = f"{i:08d}"` seeks to any index in O(1) with atomic
  writes after every attempt.
- [x] **UI usable on a phone screen?** Yes — 16-color ANSI only, all panels
  capped at 54 columns, two-column stacked key/value cards, no wide tables;
  verified at `COLUMNS=50`.
- [x] **All 10^4 / 10^6 / 10^8 combinations reachable without duplicates or
  gaps?** Yes — see the bijection proof in `engine/candidates.py` and
  `tests/test_candidates.py`.
- [x] **Honestly stated what cannot be automated?** Yes — see the seven items
  above.

## Getting started on GitHub

Publish this folder as a standalone repository:

```bash
cd pincracker-termux

git init
git add .
git commit -m "PinCracker-Termux v2: four-mode resumable PIN recovery"

# Create an empty repo on GitHub first, then:
git remote add origin https://github.com/<YOUR_USERNAME>/<YOUR_REPO>.git
git branch -M main
git push -u origin main
```

Clone onto your primary phone later:

```bash
pkg install git
git clone https://github.com/<YOUR_USERNAME>/<YOUR_REPO>.git
cd <YOUR_REPO>
pip install -r requirements.txt
python -m pytest -q
python cli.py --detect-only
```
