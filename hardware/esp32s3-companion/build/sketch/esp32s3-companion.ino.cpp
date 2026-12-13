#include <Arduino.h>
#line 1 "E:\\dsharness\\软件\\dsh-voice\\hardware\\esp32s3-companion\\esp32s3-companion.ino"
// DSH Xiaozhi Companion — ESP32-S3 desktop button + RGB status lamp + serial bridge
// Board: ESP32-S3 (QFN56), 16MB flash, 8MB PSRAM, RGB LED on GPIO48, BOOT button on GPIO0
// Protocol: newline-delimited JSON (NDJSON) over UART0 @ 115200 (CH340 -> COM3)

#include "esp32-hal-rgb-led.h"

#define FW_VERSION "dsh-companion-0.1.0"
#define SERIAL_BAUD 115200
#define BTN_PIN 0
#define RGB_DEFAULT_PIN PIN_RGB_LED  // 48 on ESP32-S3-DevKitC-1

// ---- LED animation state -------------------------------------------------
static uint8_t ledPin = RGB_DEFAULT_PIN;
static uint8_t brightness = 64;      // 0..255 master brightness
static String   ledState = "idle";   // idle|thinking|speaking|listening|alert|muted|locked|off|custom
static uint32_t customRgb = 0x0080FF; // custom color (RRGGBB)

static uint8_t r = 0, g = 0, b = 0;

// ---- Button state --------------------------------------------------------
static bool btnPressed = false;
static bool btnLongFired = false;
static unsigned long btnPressStart = 0;
static unsigned long btnLastClickAt = 0;
static int  btnClickCount = 0;

#line 27 "E:\\dsharness\\软件\\dsh-voice\\hardware\\esp32s3-companion\\esp32s3-companion.ino"
void emitJson(const String& body);
#line 31 "E:\\dsharness\\软件\\dsh-voice\\hardware\\esp32s3-companion\\esp32s3-companion.ino"
void setLedColor(uint8_t rr, uint8_t gg, uint8_t bb);
#line 37 "E:\\dsharness\\软件\\dsh-voice\\hardware\\esp32s3-companion\\esp32s3-companion.ino"
void setLedState(const String& s);
#line 45 "E:\\dsharness\\软件\\dsh-voice\\hardware\\esp32s3-companion\\esp32s3-companion.ino"
void ledTick();
#line 108 "E:\\dsharness\\软件\\dsh-voice\\hardware\\esp32s3-companion\\esp32s3-companion.ino"
void handleCommand(const String& line);
#line 185 "E:\\dsharness\\软件\\dsh-voice\\hardware\\esp32s3-companion\\esp32s3-companion.ino"
void setup();
#line 212 "E:\\dsharness\\软件\\dsh-voice\\hardware\\esp32s3-companion\\esp32s3-companion.ino"
void loop();
#line 27 "E:\\dsharness\\软件\\dsh-voice\\hardware\\esp32s3-companion\\esp32s3-companion.ino"
void emitJson(const String& body) {
  Serial.println(body);
}

void setLedColor(uint8_t rr, uint8_t gg, uint8_t bb) {
  r = rr; g = gg; b = bb;
  uint8_t br = brightness;
  rgbLedWrite(ledPin, (rr * br) >> 8, (gg * br) >> 8, (bb * br) >> 8);
}

void setLedState(const String& s) {
  ledState = s;
  // reset animation phase immediately
}

// breathing sine between base color scaled low..high
static uint32_t breathePhase = 0;

void ledTick() {
  breathePhase++;
  uint32_t t = millis();
  float ph = (float)(t % 4000) / 4000.0f;          // 4s cycle
  float breath = (sinf(ph * 2.0f * PI) + 1.0f) / 2.0f; // 0..1

  if (ledState == "off") {
    rgbLedWrite(ledPin, 0, 0, 0);
    return;
  }
  if (ledState == "custom") {
    uint8_t cr = (customRgb >> 16) & 0xFF;
    uint8_t cg = (customRgb >> 8) & 0xFF;
    uint8_t cb = customRgb & 0xFF;
    setLedColor(cr, cg, cb);
    return;
  }
  if (ledState == "idle") {
    // cyan slow breathe
    float k = 0.12f + 0.88f * breath;
    setLedColor((uint8_t)(0 * k), (uint8_t)(140 * k), (uint8_t)(180 * k));
    return;
  }
  if (ledState == "thinking") {
    // violet fast breathe
    float k = 0.15f + 0.85f * breath;
    setLedColor((uint8_t)(130 * k), (uint8_t)(40 * k), (uint8_t)(220 * k));
    return;
  }
  if (ledState == "speaking") {
    // green pulse
    float p = (float)(t % 600) / 600.0f;
    float k = p < 0.5f ? p * 2.0f : (1.0f - p) * 2.0f;
    k = 0.15f + 0.85f * k;
    setLedColor((uint8_t)(0 * k), (uint8_t)(255 * k), (uint8_t)(40 * k));
    return;
  }
  if (ledState == "listening") {
    // blue pulse
    float p = (float)(t % 700) / 700.0f;
    float k = p < 0.5f ? p * 2.0f : (1.0f - p) * 2.0f;
    k = 0.15f + 0.85f * k;
    setLedColor((uint8_t)(20 * k), (uint8_t)(90 * k), (uint8_t)(255 * k));
    return;
  }
  if (ledState == "alert") {
    // red/blue flash
    bool red = (t % 500) < 250;
    setLedColor(red ? 255 : 0, 0, red ? 0 : 255);
    return;
  }
  if (ledState == "muted") {
    setLedColor(160, 0, 0);
    return;
  }
  if (ledState == "locked") {
    setLedColor(180, 180, 180);
    return;
  }
  // fallback idle
  setLedColor(0, 140, 180);
}

void handleCommand(const String& line) {
  // Minimal JSON field extraction (no external lib)
  if (line.indexOf("\"type\":\"led\"") >= 0 || line.indexOf("\"type\": \"led\"") >= 0) {
    if (line.indexOf("\"state\"") >= 0) {
      int p = line.indexOf("\"state\"");
      int c1 = line.indexOf('"', p + 8);
      int c2 = line.indexOf('"', c1 + 1);
      if (c1 >= 0 && c2 > c1) {
        String s = line.substring(c1 + 1, c2);
        setLedState(s);
        emitJson("{\"type\":\"ack\",\"led\":\"" + s + "\"}");
        return;
      }
    }
    if (line.indexOf("\"rgb\"") >= 0) {
      int p = line.indexOf("\"rgb\"");
      int c1 = line.indexOf('"', p + 6);
      int c2 = line.indexOf('"', c1 + 1);
      if (c1 >= 0 && c2 > c1) {
        String hex = line.substring(c1 + 1, c2);
        hex.replace("#", "");
        if (hex.length() == 6) {
          customRgb = (uint32_t)strtoul(hex.c_str(), NULL, 16);
          ledState = "custom";
          emitJson("{\"type\":\"ack\",\"rgb\":\"" + hex + "\"}");
          return;
        }
      }
    }
    emitJson("{\"type\":\"ack\",\"ok\":false,\"reason\":\"bad_led_command\"}");
    return;
  }

  if (line.indexOf("\"type\":\"lock\"") >= 0 || line.indexOf("\"type\": \"lock\"") >= 0) {
    bool on = line.indexOf("\"on\":true") >= 0;
    setLedState(on ? "locked" : "idle");
    emitJson("{\"type\":\"ack\",\"lock\":" + String(on ? "true" : "false") + "}");
    return;
  }

  if (line.indexOf("\"type\":\"brightness\"") >= 0) {
    int p = line.indexOf("\"value\"");
    int c1 = line.indexOf(':', p);
    if (c1 >= 0) {
      int v = line.substring(c1 + 1).toInt();
      if (v >= 0 && v <= 255) {
        brightness = v;
        emitJson("{\"type\":\"ack\",\"brightness\":" + String(v) + "}");
        return;
      }
    }
    emitJson("{\"type\":\"ack\",\"ok\":false,\"reason\":\"bad_brightness\"}");
    return;
  }

  if (line.indexOf("\"type\":\"rgb_pin\"") >= 0) {
    int p = line.indexOf("\"pin\"");
    int c1 = line.indexOf(':', p);
    if (c1 >= 0) {
      int pin = line.substring(c1 + 1).toInt();
      if (pin >= 0 && pin <= 48) {
        ledPin = pin;
        emitJson("{\"type\":\"ack\",\"rgb_pin\":" + String(pin) + "}");
        return;
      }
    }
  }

  if (line.indexOf("\"type\":\"ping\"") >= 0) {
    emitJson("{\"type\":\"pong\",\"heap\":" + String(ESP.getFreeHeap()) +
             ",\"uptime_ms\":" + String(millis()) + "}");
    return;
  }

  emitJson("{\"type\":\"ack\",\"ok\":false,\"reason\":\"unknown_command\"}");
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(50);

  // Boot self-test: white blink x3 on RGB LED
  for (int i = 0; i < 3; i++) {
    rgbLedWrite(ledPin, 200, 200, 200);
    delay(120);
    rgbLedWrite(ledPin, 0, 0, 0);
    delay(120);
  }

  pinMode(BTN_PIN, INPUT_PULLUP);

  uint64_t mac = ESP.getEfuseMac();
  char macHex[13];
  snprintf(macHex, sizeof(macHex), "%02x%02x%02x%02x%02x%02x",
           (uint8_t)(mac >> 40) & 0xFF, (uint8_t)(mac >> 32) & 0xFF,
           (uint8_t)(mac >> 24) & 0xFF, (uint8_t)(mac >> 16) & 0xFF,
           (uint8_t)(mac >> 8) & 0xFF, (uint8_t)(mac) & 0xFF);

  emitJson("{\"type\":\"hello\",\"device\":\"esp32s3-" + String(macHex) +
           "\",\"chip\":\"ESP32-S3\",\"flash\":16,\"psram\":8,\"led_pin\":" +
           String(ledPin) + ",\"fw\":\"" FW_VERSION "\"}");
  setLedState("idle");
}

void loop() {
  // ---- button sampling (GPIO0 active LOW) ----
  bool nowPressed = (digitalRead(BTN_PIN) == LOW);
  unsigned long now = millis();

  if (nowPressed && !btnPressed) {
    btnPressed = true;
    btnPressStart = now;
    btnLongFired = false;
  }
  else if (!nowPressed && btnPressed) {
    // release
    unsigned long dur = now - btnPressStart;
    if (dur > 30) { // debounce
      if (dur >= 800 && !btnLongFired) {
        emitJson("{\"type\":\"button\",\"event\":\"long\",\"duration_ms\":" + String(dur) + "}");
        btnLongFired = true;
      } else if (!btnLongFired) {
        btnClickCount++;
        btnLastClickAt = now;
      }
    }
    btnPressed = false;
  }

  // long-press fires while still held
  if (btnPressed && !btnLongFired && (now - btnPressStart) >= 800) {
    btnLongFired = true;
    emitJson("{\"type\":\"button\",\"event\":\"long\",\"duration_ms\":" + String(now - btnPressStart) + "}");
  }

  // resolve single vs double click after a quiet window
  if (btnClickCount > 0 && (now - btnLastClickAt) >= 350 && !btnPressed) {
    if (btnClickCount >= 2) {
      emitJson("{\"type\":\"button\",\"event\":\"double\"}");
    } else {
      emitJson("{\"type\":\"button\",\"event\":\"single\"}");
    }
    btnClickCount = 0;
  }

  // ---- serial command RX ----
  while (Serial.available()) {
    static String rxBuf = "";
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      if (rxBuf.length() > 0) {
        rxBuf.trim();
        if (rxBuf.length() > 0) handleCommand(rxBuf);
        rxBuf = "";
      }
    } else if (rxBuf.length() < 256) {
      rxBuf += c;
    }
  }

  // ---- LED animation tick (~every frame; keep light) ----
  static unsigned long lastLed = 0;
  if (now - lastLed >= 20) {
    lastLed = now;
    ledTick();
  }
}

