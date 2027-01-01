# PinCracker-Termux

Recover the numeric lock-screen PIN of **your own** Android phone from Termux — plug the cable in and the tool works out the rest.

```
  ____  _       _            _____                      _   _
 |  _ \(_) __ _| |__  _   _ |_   _|__ _ __ _ __ ___  __| | | |_
 | |_) | |/ _` | '_ \| | | |  | |/ _ \ '__| '_ ` _ \/ _` | | __|
 |  __/| | (_| | | | | |_| |  | |  __/ |  | | | | | | (_| | | |_
 |_|   |_|\__,_|_| |_|\__, |  |_|\___|_|  |_| |_| |_|\__,_|  \__|
                      |___/                  for Termux · v3.1
```

> **Use this only on phones you own, or where you have explicit written permission to test.** Android enforces lockouts and may erase a phone after too many wrong guesses. Read [Honest limitations](#9-honest-limitations) before you start.

---

## 1. What it does

You connect your locked secondary phone to your primary phone (the one running Termux) with a USB OTG cable. The tool watches for the cable, automatically picks the best way to type PINs into the lock screen, and asks you only one question: how many digits the PIN has. It then tries common PINs first and, if needed, every possible PIN of that length, saving its progress after every single attempt so you can stop, lose power, or unplug at any time and pick up where it left off.

---

## 2. Quick Start

Open Termux on your primary phone and paste these four lines:

```bash
pkg install -y git
git clone https://github.com/sujonahmeddev/Pin-Checker-.git
cd Pin-Checker-
bash install.sh && ./run.sh
```

Then connect the phones with the OTG cable and press **ENTER** at the PIN-length question to use 4 digits. That is a complete run.

---

## 3. AUTO-DETECT explained

You never choose a mode by hand. The tool watches the cable and decides for you:

```
  Plug the OTG cable in
          │
          ▼
  ┌──────────────────────────┐   polled every 1.0 s; a change must be seen on
  │ Watcher fires           │   TWO consecutive polls before it counts, so one
  │ (debounced, ~1–2 s)     │   plug-in = exactly one detection cycle
  └────────────┬─────────────┘
               ▼
  ┌──────────────────────────┐   termux-usb -l · adb devices · /sys/bus/usb
  │ Capability probe         │   checks ADB, the HID bridge, and Bluetooth
  └────────────┬─────────────┘
               ▼
  ┌──────────────────────────┐   prints a colored panel: devices seen,
  │ Mode auto-selected       │   chosen mode, and WHY
  └────────────┬─────────────┘
               ▼
  ┌──────────────────────────┐
  │ Ask ONE question:        │   PIN length 4 / 6 / 8  (ENTER = 4)
  │ PIN length?              │
  └────────────┬─────────────┘
               ▼
  Two-phase search runs  ──►  state saved after EVERY attempt
```

**How detection works**

- **Poll:** every 1.0 second (`--watch-interval` changes it). Three probes run in order, and their results are merged: `termux-usb -l` (Android USB Host API), `adb devices`, and `/sys/bus/usb/devices` (kernel view).
- **Debounce:** a new device set is only committed after it is seen on two consecutive polls. A cable that wiggles, or a phone that re-enumerates, produces one event, not a storm.
- **Time to detect:** about 1–2 seconds after the cable settles.
- **Unplug during a run:** the search pauses, saves state, and waits. Re-plugging resumes it automatically, re-detecting the mode in case the channel changed.
- **Nothing plugged in at startup:** the tool waits up to 30 seconds, then falls back to manual mode. Use `--no-watch` to skip the wait entirely.

---

## 4. Works WITHOUT USB Debugging

This is the important part. Most phones have USB Debugging OFF, and a locked phone cannot have it switched on. So the tool's main path does **not** depend on it.

### Mode C — `usb-hid`: a keyboard the phone already trusts

A Raspberry Pi Pico running a small firmware (`firmware/pico_hid.py`) plugs into the **locked target phone** and presents itself as a **USB keyboard**. Your primary phone talks to that Pico over a serial link and tells it which digits to type.

Why this works on a lock screen:

1. **Android accepts USB HID keyboards natively.** A keyboard is the most basic USB class there is. It needs no driver, no permission dialog, no "Allow USB debugging" prompt, and no setting on the target.
2. **The lock screen is a normal input target.** The PIN pad takes keyboard digits exactly as it takes touch, so the keystrokes land in the lock screen's PIN field.
3. **Nothing on the target changes.** The Pico is powered from the target's own USB port, and the target never sees the tool — only keystrokes.

So the target needs **zero configuration**, and USB Debugging can stay off forever.

### Mode D — `manual`: no hardware at all

With no cable and no Pico, the tool prints each candidate PIN in priority order. You type it into the lock screen yourself, then answer `y` (unlocked), `n` (miss), or `q` (quit). Progress is still saved and resumable. It is slow, but it needs nothing but Termux.

---

## 5. Mode decision table

How the tool chooses, whether USB Debugging is on or off, and whether you have extra hardware:

| USB Debugging on target | Extra hardware | Chosen mode | What you need |
| --- | --- | --- | --- |
| **ON** (and the target authorizes this phone) | any | `adb` | OTG cable, RSA prompt accepted once |
| **OFF** | Pico bridge built | `usb-hid` | Mode C build (section 7) |
| **OFF** | no Pico, Bluetooth HID adapter ready | `ble-hid` | Bluetooth HID bridge (advanced) |
| **OFF** | none | `manual` | Nothing |

As an ASCII decision tree:

```
                 Cable plugged in?
                 │                │
                NO               YES
                 │                │
     Bluetooth HID ready?   ADB authorized (USB Debugging ON)?
       │           │           │                       │
      YES          NO         YES                      NO
       │           │           │                       │
    ble-hid     manual       adb          Pico / USB-TTL HID bridge answers PONG?
                                           │                    │
                                          YES                   NO
                                           │                    │
                                       usb-hid      Bluetooth HID ready?
                                                       │              │
                                                      YES             NO
                                                       │              │
                                                   ble-hid         manual
```

Bluetooth (`ble-hid`) is only chosen when no cable path is ready. ADB is preferred because it can detect unlock automatically.

---

## 6. Mode C build guide

### Hardware

| Part | Purpose | Approx. price (USD) | Approx. price (BDT) |
| --- | --- | --- | --- |
| Raspberry Pi Pico (RP2040) | USB HID keyboard | $4 list price (Pico 2: $5) | ~500–1,000 |
| USB-TTL serial adapter, **3.3 V logic** (CP2102 or FT232RL) | Serial link to Termux | $2–4 | ~250–500 |
| USB OTG cable | Primary phone → adapter | $1–2 | ~150–300 |
| Micro-USB data cable | Pico → target phone | $1 | ~120 |
| 3 female-to-female jumper wires | Wiring | $1 | ~50–100 |

Approximate total: **$8–12 / ~1,100–2,000 BDT**. The Pico price is the official Raspberry Pi list price; local BDT prices vary by shop and exchange rate, so check current prices before buying.

> **Voltage warning:** the Pico's GPIO pins are **3.3 V only and are not 5 V tolerant**. Many cheap CH340 modules switch their TX line to 5 V and can damage the Pico. Use a USB-TTL adapter that is set to 3.3 V logic (CP2102 and FT232RL boards usually have a jumper or a setting for this).

### Step 1 — Install CircuitPython on the Pico

1. Download the CircuitPython UF2 for your board from `https://circuitpython.org/board/raspberry_pi_pico/`.
2. Hold the **BOOTSEL** button on the Pico, plug it into your computer, and release. A drive named `RPI-RP2` appears.
3. Copy the `.uf2` file onto `RPI-RP2`. The Pico reboots and a drive named `CIRCUITPY` appears.

### Step 2 — Install the HID library

1. Download the **Adafruit CircuitPython Bundle** that matches your CircuitPython version.
2. Copy its `adafruit_hid/` folder into `CIRCUITPY/lib/`.

### Step 3 — Flash the firmware

Copy `firmware/pico_hid.py` from this repo onto `CIRCUITPY` and **rename it to `code.py`**. The Pico restarts and runs it.

### Step 4 — Wire it up

| USB-TTL adapter | Pico |
| --- | --- |
| TX | **GP1** (UART RX) |
| RX | **GP0** (UART TX) |
| GND | GND |
| VCC | **not connected** |

Leave the adapter's VCC disconnected. The Pico is powered from the target phone's USB port, and the adapter must not feed power into it.

### Step 5 — Connect

1. Plug the Pico's micro-USB port into the **target** phone. The target sees a keyboard.
2. Plug the USB-TTL adapter into your **primary** phone through the OTG cable.
3. Run `./run.sh`. The watcher detects the adapter, the probe gets `PONG` from the Pico, and `usb-hid` is selected.

You can check the Pico from Termux at any time with `./run.sh --diagnose`. It should show `usb-hid READY`.

---

## 7. Every CLI flag

Defaults are shown as the tool uses them. Almost everyone needs none of these.

| Flag | Default | Description | Example |
| --- | --- | --- | --- |
| `--mode {auto,adb,ble-hid,usb-hid,manual}` | `auto` | Override the auto-selected mode. Leave on `auto` normally. | `./run.sh --mode manual` |
| `--diagnose` | off | Show watcher probe status, mode table, and cable devices, then exit. | `./run.sh --diagnose` |
| `--length {4,6,8}` | asks | PIN length. Skips the length question. | `./run.sh --length 6` |
| `--delay SECONDS` | `1.2` | Pause between attempts. Increase it to be gentler on lockouts. | `./run.sh --delay 2.5` |
| `--strategy {full,dictionary}` | `full` | `full` runs dictionary then exhaustive. `dictionary` stops after the common-PIN phase. | `./run.sh --strategy dictionary` |
| `--max-attempts N` | unlimited | Stop after N attempts in this run. Useful for testing. | `./run.sh --max-attempts 20` |
| `--fresh` | off | Discard the saved session and ask for the PIN length again. | `./run.sh --fresh` |
| `--wizard` | off | Ask the PIN length again even when a session exists. | `./run.sh --wizard` |
| `--dry-run` | off | Simulate a full run with no hardware. Does not touch your real session. | `./run.sh --dry-run --dry-run-pin 2580` |
| `--dry-run-pin PIN` | `dictionary[5]` | The PIN that "succeeds" in dry-run. | `./run.sh --dry-run --dry-run-pin 1998` |
| `--plain` | off | Force the plain-text UI even when `rich` is installed. | `./run.sh --plain` |
| `--watch-interval SECONDS` | `1.0` | Seconds between cable polls. Minimum 0.2. | `./run.sh --watch-interval 2` |
| `--no-watch` | off | Turn off the cable watcher: probe once, no auto-pause or auto-resume. | `./run.sh --no-watch` |
| `--adb-path PATH` | `adb` | Path to the adb binary. | `./run.sh --adb-path /data/data/com.termux/files/usr/bin/adb` |
| `--adb-serial SERIAL` | auto | Choose one ADB device when several are connected. | `./run.sh --adb-serial R58M123` |
| `--no-swipe` | off | Skip the swipe-up gesture after waking the screen. | `./run.sh --no-swipe` |
| `--submit-key {enter,dpad_center}` | `enter` | Key that submits the PIN in ADB mode. Try `dpad_center` if PINs never submit. | `./run.sh --submit-key dpad_center` |
| `--serial-port PATH` | auto | Serial device for `usb-hid`. Normally auto-detected. | `./run.sh --serial-port /dev/ttyUSB0` |
| `--ble-address ADDR` | auto | Bluetooth address for `ble-hid`. | `./run.sh --ble-address AA:BB:CC:DD:EE:FF` |
| `--bt-classic` | off | Use Classic Bluetooth L2CAP HID instead of BLE. | `./run.sh --bt-classic` |
| `--version` | — | Print the version and exit. | `./run.sh --version` |

---

## 8. A worked example

This is an **illustrative** transcript of what a working Mode C run looks like. Your exact layout, colors, and timings will differ with terminal width and hardware.

```
$ ./run.sh
╭──────────────────────────────────────────────╮
│          PinCracker-Termux  v3.1.0           │
╰───── Single-file · offline · resumable ──────╯

╭──────────────── AUTO-DETECT DECISION ───────────────╮
│ Cable devices: USB 10c4:ea60 on port 1-1            │
│ Chosen mode:   usb-hid                              │
│ Why:           HID bridge answered PONG (/dev/ttyUSB0 answered PONG). The target needs no settings because Android accepts keyboard input on the lock screen. │
│ adb       no     ADB: no authorized device (USB Debugging may be OFF) │
│ usb-hid   READY  /dev/ttyUSB0 answered PONG         │
│ ble-hid   no     bleak not installed (optional Mode B) │
│ manual    READY  always available                   │
╰─────────────────────────────────────────────────────╯
Target PIN length (4/6/8) [4]:  ⏎   ← press ENTER for 4 digits
[OK] Saved to state/session.json.
Phase A · dictionary | 12/45 | PIN 1998 | ETA 0h 52m  ━━━━━━━━━━━━━━━━━━━━  27%
  1998 → no match
  ...
Phase A · dictionary | 45/45 | PIN 0101 | complete
Phase B · exhaustive | 2311/10000 | PIN 2317 | ETA 3h 06m  ━━━━━━━━━━━━━━━━━━━━  23%

── You re-plug the cable mid-run ──
╭────────── CABLE DISCONNECTED ──────────╮
│ Paused after 2311 attempts. Progress is saved. │
│ Re-plug the OTG cable and the search resumes by itself. │
╰────────────────────────────────────────╯
[OK] Cable detected again — resuming from the saved position.
Phase B · exhaustive | 2312/10000 | PIN 2318 | ETA 3h 05m

╭────────────── RUN SUMMARY ──────────────╮
│ Mode: usb-hid                           │
│ PIN length: 4 digits                    │
│ Attempts this run: 2419                 │
│ Total attempts: 2419                    │
│ Elapsed: 2h 9m                          │
│ State: state/session.json               │
│ Log: logs/attempts.jsonl                │
╰─────────────────────────────────────────╯
[OK] SUCCESS! PIN = 2580
[OK] Delete ./state and ./logs when done — they contain your PINs.
```

Each attempt also appends one line to `logs/attempts.jsonl`:

```json
{"detail": "HID keystrokes sent — confirm on screen", "index": 2311, "latency_ms": 1212.4, "mode": "usb-hid", "phase": "exhaustive", "pin": "2317", "result": "FAILURE", "timestamp": "2027-01-01T08:40:12+0000"}
```

---

## 9. Troubleshooting

| Problem | What to do |
| --- | --- |
| **Watcher never fires** (nothing is detected when I plug in) | Run `./run.sh --diagnose` and read the WATCHER PROBES table. Install `termux-api` (`pkg install termux-api`) **and** the **Termux:API** app from F-Droid to enable `termux-usb`. Use a data-capable OTG cable, not a charge-only one. Some phones only expose `/sys` to apps on certain builds; then `termux-usb` or ADB is the detector. |
| **Device listed as `unauthorized`** (ADB) | Unlock the target if you can, accept the **Allow USB debugging?** prompt, and tick **Always allow**. If you cannot unlock it, ADB is not possible: the tool will use `usb-hid` or `manual` instead. |
| **`adb: command not found`** | Run `pkg install android-tools`, or re-run `bash install.sh`. Then check `adb version`. |
| **`pip install -r requirements.txt` fails** | The tool still works. It falls back to plain-text output automatically. Retry later with `pip install -r requirements.txt`, or run `./run.sh --plain`. |
| **Process killed mid-run** (Android stops Termux) | Run `termux-wake-lock` (or `./run.sh`, which does it for you). Keep the screen on during long runs, and exempt Termux from battery optimization in Android settings. Progress survives a kill: run `./run.sh` again to resume. |
| **Resume file corrupted** (`state/session.json` won't load) | The tool moves it aside as `state/session.corrupt.<timestamp>` and asks the PIN length again. Nothing else is lost except that session's position. Your attempt log is untouched. |
| **Screen stays off / PINs never appear** | Try `--submit-key dpad_center`, remove `--no-swipe` if you added it, and check that the Pico's LED blinks during `TYPE`. On `usb-hid`, the keystrokes only reach the lock screen if the target's USB port is in host-capable mode and the Pico is the active keyboard. |
| **Attempts too fast or too slow** | Use `--delay 2.0` or higher to be gentler on the lockout counter. The default `1.2` is a balance. Very low values can trigger Android's cooldown sooner. |
| **Cable re-plugged mid-run** | This is handled. The run pauses, saves, re-detects, and resumes. If the mode changed (for example, ADB became authorized), the new mode is used and shown in a `RE-DETECTED` panel. |
| **Android shows a cooldown** ("Try again in 30 seconds") | Stop with Ctrl+C, wait at least the cooldown time, then re-run. The tool warns every 5 misses in a row. |
| **PINs fail even though they are right** | Check the target's PIN length. If the phone is set to 6 digits, run `./run.sh --length 6 --fresh`. |

---

## 10. Runtime estimates

Worst-case time to exhaust every PIN of a given length at the default **1.2 seconds per attempt** (pure delay, excluding device response time):

| Digits | Combinations | Time at 1.2 s/attempt | In hours | In days |
| --- | --- | --- | --- | --- |
| 4 | 10,000 | 12,000 s | **3.3 hours** | 0.14 days |
| 6 | 1,000,000 | 1,200,000 s | **333 hours** | **13.9 days** |
| 8 | 100,000,000 | 120,000,000 s | **33,333 hours** | **1,389 days (about 3.8 years)** |

Real runs usually finish much earlier, because the two-phase search tries common PINs first. Longer per-attempt times (a slow target screen, a longer `--delay`) increase these figures proportionally.

---

## 11. Honest limitations

1. **USB Debugging cannot be turned on from a locked phone.** That is why Mode C and Mode D exist, and why they are the default route.
2. **Success is not always detectable.** Only `adb` reads the screen state, so it can spot an unlock by itself. In `usb-hid`, `ble-hid`, and `manual` modes the tool cannot see the phone's reply. It asks you to confirm each hit (`y/N`). If you miss a success, the search keeps going.
3. **In `usb-hid`, unplugging only the Pico is not always seen.** The watcher sees the USB-TTL adapter. If you unplug the Pico from the target but leave the adapter in, the tool keeps sending keystrokes to nothing and logs them as attempts. Watch the screen, or pause the run if you are unsure.
4. **Lockouts and wipes are enforced by Android, not by this tool.** Android adds cooldowns after repeated wrong PINs, and some devices or policies erase data after too many failures. The tool cannot bypass, disable, or reset these, and it warns you when it sees a run of misses. **Do not test a phone where a wipe would be unacceptable.**
5. **100 million combinations (8 digits) are not realistically brute-forceable.** At 1.2 seconds per attempt it is about 3.8 years, and a lockout policy will stop it much sooner. For 6 and 8 digits, the dictionary phase is the practical route. Narrowing the search by what you know about the owner is far more effective than exhaustive enumeration.
6. **Only numeric PINs are supported.** Patterns, passwords, and fingerprint or face unlock are not attacked.
7. **Hardware-dependent parts are unverified here.** The Pico firmware and the Bluetooth path have been syntax- and logic-checked, but not tested on real hardware. Keyboard input on the lock screen is standard Android behaviour, but manufacturers (Samsung, Xiaomi, and others) can differ in how they handle USB input before unlock. Test on your own devices first.
8. **The cable watcher needs Android cooperation.** `termux-usb` requires the Termux:API app and a USB permission prompt the first time. `/sys/bus/usb` is often blocked by SELinux on recent Android versions. If every probe is unavailable, use `--no-watch --mode <mode>` explicitly.
9. **The tool is offline by design.** No cloud, no telemetry, no external API. Your state and logs stay on your device, and they **contain every PIN you tried**. Delete `./state` and `./logs` when you are done.

---

## 12. Why a single file?

The entire application lives in `pincracker.py`. There are no packages, no relative imports, no `__init__.py`, and no `sys.path` changes. Termux users clone tools into arbitrary folders (`~/`, `/sdcard`, `~/Downloads`) and run them from different directories, and multi-file layouts break on `ModuleNotFoundError` and wrong-path errors. One self-contained script eliminates that failure mode completely. Its state and log folders are anchored to the script's own location, so `python pincracker.py` works from any directory.

Internal sections are marked `# ===== CONFIG =====`, `# ===== TRANSPORTS =====`, `# ===== ENGINE =====`, `# ===== UI =====`, and `# ===== CLI =====`.

---

## 13. Publishing to GitHub

To publish your own copy of this project:

```bash
cd Pin-Checker-
git init
git add .
git commit -m "PinCracker-Termux: single-file, zero-config Termux PIN recovery"
git branch -M main
git remote add origin https://github.com/<YOUR_USERNAME>/<YOUR_REPO>.git
git push -u origin main
```

Replace `<YOUR_USERNAME>` and `<YOUR_REPO>` with your GitHub username and repository name. Create the empty repository on GitHub first. Do not commit your `state/` or `logs/` folders. The included `.gitignore` already excludes them.
