#include <WiFi.h>
#include <WiFiUdp.h>
#include <esp_wifi.h>
#include "secrets.h"

const char* ssid = WIFI_SSID;
const char* password = WIFI_PASSWORD;

WiFiUDP udp;
const unsigned int udpPort = 5005;

// Predvolená IP telefónu na hotspote Betlehem
IPAddress targetPhoneIP(192, 168, 43, 209);

const int SENSOR_PIN = 5;  // OUT z optočlena (pull-up, pri zopnutí 230V stiahne na GND = LOW)
const int LED_PIN = 8;     // Vstavaná modrá LED na SuperMini (active LOW)

int lastState = -1;
unsigned long lastSendTime = 0;
bool wifiConnected = false;

void WiFiEvent(WiFiEvent_t event, WiFiEventInfo_t info) {
  switch (event) {
    case ARDUINO_EVENT_WIFI_STA_GOT_IP:
      Serial.print("✅ [WiFi] ÚSPEŠNE PRIPOJENÉ! IP: ");
      Serial.println(WiFi.localIP());
      Serial.print("🎯 [WiFi] Cieľový telefón: ");
      Serial.println(targetPhoneIP);
      wifiConnected = true;
      udp.begin(udpPort);
      // Okamžitý lifecheck paket po pripojení na WiFi
      sendMotionPacket(digitalRead(SENSOR_PIN) == LOW);
      break;
    case ARDUINO_EVENT_WIFI_STA_DISCONNECTED:
      Serial.printf("⚠️ [WiFi] Odpojené od AP (Dôvod kód: %d)\n", info.wifi_sta_disconnected.reason);
      wifiConnected = false;
      break;
    default:
      break;
  }
}

void sendMotionPacket(bool motion) {
  if (!wifiConnected) return;

  const char* msg = motion ? "MOTION:ON" : "MOTION:OFF";

  // 1. Subnet Broadcast (napr. 192.168.43.255)
  udp.beginPacket(WiFi.broadcastIP(), udpPort);
  udp.print(msg);
  udp.endPacket();

  // 2. Globálny Broadcast (255.255.255.255)
  udp.beginPacket(IPAddress(255, 255, 255, 255), udpPort);
  udp.print(msg);
  udp.endPacket();

  // 3. Unicast na bránu siete (samotný telefón, ak vysiela hotspot)
  udp.beginPacket(WiFi.gatewayIP(), udpPort);
  udp.print(msg);
  udp.endPacket();

  // 4. Unicast na dynamicky zistenú IP telefónu (z PING paketu)
  if (targetPhoneIP != WiFi.gatewayIP() && targetPhoneIP != IPAddress(0, 0, 0, 0)) {
    udp.beginPacket(targetPhoneIP, udpPort);
    udp.print(msg);
    udp.endPacket();
  }

  if (motion) {
    digitalWrite(LED_PIN, LOW); // Rozsvietiť modrú LED (active LOW)
    Serial.printf("📡 [ESP32] DETEKOVANÝ POHYB -> Odoslané '%s' (Broadcast + GW %s)\n", msg, WiFi.gatewayIP().toString().c_str());
  } else {
    digitalWrite(LED_PIN, HIGH); // Zhasnúť LED
    Serial.printf("📡 [ESP32] KĽUD (ŽIADEN POHYB) -> Odoslané '%s' (Broadcast + GW %s)\n", msg, WiFi.gatewayIP().toString().c_str());
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(SENSOR_PIN, INPUT_PULLUP);
  gpio_pullup_en((gpio_num_t)SENSOR_PIN);
  gpio_pulldown_dis((gpio_num_t)SENSOR_PIN);

  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, HIGH); // Zhasnutá LED na začiatku

  delay(1000);
  Serial.println("\n==================================");
  Serial.println("🎄 Betlehem ESP32-C3 Motion Sensor");
  Serial.println("==================================");

  WiFi.onEvent(WiFiEvent);
  WiFi.mode(WIFI_STA);
  WiFi.setTxPower(WIFI_POWER_8_5dBm);
  WiFi.setAutoReconnect(true);

  Serial.printf("Pripájam k WiFi '%s' s TX power 8.5dBm...\n", ssid);
  WiFi.begin(ssid, password);
}

void loop() {
  // Optočlen spína na GND pri detekcii 230V (LOW = pohyb)
  bool isMotion = (digitalRead(SENSOR_PIN) == LOW);

  // Kontrola prichádzajúcich UDP paketov (napr. PING z telefónu)
  int packetSize = udp.parsePacket();
  if (packetSize > 0) {
    char packetBuffer[64];
    int len = udp.read(packetBuffer, sizeof(packetBuffer) - 1);
    if (len > 0) packetBuffer[len] = 0;
    IPAddress sender = udp.remoteIP();
    targetPhoneIP = sender;
    sendMotionPacket(isMotion);
  }

  // Odoslanie pri zmene stavu
  if (isMotion != lastState) {
    lastState = isMotion;
    sendMotionPacket(isMotion);
  }

  // Pravidelný Lifecheck / Heartbeat každé 4s
  if (millis() - lastSendTime > 4000) {
    lastSendTime = millis();
    sendMotionPacket(isMotion);
  }

  delay(50);
}
