"""CircuitPython USB HID keyboard bridge firmware for Raspberry Pi Pico.

Copy this file to the Pico's CIRCUITPY drive as ``code.py``.

Wiring (UART0 between Termux's USB-TTL adapter and the Pico)::

    USB-TTL TX  ----> GP1 (UART0 RX)
    USB-TTL RX  <---- GP0 (UART0 TX)
    USB-TTL GND ---- GND        (common ground, mandatory)
    USB-TTL VCC --X-- (do NOT back-feed Pico VBUS; power Pico from target USB)

The Pico's micro-USB port plugs into the TARGET phone and enumerates as a
standard USB HID keyboard. Termux sends LF-terminated ASCII commands over the
TTL serial link and receives short acknowledgements.

Protocol (115200 baud, 8N1):
    PING        -> PONG
    VER         -> VER:pico-hid-1.0
    CLEAR       -> OK        (16 BACKSPACE presses)
    WAKE        -> OK        (ENTER press to wake display)
    TYPE:2580   -> OK        (digits followed by ENTER)
    LED:1 / :0  -> OK        (toggle board LED for diagnostics)
    anything else -> ERR:<reason>
"""

from __future__ import annotations

import time

import board
import busio
import digitalio
import usb_hid
from adafruit_hid.keyboard import Keyboard
from adafruit_hid.keyboard_layout_us import KeyboardLayoutUS
from adafruit_hid.keycode import Keycode

VERSION = "pico-hid-1.0"
BAUDRATE = 115200
CLEAR_COUNT = 16
KEY_DELAY = 0.02  # Seconds between press and release; increase for slow phones.

uart = busio.UART(board.GP0, board.GP1, baudrate=BAUDRATE, timeout=0.05)
keyboard = Keyboard(usb_hid.devices)
layout = KeyboardLayoutUS(keyboard)

led = digitalio.DigitalInOut(board.LED)
led.direction = digitalio.Direction.OUTPUT

DIGIT_KEYCODES = {
    "0": Keycode.NUMBER_0,
    "1": Keycode.NUMBER_1,
    "2": Keycode.NUMBER_2,
    "3": Keycode.NUMBER_3,
    "4": Keycode.NUMBER_4,
    "5": Keycode.NUMBER_5,
    "6": Keycode.NUMBER_6,
    "7": Keycode.NUMBER_7,
    "8": Keycode.NUMBER_8,
    "9": Keycode.NUMBER_9,
}


def reply(message: str) -> None:
    """Write an LF-terminated acknowledgement to the serial bridge."""
    uart.write((message + "\n").encode("ascii"))


def tap(keycode: int) -> None:
    """Press and release one HID keycode."""
    keyboard.press(keycode)
    time.sleep(KEY_DELAY)
    keyboard.release(keycode)


def handle_command(line: str) -> None:
    """Execute one protocol command and send its response."""
    command = line.strip().upper()
    if command == "PING":
        reply("PONG")
    elif command == "VER":
        reply("VER:" + VERSION)
    elif command == "CLEAR":
        for _ in range(CLEAR_COUNT):
            tap(Keycode.BACKSPACE)
        reply("OK")
    elif command == "WAKE":
        tap(Keycode.ENTER)
        reply("OK")
    elif command.startswith("TYPE:"):
        pin = command[5:]
        if not pin or len(pin) > 12 or not all(c in DIGIT_KEYCODES for c in pin):
            reply("ERR:invalid pin")
            return
        led.value = True
        for digit in pin:
            tap(DIGIT_KEYCODES[digit])
        tap(Keycode.ENTER)
        led.value = False
        reply("OK")
    elif command in ("LED:0", "LED:1"):
        led.value = command == "LED:1"
        reply("OK")
    else:
        reply("ERR:unknown command")


def main() -> None:
    """Read serial lines forever, tolerating malformed input without crashing."""
    led.value = False
    buffer = bytearray()
    while True:
        data = uart.read()
        if data:
            for byte in data:
                if byte == 0x0A:  # LF
                    try:
                        handle_command(buffer.decode("ascii"))
                    except Exception as exc:  # noqa: BLE001 - keep bridge alive
                        reply("ERR:" + str(exc)[:40])
                    buffer.clear()
                elif byte not in (0x0D, 0x00) and len(buffer) < 128:
                    buffer.append(byte)


main()
