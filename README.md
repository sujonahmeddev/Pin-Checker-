# Pin-Checker- / PinCracker-Termux v2

A four-mode, fully offline, resumable numeric PIN recovery utility for Termux
that works **whether or not USB Debugging is enabled** on your own secondary
Android phone.

Complete project: [`pincracker-termux/`](pincracker-termux/) ·
[Full README](pincracker-termux/README.md) ·
[CLI entry point](pincracker-termux/cli.py)

| Mode | When | Mechanism |
| --- | --- | --- |
| A · ADB | USB Debugging ON | `adb shell input` + `dumpsys` unlock detection |
| B · Bluetooth HID | Debugging OFF, HID bridge paired | BLE GATT / Classic L2CAP HID keyboard reports |
| C · USB HID Bridge (recommended) | Debugging OFF, zero target config | Pico/Pro Micro HID keyboard over UART (`pyserial`) |
| D · Manual-Assisted | No hardware | Prioritized candidate list + hit/miss tracking |

```bash
cd pincracker-termux
pkg install python android-tools git
pip install -r requirements.txt
python cli.py --detect-only
python cli.py --dry-run --dry-run-pin 2580 --delay 0
```

Use only on devices you own or are explicitly authorized to test.
