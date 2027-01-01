"""CircuitPython USB HID keyboard firmware for Raspberry Pi Pico (Mode C).

Copy this file to the Pico's CIRCUITPY drive as ``code.py``.

Wiring between Termux's USB-TTL serial adapter and the Pico:

    Adapter TX -> GP1 (UART0 RX)
    Adapter RX <- GP0 (UART0 TX)
    Adapter GND -> GND
    Adapter VCC -> NOT CONNECTED (power the Pico from the target phone's USB)

The Pico's micro-USB port plugs into the TARGET phone and appears as a normal
USB keyboard, so no USB Debugging or settings are needed on the target.

Protocol (115200 baud, 8N1, LF-terminated):
    PING       -> PONG
    CLEAR      -> OK     (16 backspaces)
    WAKE       -> OK     (ENTER)
    TYPE:1234  -> OK     (digits then ENTER)
    anything else -> ERR:<reason>
"""

import time

import board
import busio
import digitalio
import usb_hid
from adafruit_hid.keyboard import Keyboard
from adafruit_hid.keyboard_layout_us import KeyboardLayoutUS
from adafruit_hid.keycode import Keycode

BAUDRATE = 115200
CLEAR_COUNT = 16
KEY_DELAY = 0.02

uart = busio.UART(board.GP0, board.GP1, baudrate=BAUDRATE, timeout=0.05)
keyboard = Keyboard(usb_hid.devices)
layout = KeyboardLayoutUS(keyboard)
led = digitalio.DigitalInOut(board.LED)
led.direction = digitalio.Direction.OUTPUT

DIGITS = {
    "0": Keycode.NUMBER_0, "1": Keycode.NUMBER_1, "2": Keycode.NUMBER_2,
    "3": Keycode.NUMBER_3, "4": Keycode.NUMBER_4, "5": Keycode.NUMBER_5,
    "6": Keycode.NUMBER_6, "7": Keycode.NUMBER_7, "8": Keycode.NUMBER_8,
    "9": Keycode.NUMBER_9,
}


def reply(text):
    """Send an LF-terminated response over UART."""
    uart.write((text + "\n").encode("ascii"))


def tap(keycode):
    """Press and release one HID keycode."""
    keyboard.press(keycode)
    time.sleep(KEY_DELAY)
    keyboard.release(keycode)


def handle(line):
    """Execute one command from Termux."""
    cmd = line.strip().upper()
    if cmd == "PING":
        reply("PONG")
    elif cmd == "CLEAR":
        for _ in range(CLEAR_COUNT):
            tap(Keycode.BACKSPACE)
        reply("OK")
    elif cmd == "WAKE":
        tap(Keycode.ENTER)
        reply("OK")
    elif cmd.startswith("TYPE:"):
        pin = cmd[5:]
        if not pin or len(pin) > 12 or any(c not in DIGITS for c in pin):
            reply("ERR:invalid pin")
            return
        led.value = True
        for digit in pin:
            tap(DIGITS[digit])
        tap(Keycode.ENTER)
        led.value = False
        reply("OK")
    else:
        reply("ERR:unknown command")


def main():
    """Read serial lines forever and answer commands without crashing."""
    led.value = False
    buffer = bytearray()
    while True:
        data = uart.read()
        if data:
            for byte in data:
                if byte == 0x0A:  # LF
                    try:
                        handle(buffer.decode("ascii"))
                    except Exception as exc:
                        reply("ERR:" + str(exc)[:40])
                    buffer.clear()
                elif byte not in (0x0D, 0x00) and len(buffer) < 128:
                    buffer.append(byte)


main()
