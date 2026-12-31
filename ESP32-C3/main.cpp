#include <Arduino.h>
#include <WiFi.h>
#include "esp_wifi.h"

const char* BEACON_SSID = "RF_TEST_C3";
const char* BEACON_PASS = "12345678";
const int WIFI_CHANNEL = 6;
// 0.25 dBm steps; 44 = ~11 dBm (40 = 10 dBm if you prefer an even number)
const int8_t TX_POWER_QUARTER_DBM = 44;

void setup() {
  Serial.begin(115200);
  delay(1000);

  WiFi.mode(WIFI_AP);
  WiFi.softAP(BEACON_SSID, BEACON_PASS, WIFI_CHANNEL, false, 4);
  esp_wifi_set_max_tx_power(TX_POWER_QUARTER_DBM);

  Serial.print("Beacon active: ");
  Serial.print(BEACON_SSID);
  Serial.print(" ch=");
  Serial.print(WIFI_CHANNEL);
  Serial.print(" IP=");
  Serial.println(WiFi.softAPIP());
}

void loop() {
  static uint32_t tick = 0;
  Serial.print("alive tick=");
  Serial.print(tick++);
  Serial.print(" ap_sta=");
  Serial.println(WiFi.softAPgetStationNum());
  delay(2000);
}