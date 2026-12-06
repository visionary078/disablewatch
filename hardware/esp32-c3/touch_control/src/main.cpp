#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <esp_system.h>
#include "secrets.h"
#include "TouchGestures.h"

constexpr int TOUCH_PIN = 3;
TouchGestures gestures;
struct Event { char action[16]; bool enabled; bool pressed; uint32_t seq; uint32_t at; };
QueueHandle_t events;
String bootId;
bool stable = false;
uint32_t eventSeq = 0;

void emit(const char *action) {
  Event e = {};
  strlcpy(e.action, action, sizeof(e.action));
  e.enabled = gestures.enabled; e.pressed = stable; e.seq = ++eventSeq; e.at = millis();
  Serial.printf("{\"event\":\"%s\",\"enabled\":%s,\"pressed\":%s,\"seq\":%lu}\n",
    action, gestures.enabled ? "true" : "false", stable ? "true" : "false", (unsigned long)e.seq);
  // Offline gestures are local only. A new state heartbeat reconciles after reconnect.
  // Do not replay a queue of old voice or power commands when the phone comes back.
  if (WiFi.status() != WL_CONNECTED) return;
  if (xQueueSend(events, &e, 0) != pdTRUE) Serial.println("NETWORK_QUEUE_FULL: local gesture still detected");
}

void joinHotspot() {
  int n = WiFi.scanNetworks();
  int found = -1;
  for (int i = 0; i < n; ++i) if (WiFi.SSID(i) == TOUCH_WIFI_SSID) found = i;
  uint8_t bssid[6];
  int channel = 0;
  if (found >= 0) {
    memcpy(bssid, WiFi.BSSID(found), 6);
    channel = WiFi.channel(found);
  }
  WiFi.scanDelete();
  if (!channel) { Serial.println("HOTSPOT_NOT_FOUND"); return; }
  Serial.printf("HOTSPOT_FOUND channel=%d\n", channel);
  WiFi.begin(TOUCH_WIFI_SSID, TOUCH_WIFI_PASSWORD, channel, bssid);
  // Same conservative radio setting used by this repository's C3 range firmware.
  WiFi.setTxPower(WIFI_POWER_15dBm);
}

void networkTask(void *) {
  WiFi.onEvent([](WiFiEvent_t event, WiFiEventInfo_t info) {
    if (event == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) Serial.printf("WIFI_DISCONNECT reason=%u\n", info.wifi_sta_disconnected.reason);
    if (event == ARDUINO_EVENT_WIFI_STA_GOT_IP) Serial.printf("WIFI_CONNECTED local=%s gateway=%s\n", WiFi.localIP().toString().c_str(), WiFi.gatewayIP().toString().c_str());
  });
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.setSleep(true);
  joinHotspot();
  uint32_t lastJoin = millis();
  Event e;
  for (;;) {
    if (WiFi.status() != WL_CONNECTED) {
      while (xQueueReceive(events, &e, 0) == pdTRUE) {}
      if (millis() - lastJoin >= 15000) {
        lastJoin = millis();
        WiFi.disconnect();
        joinHotspot();
        Serial.println("WIFI_CONNECTING");
      }
      vTaskDelay(pdMS_TO_TICKS(100));
      continue;
    }
    if (xQueueReceive(events, &e, pdMS_TO_TICKS(100)) != pdTRUE) continue;
    // Never open the microphone for an old press queued while WiFi was offline.
    if (strcmp(e.action, "voice_start") == 0 && millis() - e.at > 1500) continue;
    String url = "http://" + WiFi.gatewayIP().toString() + ":8788/control";
    String body = "{\"boot_id\":\"" + bootId + "\",\"seq\":" + String(e.seq) +
      ",\"action\":\"" + e.action + "\",\"enabled\":" + (e.enabled ? "true" : "false") +
      ",\"pressed\":" + (e.pressed ? "true" : "false") + ",\"event_age_ms\":" + String(millis() - e.at) + "}";
    HTTPClient http;
    http.setConnectTimeout(700); http.setTimeout(700);
    if (http.begin(url)) {
      http.addHeader("Content-Type", "application/json");
      int code = http.POST(body);
      Serial.printf("PHONE %s HTTP %d\n", e.action, code);
      http.end();
    }
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(TOUCH_PIN, INPUT_PULLDOWN);
  delay(1500); // Keep the touch electrode untouched during calibration.
  bootId = String((uint32_t)esp_random(), HEX) + String((uint32_t)esp_random(), HEX);
  events = xQueueCreate(12, sizeof(Event));
  if (!events) { Serial.println("FATAL: no event queue"); while (true) delay(1000); }
  Serial.println("DISABLEWATCH_TOUCH_V1 READY GPIO3 hold=650ms double=precise/cancel short=work/standby");
  stable = digitalRead(TOUCH_PIN) == HIGH;
  emit("state");
  if (xTaskCreate(networkTask, "phone", 6144, nullptr, 1, nullptr) != pdPASS) Serial.println("NETWORK_TASK_FAILED");
}

void loop() {
  static bool candidate = stable;
  static bool armed = !stable;
  static uint32_t changedAt = millis(), heartbeatAt = 0;
  const uint32_t now = millis();
  const bool raw = digitalRead(TOUCH_PIN) == HIGH;
  if (raw != candidate) { candidate = raw; changedAt = now; }
  if (candidate != stable && now - changedAt >= 40) {
    stable = candidate;
    Serial.println(stable ? "TOUCH_DOWN" : "TOUCH_UP");
    if (armed) { const char *action = gestures.edge(stable, now); if (action) emit(action); }
    else if (!stable) armed = true;
  }
  if (armed) { const char *action = gestures.tick(now); if (action) emit(action); }
  if (now - heartbeatAt >= 2000) {
    heartbeatAt = now;
    Serial.printf("STATUS GPIO3=%d enabled=%d held=%d wifi=%d\n", raw, gestures.enabled, gestures.held, WiFi.status() == WL_CONNECTED);
    emit("state");
  }
  delay(5);
}
