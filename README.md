# Pin-Checker- / PinCracker-Termux

A resumable, two-phase numeric PIN recovery utility for Termux (Android), built
to drive a second, personally owned Android phone over USB OTG via ADB.

The complete project lives in [`pincracker-termux/`](pincracker-termux/):

- [`pincracker-termux/README.md`](pincracker-termux/README.md) — full installation,
  OTG/USB-debugging setup, usage, troubleshooting, and GitHub push guide.
- [`pincracker-termux/pincracker.py`](pincracker-termux/pincracker.py) — CLI entry point.

## Quick start

```bash
cd pincracker-termux
pkg install python android-tools
pip install -r requirements.txt
python pincracker.py --dry-run --dry-run-pin 1234 --delay 0
```

Use only on devices you own or are explicitly authorized to test.
