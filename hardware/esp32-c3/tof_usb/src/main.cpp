// USB-only bench firmware. Same GPIO6/7 and sensor API as the existing tof_range.
// No WiFi credentials and no invented ranges. Does not change LPn/mode wiring.
#define DEFAULT_I2C_BUFFER_LEN 64
#include <Arduino.h>
#include <Wire.h>
#include <vl53l8cx.h>

VL53L8CX sensor(&Wire, -1);
bool ranging = false;
uint32_t retryAt = 0, sampleSeq = 0, lastReady = 0;

bool initialize() {
  Wire.beginTransmission(0x29);
  uint8_t ack = Wire.endTransmission();
  Serial.printf("{\"type\":\"tof_status\",\"address\":41,\"i2c_status\":%u}\n", ack);
  if (ack != 0) { Serial.println("I2C_NO_ACK: check 3V3, GND, SDA=6, SCL=7 and module enable/mode"); return false; }
  Serial.println("Loading VL53L8CX firmware...");
  uint8_t status = sensor.init();
  if (status == 0) status = sensor.set_resolution(VL53L8CX_RESOLUTION_4X4);
  if (status == 0) status = sensor.set_ranging_frequency_hz(5);
  if (status == 0) status = sensor.start_ranging();
  if (status != 0) { Serial.printf("ToF init error %u\n", status); return false; }
  Serial.println("DISABLEWATCH_TOF_USB_V1 READY SDA=6 SCL=7 address=0x29");
  lastReady = millis();
  return true;
}

void setup() {
  Serial.begin(115200);
  delay(600);
  Wire.begin(6, 7);
  Wire.setClock(100000);
  sensor.begin();
  ranging = initialize();
  retryAt = millis();
}

void loop() {
  if (!ranging) {
    if (millis() - retryAt >= 5000) { retryAt = millis(); ranging = initialize(); }
    delay(20); return;
  }
  uint8_t ready = 0;
  uint8_t status = sensor.check_data_ready(&ready);
  if (status != 0 || millis() - lastReady > 5000) {
    Serial.printf("ToF init error %u; waiting for data timeout or I2C error\n", status);
    sensor.stop_ranging(); ranging = false; retryAt = millis(); return;
  }
  if (!ready) { delay(10); return; }
  VL53L8CX_ResultsData result;
  if (sensor.get_ranging_data(&result) != 0) { Serial.println("ToF init error: read failed"); return; }
  lastReady = millis();
  int nearest = -1;
  const int center[] = {5, 6, 9, 10};
  for (int zone : center) {
    const int target = zone * VL53L8CX_NB_TARGET_PER_ZONE;
    const int state = result.target_status[target], mm = result.distance_mm[target];
    if (result.nb_target_detected[zone] && (state == 5 || state == 9) && mm > 0 && mm <= 8000)
      if (nearest < 0 || mm < nearest) nearest = mm;
  }
  Serial.printf("{\"type\":\"tof\",\"seq\":%lu,\"valid\":%s,\"mm\":%d,\"zones\":[",
    (unsigned long)++sampleSeq, nearest > 0 ? "true" : "false", nearest);
  for (int zone = 0; zone < 16; ++zone) {
    const int target = zone * VL53L8CX_NB_TARGET_PER_ZONE;
    Serial.printf("%s{\"mm\":%d,\"status\":%u,\"targets\":%u}", zone ? "," : "",
      result.distance_mm[target], result.target_status[target], result.nb_target_detected[zone]);
  }
  Serial.println("]}");
}
