// Arduino Pro Micro (ATmega32U4) USB HID keyboard bridge for Mode C.
// Flash with Arduino IDE: Tools > Board > SparkFun Pro Micro (5V, 16MHz).
//
// Wiring to Termux's USB-TTL serial adapter:
//   Adapter TX  -> Pro Micro RX1 (pin 2)
//   Adapter RX  <- Pro Micro TX0 (pin 1)
//   Adapter GND -> GND
//   Pro Micro USB port -> TARGET phone (enumerates as USB HID keyboard)
//
// Serial protocol: 115200 baud, LF-terminated (same as pico_hid.py).

#include <Keyboard.h>

const int CLEAR_COUNT = 16;
String buffer = "";

void tap(char key) {
  Keyboard.press(key);
  delay(20);
  Keyboard.release(key);
}

void reply(const String &msg) {
  Serial.print(msg);
  Serial.print('\n');
  Serial.flush();
}

void handleCommand(String line) {
  line.trim();
  line.toUpperCase();
  if (line == "PING") {
    reply("PONG");
  } else if (line == "VER") {
    reply("VER:promicro-hid-1.0");
  } else if (line == "CLEAR") {
    for (int i = 0; i < CLEAR_COUNT; i++) tap(KEY_BACKSPACE);
    reply("OK");
  } else if (line == "WAKE") {
    tap(KEY_RETURN);
    reply("OK");
  } else if (line.startsWith("TYPE:")) {
    String pin = line.substring(5);
    if (pin.length() == 0 || pin.length() > 12) {
      reply("ERR:invalid pin");
      return;
    }
    for (unsigned int i = 0; i < pin.length(); i++) {
      char c = pin.charAt(i);
      if (c < '0' || c > '9') {
        reply("ERR:invalid digit");
        return;
      }
      tap(c);
    }
    tap(KEY_RETURN);
    reply("OK");
  } else {
    reply("ERR:unknown command");
  }
}

void setup() {
  Serial.begin(115200);
  Keyboard.begin();
  // Do NOT wait for !Serial: the Pro Micro is powered by the target phone,
  // and commands arrive on hardware UART1 (RX1/TX1), not USB CDC.
}

void loop() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n') {
      handleCommand(buffer);
      buffer = "";
    } else if (c != '\r' && buffer.length() < 128) {
      buffer += c;
    }
  }
}
