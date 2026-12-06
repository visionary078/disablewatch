/*
 * C3 Super Mini + VL53L8CX breakout + 3.3 V digital touch module.
 * SDA=6, SCL=7, touch OUT=3. Confirm module silk labels before wiring.
 * Arduino: ESP32C3 Dev Module, USB CDC On Boot enabled.
 * Install STM32duino VL53L8CX library (and its dependencies).
 * Touch defaults: active HIGH, momentary output. Change TOUCH_ACTIVE if needed.
 * USB programming: DISCONNECT external 5 V first. No battery on 3V3/5V directly.
 */
#define DEFAULT_I2C_BUFFER_LEN 64
#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <vl53l8cx.h>
#include <esp_system.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <initializer_list>

static const char *WIFI_SSID = "填手机热点名称";
static const char *WIFI_PASS = "填热点密码";
// Check the phone's actual hotspot address; it is not fixed on every Android device.
static const char *HUB_URL = "http://192.168.43.1:8788";
static const int SDA_PIN = 6, SCL_PIN = 7, TOUCH_PIN = 3;
static const int TOUCH_ACTIVE = HIGH;
static portMUX_TYPE stateMux = portMUX_INITIALIZER_UNLOCKED;
static uint32_t touchSeq = 0, presses = 0, lastPressAt = 0;
static bool pressed = false;
static int latestMm = -1;
static uint32_t rangeSeq = 0, rangeAt = 0;
static String bootId;

void touchTask(void *) {
  pinMode(TOUCH_PIN, INPUT_PULLDOWN);
  // Let the capacitive module calibrate with the electrode untouched.
  vTaskDelay(pdMS_TO_TICKS(1000));
  bool candidate = digitalRead(TOUCH_PIN) == TOUCH_ACTIVE;
  bool stable = candidate;
  uint32_t changedAt = millis();
  portENTER_CRITICAL(&stateMux);
  pressed = stable; // Startup level is a baseline, never a voice command.
  portEXIT_CRITICAL(&stateMux);
  for (;;) {
    const uint32_t now = millis();
    const bool value = digitalRead(TOUCH_PIN) == TOUCH_ACTIVE;
    if (value != candidate) { candidate = value; changedAt = now; }
    if (candidate != stable && now - changedAt >= 40) {
      stable = candidate;
      portENTER_CRITICAL(&stateMux);
      pressed = stable;
      ++touchSeq;
      if (stable) { ++presses; lastPressAt = now; }
      portEXIT_CRITICAL(&stateMux);
    }
    vTaskDelay(pdMS_TO_TICKS(10));
  }
}

void rangeTask(void *) {
  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(100000); // Conservative first bring-up speed, keep wires short.
  VL53L8CX sensor(&Wire, -1); // LPn supplied by the verified breakout circuit.
  sensor.begin();
  for (;;) {
    Serial.println("Loading VL53L8CX firmware...");
    uint8_t status = sensor.init();
    if (status == 0) status = sensor.set_resolution(VL53L8CX_RESOLUTION_4X4);
    if (status == 0) status = sensor.set_ranging_frequency_hz(5);
    if (status == 0) status = sensor.start_ranging();
    if (status != 0) {
      Serial.printf("ToF init error %u; touch/network remain available\n", status);
      vTaskDelay(pdMS_TO_TICKS(15000));
      continue;
    }
    for (;;) {
      uint8_t ready = 0;
      status = sensor.check_data_ready(&ready);
      if (status != 0) break;
      if (ready) {
        VL53L8CX_ResultsData result;
        if (sensor.get_ranging_data(&result) != 0) break;
        int nearest = -1;
        for (int zone : {5, 6, 9, 10}) {
          int target = zone * VL53L8CX_NB_TARGET_PER_ZONE;
          int mm = result.distance_mm[target];
          int state = result.target_status[target];
          if (result.nb_target_detected[zone] > 0 && (state == 5 || state == 9) && mm > 0 && mm <= 8000) {
            if (nearest < 0 || mm < nearest) nearest = mm;
          }
        }
        portENTER_CRITICAL(&stateMux);
        latestMm = nearest;
        rangeAt = millis();
        ++rangeSeq;
        portEXIT_CRITICAL(&stateMux);
      }
      vTaskDelay(pdMS_TO_TICKS(20));
    }
    sensor.stop_ranging();
    vTaskDelay(pdMS_TO_TICKS(1000));
  }
}

bool postJson(const char *path, const String &body) {
  HTTPClient http;
  http.setConnectTimeout(800);
  http.setTimeout(800);
  if (!http.begin(String(HUB_URL) + path)) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body);
  http.end();
  Serial.printf("%s -> %d\n", path, code);
  return code >= 200 && code < 300;
}

void setup() {
  Serial.begin(115200);
  bootId = String((uint32_t)esp_random(), HEX) + String((uint32_t)esp_random(), HEX);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  if (xTaskCreate(touchTask, "touch", 2048, nullptr, 2, nullptr) != pdPASS) Serial.println("Touch task failed");
  if (xTaskCreate(rangeTask, "range", 8192, nullptr, 1, nullptr) != pdPASS) Serial.println("ToF task failed");
}

void loop() {
  static uint32_t lastJoin = 0, lastButtonPost = 0, sentTouch = UINT32_MAX;
  static uint32_t lastTofPost = 0, sentRange = 0;
  uint32_t now = millis();
  if (WiFi.status() != WL_CONNECTED) {
    if (now - lastJoin >= 10000) {
      lastJoin = now;
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASS);
      Serial.println("Connecting to hotspot...");
    }
    delay(20);
    return;
  }
  uint32_t seq, count, pressAt, readingSeq, readingAt;
  bool down;
  int mm;
  portENTER_CRITICAL(&stateMux);
  seq = touchSeq; count = presses; down = pressed; pressAt = lastPressAt;
  readingSeq = rangeSeq; readingAt = rangeAt; mm = latestMm;
  portEXIT_CRITICAL(&stateMux);
  if ((seq != sentTouch && now - lastButtonPost >= 80) || now - lastButtonPost >= 800) {
    lastButtonPost = now;
    String body = "{\"boot_id\":\"" + bootId + "\",\"seq\":" + String(seq) +
      ",\"pressed\":" + (down ? "true" : "false") + ",\"presses\":" + String(count) +
      ",\"event_age_ms\":" + String(count ? now - pressAt : 0) + "}";
    if (postJson("/button", body)) sentTouch = seq;
  }
  // Send each real reading at most once. Never refresh an old measurement's age.
  now = millis();
  if (readingSeq != sentRange && now - lastTofPost >= 500 && now - readingAt <= 1000 && mm > 0) {
    lastTofPost = now;
    if (postJson("/tof", "{\"mm\":" + String(mm) + "}")) sentRange = readingSeq;
  }
  delay(10);
}
