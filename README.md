# PinCracker-Termux

Recover the numeric lock-screen PIN of your own Android phone from Termux in one command — no configuration needed.

```
  ____  _       _            _____                      _   _
 |  _ \(_) __ _| |__  _   _ |_   _|__ _ __ _ __ ___  __| | | |_
 | |_) | |/ _` | '_ \| | | |  | |/ _ \ '__| '_ ` _ \/ _` | | __|
 |  __/| | (_| | | | | |_| |  | |  __/ |  | | | | | | (_| | | |_
 |_|   |_|\__,_|_| |_|\__, |  |_|\___|_|  |_| |_| |_|\__,_|  \__|
                      |___/                  for Termux · v3.0
```

---

## 1. What it does

You plug your own secondary Android phone into your primary phone with a USB OTG cable, and this tool tries numeric PINs on the lock screen until it finds yours. It automatically figures out which connection method is available — USB Debugging, a Bluetooth/USB keyboard bridge, or plain manual mode — and starts with the most common PINs before trying every combination. It saves its place after every single attempt, so you can stop with Ctrl+C, lose battery, or unplug the cable and simply run it again to continue.

> **Only use this on phones you own or have explicit written permission to test.**

---

## 2. Quick Start

Copy these **4 lines** into Termux on your primary phone (in the folder where you cloned this repo), and follow the on-screen wizard — pressing ENTER at every question works:

```bash
pkg update -y && pkg install -y git
git clone https://github.com/sujonahmeddev/Pin-Checker-.git && cd Pin-Checker-
chmod +x install.sh run.sh && ./install.sh
./run.sh
```

That's it. The first run asks four simple questions with safe defaults (PIN length, strategy, delay, mode), then starts automatically. Later runs skip the wizard and **auto-resume** from `./state/session.json`.

---

## 3. One-command install (`install.sh`)

`./install.sh` does everything once, and is safe to re-run:

- Checks that it is running inside Termux (`command -v pkg`) — exits with a clear message otherwise.
- Runs `pkg update -y && pkg upgrade -y`.
- Installs `python`, `android-tools` (provides `adb`), and `git`.
- Runs `pip install -r requirements.txt` (`rich` for the pretty UI, `pyserial` for the Pico bridge).
- Runs `termux-setup-storage` (non-fatal if you decline or it fails).
- Runs `termux-wake-lock` and prints confirmation — Android will not kill long runs.
- Verifies `adb version` and prints it.
- Marks `run.sh` and `pincracker.py` executable.

Every optional step is wrapped so one hiccup (e.g. a flaky network) never aborts the whole install. If `pip install` fails, the app automatically falls back to a **stdlib-only plain-text UI** and still works.

---

## 4. First run: the wizard

On the first run you see:

```
--- FIRST-RUN SETUP ---
Press ENTER at any question to accept the default.
You can change any of these later with CLI flags.

Target PIN length (4/6/8) [4]:
Search strategy: full=dictionary+exhaustive, dictionary=common only [full]:
Delay between attempts in seconds [1.2]:
Operating mode [auto -> adb]:
```

Press **ENTER four times** and you get: 4-digit PIN, dictionary + exhaustive search, 1.2 s between attempts, and auto-detected mode. Your answers are saved to `./state/session.json`.

To see the wizard again: `./run.sh --wizard` (or `--fresh` to discard the saved session).

---

## 5. Connecting the target phone

### If USB Debugging is ALREADY ON (Mode A — easiest)

1. Connect target phone → OTG adapter → primary phone.
2. On the target phone, tap **Allow USB debugging?** (tick "Always allow" if offered).
3. Check: `adb devices` should show a serial with state `device`.
4. Run `./run.sh`. The tool verifies `adb shell get-state` and the lock screen automatically.

### If USB Debugging is OFF (the usual case)

You cannot turn USB Debugging on without unlocking first, so the tool uses a **USB HID keyboard bridge** instead (Mode C, recommended) or Bluetooth HID (Mode B). Both need **zero settings on the target phone** (beyond pairing in Mode B).

**Mode C — Raspberry Pi Pico / Arduino Pro Micro (~$10 / ~1,200 BDT):**

```
Primary phone --OTG--> USB-TTL adapter <--TX/RX/GND--> Pico --USB--> Target phone
 (Termux pyserial)     (CH340/CP2102)                  (HID keyboard)
```

1. Download CircuitPython for Raspberry Pi Pico from `https://circuitpython.org/board/raspberry_pi_pico/`. Hold **BOOTSEL**, plug in the Pico, copy the `.uf2` to the `RPI-RP2` drive.
2. Download the Adafruit CircuitPython Bundle matching your CircuitPython version; copy its `adafruit_hid/` folder to `lib/` on `CIRCUITPY`.
3. Copy `firmware/pico_hid.py` to `CIRCUITPY/code.py`.
4. Wire: adapter **TX → GP1**, **RX → GP0**, **GND → GND**. **Leave adapter VCC disconnected** — power the Pico from the target phone's USB port.
5. Plug the Pico's USB port into the target phone, plug the USB-TTL adapter into your primary phone via OTG, then run `./run.sh --mode usb-hid`.

Test the bridge manually:

```bash
python -c "import serial,time; s=serial.Serial('/dev/ttyUSB0',115200,timeout=2); s.write(b'PING\n'); print(s.readline()); s.close()"
# -> b'PONG\r\n'
```

**Mode B — Bluetooth HID:** pair a BLE/Classic HID keyboard bridge with the target from its lock screen (Quick Settings → Bluetooth is often reachable before unlock), then run `./run.sh --mode ble-hid --ble-address AA:BB:CC:DD:EE:FF`. Install `bleak` first (`pip install bleak==0.22.3`) for BLE, or `pybluez` for Classic L2CAP. HID reports are sent as 8-byte USB boot keyboard reports. If the target does not expose HID or pairing fails, use Mode C or Mode D.

**Mode D — no hardware:** `./run.sh --mode manual`. The tool prints each candidate; type `y` for hit, Enter/`n` for miss, `q` to stop.

---

## 6. Modes and flags

Run `./run.sh --diagnose` any time to see which modes are READY and what the tool recommends:

```
--- MODE DIAGNOSIS ---
MODE      STATUS  DETAIL
adb       READY   R58M1234567 · authorized, lock screen active
usb-hid   OFFLINE no USB serial bridge found
ble-hid   OFFLINE bleak not installed
manual    READY   always available
Recommended mode: adb
```

| Mode | USB Debugging on target? | Target setup | How hits are detected |
| --- | --- | --- | --- |
| `adb` | ON | Accept RSA prompt | Automatic (`dumpsys window` / `dumpsys keyguard`) |
| `usb-hid` | **OFF OK** | **Zero** — USB keyboard | You confirm (`y/N`) |
| `ble-hid` | **OFF OK** | Pair HID bridge | You confirm (`y/N`) |
| `manual` | **OFF OK** | None | You mark hit/miss |

Useful examples:

```bash
./run.sh --diagnose                       # check connections only
./run.sh --length 6                       # force 6 digits
./run.sh --delay 2.0                      # slower, safer against lockouts
./run.sh --strategy dictionary            # only common PINs, no exhaustive phase
./run.sh --mode manual                    # force software-only mode
./run.sh --mode usb-hid --serial-port /dev/ttyUSB0
./run.sh --mode adb --submit-key dpad_center --no-swipe
./run.sh --max-attempts 20                # short bounded test
./run.sh --dry-run                        # verify everything without hardware
./run.sh --dry-run --dry-run-pin 2580 --length 4
./run.sh --plain                          # force stdlib-only plain-text UI
./run.sh --fresh                          # discard session and run wizard again
```

`--dry-run` simulates a complete run with realistic progress, logs to `./logs/dry-run.jsonl`, and never touches `./state/session.json` — so your real progress is preserved.

---

## 7. Two-phase search & resume

- **Phase A (dictionary):** high-frequency PINs first, in category order — `repeated` (e.g. `0000`, `121212`), `sequential` (`1234`, `4321`, `12345678`), `keypad-pattern` (`2580`, `8520`, `1004` — geometric shapes on the 3×4 keypad), and `date-based` (`1998`, `19051905` — birth years and anniversaries). These cover a large share of real-world PINs in minutes, and you can edit `COMMON_PINS` at the top of `pincracker.py` to add your own guesses.
- **Phase B (exhaustive):** every zero-padded combination from `000…0` to `999…9`. Index `i` maps to `f"{i:0{n}d}"`, a one-to-one mapping with **no duplicates and no gaps** — and O(1) resume to any index.
- **Resume:** `./state/session.json` is written atomically after **every attempt**, and every attempt is appended to `./logs/attempts.jsonl` with timestamp, mode, phase, PIN, result, and latency. Ctrl+C (at any prompt), battery death, or cable unplug lose at most one attempt. Just run `./run.sh` again; it resumes without asking.
- **Lockouts:** Android enforces progressive cooldowns (often 30 s after 5 failures, then longer). The tool warns every 5 misses; use `--delay 2.0` or higher, or pause a few minutes and resume. It cannot bypass Android's lockout or wipe policy.

**Estimated worst case** at `--delay 1.2` (~1.7 s/attempt including ADB overhead, continuous 24/7):

| Length | Combinations | Worst-case exhaustive time |
| --- | --- | --- |
| 4 digits | 10,000 | **~4.7 hours** |
| 6 digits | 1,000,000 | **~19.7 days** |
| 8 digits | 100,000,000 | **~5.4 years** |

Realistic runs almost always finish in Phase A. Long 6/8-digit runs are usually blocked by Android lockouts long before exhausting the space.

---

## 8. Troubleshooting

| Problem | Fix |
| --- | --- |
| "This installer must be run inside Termux" | Install Termux from F-Droid (not the Play Store), then run `./install.sh` again. |
| `adb devices` shows `unauthorized` | Accept the USB debugging dialog on the target; tick "Always allow". |
| `adb devices` is empty / `offline` | Use a **data-capable** OTG cable, replug, then `adb kill-server && adb start-server`. |
| USB Debugging is OFF and cannot be turned on | Normal! Use Mode C (`--mode usb-hid`, Pico keyboard) or Mode D (`--mode manual`). |
| Pico serial port not found | Check OTG + USB-TTL adapter, connect TX/RX/GND, verify `firmware/pico_hid.py` is `code.py` on `CIRCUITPY`, or pass `--serial-port /dev/ttyUSB0`. |
| `PING` gets no `PONG` | Swap TX/RX, confirm 115200 baud, reflash `code.py`. |
| Bluetooth pairing fails from lock screen | Your OEM blocks it; use Mode C (zero target config). |
| Nothing happens / PINs never register | Increase `--delay 2.0`, try `--submit-key dpad_center`, try `--no-swipe`, and check `./logs/attempts.jsonl`. |
| "Try again in 30 s" / lockout | Stop with Ctrl+C, wait 5+ minutes, then `./run.sh --delay 3.0` to resume. |
| Session file corrupted | Automatically quarantined as `state/session.corrupt.*`; re-run `./run.sh`. |
| `rich` not installed / pip failed | No problem — the tool prints a warning and uses stdlib-only plain-text output. |
| Run is killed by Android | Run `./run.sh` (re-acquires `termux-wake-lock`) and keep the screen on. |

---

## 9. Limitations & honest caveats

1. USB Debugging **cannot** be enabled while the phone is locked — that is why Modes B/C/D exist.
2. Only numeric PINs are supported (not patterns, passwords, or biometrics).
3. Bluetooth and USB HID are output-only: the target cannot tell the tool "unlocked", so you confirm hits yourself. Only ADB and manual modes detect success automatically.
4. Android rate limiting, cooldowns, and factory-reset-after-N-failures are enforced by the phone and cannot be disabled by this tool. On modern devices, exhaustive 6/8-digit attacks are usually infeasible.
5. Termux cannot act as a Bluetooth HID peripheral directly on stock Android; Mode B requires an external HID bridge to pair with.
6. Logs and state files contain every tried PIN — delete `./state` and `./logs` when you are done.
7. No cloud services, telemetry, root, or external API calls: everything runs offline on your two phones.

---

## 10. Why a single file?

The entire application lives in `pincracker.py` — no packages, no relative imports, no `__init__.py`, no `sys.path` tricks. People clone Termux tools into arbitrary folders (`~/Downloads`, `/sdcard`, `$HOME`), run them from different working directories, and hit `ModuleNotFoundError` or wrong-path errors with multi-file layouts. One self-contained script (with clearly marked `CONFIG`, `UI`, `TRANSPORTS`, `ENGINE`, and `CLI` sections) eliminates import-path breakage completely and makes the tool trivial to copy onto a phone.

---
