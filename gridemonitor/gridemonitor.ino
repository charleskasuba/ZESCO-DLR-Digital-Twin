#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <PZEM004Tv30.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <DHT.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <TinyGPSPlus.h>

// ---------------------------------------------------------------------------
// Wi-Fi & Backend Configuration
// ---------------------------------------------------------------------------
const char* WIFI_SSID  = "Redmi Note 9";
const char* WIFI_PASS  = "11111111";
const char* SERVER_URL = "https://zesco-dlr-digital-twin.onrender.com";

// ---------------------------------------------------------------------------
// Pin Definitions
// ---------------------------------------------------------------------------
const int PZEM_RX_PIN = 32; // ESP32 RX -> PZEM TX
const int PZEM_TX_PIN = 33; // ESP32 TX -> PZEM RX

const int SDA_PIN = 21;
const int SCL_PIN = 22;

const int DHT_PIN = 4;
#define DHT_TYPE DHT22

const int DS18B20_PIN = 18;

const int TRIG1_PIN = 13; // Conductor 1 Ultrasonic TRIG
const int ECHO1_PIN = 34; // Conductor 1 Ultrasonic ECHO (input-only)

const int TRIG2_PIN = 14; // Conductor 2 Ultrasonic TRIG
const int ECHO2_PIN = 35; // Conductor 2 Ultrasonic ECHO (input-only)

const int RELAY_PIN = 27;
#define RELAY_ON  LOW
#define RELAY_OFF HIGH

// GPS module (e.g. NEO-6M / NEO-8M) on UART1
const int GPS_RX_PIN = 16; // ESP32 RX <- GPS TX
const int GPS_TX_PIN = 17; // ESP32 TX -> GPS RX (often unused)
const unsigned long GPS_BAUD = 9600;

// ---------------------------------------------------------------------------
// Prototype Geometry & Threshold Constants (0.40 m Poles)
// ---------------------------------------------------------------------------
const float POLE_HEIGHT_M = 0.40f; // 0.40 m prototype pole height

// Per-conductor sag and ground clearance thresholds (meters)
const float SAG_WARN_M       = 0.08f; // > 0.08 m -> WARN
const float SAG_CRIT_M       = 0.14f; // > 0.14 m -> CRIT
const float CLEARANCE_WARN_M = 0.32f; // < 0.32 m -> WARN
const float CLEARANCE_CRIT_M = 0.26f; // < 0.26 m -> CRIT

// Overcurrent protection thresholds (Amperes)
const float OVERCURRENT_TRIP_A  = 15.0f;
const float OVERCURRENT_RESET_A = 12.0f;

// Prototype rating bands (keep in sync with prototype_limits.py)
const float STATIC_LIMIT_A  = 12.0f; // fixed prototype static rating
const float CURRENT_WARN_A  = 10.0f; // start of current warning band
const float TEMP_WARN_C     = 50.0f; // conductor warming
const float TEMP_PREALARM_C = 65.0f; // high-temp pre-alarm
const float TEMP_MAX_C      = 75.0f; // hard conductor trip limit

// Detected voltage band (V)
const float DETECTED_V_MIN = 229.0f;
const float DETECTED_V_MAX = 230.0f;

enum ConductorLevel {
  LVL_UNKNOWN = 0,
  LVL_OK      = 1,
  LVL_WARN    = 2,
  LVL_CRIT    = 3
};

// ---------------------------------------------------------------------------
// Hardware & State Objects
// ---------------------------------------------------------------------------
LiquidCrystal_I2C lcd(0x27, 20, 4);
DHT dht(DHT_PIN, DHT_TYPE);
OneWire oneWire(DS18B20_PIN);
DallasTemperature ds18b20(&oneWire);
PZEM004Tv30 pzem(Serial2, PZEM_RX_PIN, PZEM_TX_PIN);
TinyGPSPlus gps;
HardwareSerial gpsSerial(1);

// Electrical (PZEM)
float line_voltage_V  = NAN;
float line_current_A  = NAN;
float line_power_W    = NAN;
float line_energy_kWh = NAN;
float line_pf         = NAN;

// Environment & Conductor
float ambient_temp_C   = NAN;
float humidity_pct     = NAN;
float conductor_temp_C = NAN;

// Conductor 1 & Conductor 2 Ultrasonic Metrics
float dist1_m      = NAN;
float sag1_m       = NAN;
float clearance1_m = NAN;
ConductorLevel cond1Level = LVL_UNKNOWN;

float dist2_m      = NAN;
float sag2_m       = NAN;
float clearance2_m = NAN;
ConductorLevel cond2Level = LVL_UNKNOWN;

// Worst-case summary across both conductors
float sag_m       = NAN;
float clearance_m = NAN;

// Protection & Telemetry Tracking
bool overcurrentTripped = false;
bool clearanceCritical  = false;
bool tempCritical       = false;
bool relayTripped       = false;

unsigned long lastSampleTime    = 0;
unsigned long lastWiFiCheck     = 0;
unsigned long lastDisplaySwitch = 0;

const unsigned long SAMPLE_INTERVAL = 5000;
const unsigned long WIFI_INTERVAL   = 15000;
const unsigned long LCD_INTERVAL    = 4000;

int displayPage = 0;
int sendCount   = 0;
int failCount   = 0;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
float conditionDetectedVoltage(float rawV) {
  if (isnan(rawV) || rawV <= 0.0f) {
    return 0.0f;
  }
  float norm = (rawV - 180.0f) / (250.0f - 180.0f);
  if (norm < 0.0f) norm = 0.0f;
  if (norm > 1.0f) norm = 1.0f;

  float scaledV = DETECTED_V_MIN + norm * (DETECTED_V_MAX - DETECTED_V_MIN);
  if (scaledV < DETECTED_V_MIN) scaledV = DETECTED_V_MIN;
  if (scaledV > DETECTED_V_MAX) scaledV = DETECTED_V_MAX;
  return scaledV;
}

float readUltrasonicMeters(int trigPin, int echoPin, float tempC) {
  if (isnan(tempC)) {
    return NAN;
  }

  digitalWrite(trigPin, LOW);
  delayMicroseconds(3);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);

  long duration_us = pulseIn(echoPin, HIGH, 30000);
  if (duration_us <= 0) {
    return NAN;
  }

  float speed_m_per_s = 331.3f + (0.606f * tempC);
  return ((duration_us * 1e-6f) * speed_m_per_s) * 0.5f;
}

void computeConductorGeometry(float distM, float& sagOut, float& clrOut, ConductorLevel& lvlOut) {
  if (isnan(distM) || distM <= 0.0f) {
    sagOut = NAN;
    clrOut = NAN;
    lvlOut = LVL_UNKNOWN;
    return;
  }

  // Upward-facing ground sensor on 0.40 m pole:
  // Clearance = measured height above ground; Sag = droop below 0.40 m pole height.
  // (If mounted at 0.40 m looking down at conductor, set sagOut = distM and clrOut = max(0.0f, POLE_HEIGHT_M - sagOut).)
  clrOut = distM;
  sagOut = max(0.0f, POLE_HEIGHT_M - clrOut);

  if (sagOut > SAG_CRIT_M || clrOut < CLEARANCE_CRIT_M) {
    lvlOut = LVL_CRIT;
  } else if (sagOut > SAG_WARN_M || clrOut < CLEARANCE_WARN_M) {
    lvlOut = LVL_WARN;
  } else {
    lvlOut = LVL_OK;
  }
}

const char* levelShortStr(ConductorLevel lvl) {
  switch (lvl) {
    case LVL_OK:   return "OK  ";
    case LVL_WARN: return "WARN";
    case LVL_CRIT: return "CRIT";
    default:       return "ERR ";
  }
}

const char* levelJsonStr(ConductorLevel lvl) {
  switch (lvl) {
    case LVL_OK:   return "NORMAL";
    case LVL_WARN: return "WARNING";
    case LVL_CRIT: return "CRITICAL";
    default:       return "UNKNOWN";
  }
}

String jsonNumberOrNull(float val, int decimals) {
  if (isnan(val) || isinf(val)) {
    return "null";
  }
  return String(val, decimals);
}

void updateRelayOutput() {
  relayTripped = overcurrentTripped || clearanceCritical || tempCritical;
  digitalWrite(RELAY_PIN, relayTripped ? RELAY_OFF : RELAY_ON);
}

// ---------------------------------------------------------------------------
// Read All Sensors Directly
// ---------------------------------------------------------------------------
void readAllSensors() {
  // 1. PZEM Electrical Parameters
  float v  = pzem.voltage();
  float i  = pzem.current();
  float p  = pzem.power();
  float e  = pzem.energy();
  float pf = pzem.pf();

  if (!isnan(v)) {
    line_voltage_V  = (v > 0.0f) ? conditionDetectedVoltage(v) : 0.0f;
    line_current_A  = (!isnan(i) && i >= 0.0f)   ? i  : NAN;
    line_energy_kWh = (!isnan(e) && e >= 0.0f)   ? e  : NAN;
    line_pf         = (!isnan(pf) && pf >= 0.0f) ? pf : NAN;

    if (line_voltage_V == 0.0f) {
      line_power_W = 0.0f;
    } else if (!isnan(line_current_A) && !isnan(line_pf)) {
      line_power_W = line_voltage_V * line_current_A * line_pf;
    } else {
      line_power_W = (!isnan(p) && p >= 0.0f) ? p : NAN;
    }
  } else {
    line_voltage_V  = NAN;
    line_current_A  = NAN;
    line_power_W    = NAN;
    line_energy_kWh = NAN;
    line_pf         = NAN;
  }

  // 2. DHT22 Ambient Temperature & Humidity
  float h = dht.readHumidity();
  float t = dht.readTemperature();
  humidity_pct   = (!isnan(h)) ? h : NAN;
  ambient_temp_C = (!isnan(t)) ? t : NAN;

  // 3. DS18B20 Probe Temperature on Conductor
  ds18b20.requestTemperatures();
  float probeTemp = ds18b20.getTempCByIndex(0);
  if (probeTemp != DEVICE_DISCONNECTED_C && probeTemp > -55.0f && probeTemp < 125.0f) {
    conductor_temp_C = probeTemp;
  } else {
    conductor_temp_C = NAN;
    Serial.println("[WARN] DS18B20 disconnected or invalid reading");
  }

  // 4. Conductor 1 & Conductor 2 Ultrasonic Sag and Ground Clearance
  float soundTemp = (!isnan(ambient_temp_C)) ? ambient_temp_C : conductor_temp_C;

  float d1 = readUltrasonicMeters(TRIG1_PIN, ECHO1_PIN, soundTemp);
  dist1_m = (!isnan(d1) && d1 > 0.0f) ? d1 : NAN;
  computeConductorGeometry(dist1_m, sag1_m, clearance1_m, cond1Level);

  delay(30); // Prevent acoustic crosstalk between Conductor 1 and Conductor 2

  float d2 = readUltrasonicMeters(TRIG2_PIN, ECHO2_PIN, soundTemp);
  dist2_m = (!isnan(d2) && d2 > 0.0f) ? d2 : NAN;
  computeConductorGeometry(dist2_m, sag2_m, clearance2_m, cond2Level);

  // Worst-case sag (max) and clearance (min) across active conductors
  if (!isnan(sag1_m) && !isnan(sag2_m)) sag_m = max(sag1_m, sag2_m);
  else if (!isnan(sag1_m)) sag_m = sag1_m;
  else if (!isnan(sag2_m)) sag_m = sag2_m;
  else sag_m = NAN;

  if (!isnan(clearance1_m) && !isnan(clearance2_m)) clearance_m = min(clearance1_m, clearance2_m);
  else if (!isnan(clearance1_m)) clearance_m = clearance1_m;
  else if (!isnan(clearance2_m)) clearance_m = clearance2_m;
  else clearance_m = NAN;

  clearanceCritical = (cond1Level == LVL_CRIT) || (cond2Level == LVL_CRIT);

  // 5. Overcurrent Protection with Hysteresis
  if (!isnan(line_current_A)) {
    if (!overcurrentTripped && line_current_A >= OVERCURRENT_TRIP_A) {
      overcurrentTripped = true;
      Serial.printf("[TRIP] Overcurrent %.2fA >= %.2fA\n", line_current_A, OVERCURRENT_TRIP_A);
    } else if (overcurrentTripped && line_current_A <= OVERCURRENT_RESET_A) {
      overcurrentTripped = false;
      Serial.printf("[SAFE] Current %.2fA <= %.2fA\n", line_current_A, OVERCURRENT_RESET_A);
    }
  }

  // 6. Conductor thermal protection (75 degC hard limit, 65 degC pre-alarm)
  tempCritical = (!isnan(conductor_temp_C) && conductor_temp_C >= TEMP_MAX_C);
  if (tempCritical) {
    Serial.printf("[TRIP] Conductor %.1fC >= %.1fC\n", conductor_temp_C, TEMP_MAX_C);
  } else if (!isnan(conductor_temp_C) && conductor_temp_C >= TEMP_PREALARM_C) {
    Serial.printf("[WARN] Conductor hot: %.1fC (pre-alarm %.1fC)\n",
                  conductor_temp_C, TEMP_PREALARM_C);
  } else if (!isnan(conductor_temp_C) && conductor_temp_C >= TEMP_WARN_C) {
    Serial.printf("[WARN] Conductor warming: %.1fC\n", conductor_temp_C);
  }

  updateRelayOutput();
}

// ---------------------------------------------------------------------------
// Send Telemetry to Flask Backend (POST /api/telemetry)
// ---------------------------------------------------------------------------
void sendTelemetryToServer() {
  if (WiFi.status() != WL_CONNECTED) {
    failCount++;
    Serial.println("[WARN] Wi-Fi not connected; skipping POST");
    return;
  }

  WiFiClientSecure client;
  client.setInsecure();

  HTTPClient http;
  String endpoint = String(SERVER_URL) + "/api/telemetry";
  http.begin(client, endpoint);
  http.addHeader("Content-Type", "application/json");
  http.setTimeout(8000);

  bool gpsFix = gps.location.isValid();

  String payload = "{";
  payload += "\"pole_height_m\":"      + String(POLE_HEIGHT_M, 2)             + ",";
  payload += "\"gps_lat\":"            + (gpsFix ? String(gps.location.lat(), 6) : "null") + ",";
  payload += "\"gps_lon\":"            + (gpsFix ? String(gps.location.lng(), 6) : "null") + ",";
  payload += "\"gps_sats\":"           + String(gps.satellites.isValid() ? gps.satellites.value() : 0) + ",";
  payload += "\"gps_valid\":"          + String(gpsFix ? "true" : "false") + ",";
  payload += "\"conductor_temp\":"     + jsonNumberOrNull(conductor_temp_C, 2)  + ",";
  payload += "\"ambient_temp\":"       + jsonNumberOrNull(ambient_temp_C, 2)    + ",";
  payload += "\"humidity\":"           + jsonNumberOrNull(humidity_pct, 1)      + ",";
  payload += "\"current_load\":"       + jsonNumberOrNull(line_current_A, 3)    + ",";
  payload += "\"voltage_v\":"          + jsonNumberOrNull(line_voltage_V, 2)    + ",";
  payload += "\"power_w\":"            + jsonNumberOrNull(line_power_W, 2)      + ",";
  payload += "\"energy_kwh\":"         + jsonNumberOrNull(line_energy_kWh, 4)   + ",";
  payload += "\"pf\":"                 + jsonNumberOrNull(line_pf, 2)           + ",";
  payload += "\"sag1_m\":"             + jsonNumberOrNull(sag1_m, 3)            + ",";
  payload += "\"clearance1_m\":"       + jsonNumberOrNull(clearance1_m, 3)      + ",";
  payload += "\"cond1_status\":\""     + String(levelJsonStr(cond1Level))     + "\",";
  payload += "\"sag2_m\":"             + jsonNumberOrNull(sag2_m, 3)            + ",";
  payload += "\"clearance2_m\":"       + jsonNumberOrNull(clearance2_m, 3)      + ",";
  payload += "\"cond2_status\":\""     + String(levelJsonStr(cond2Level))     + "\",";
  payload += "\"sag_m\":"              + jsonNumberOrNull(sag_m, 3)             + ",";
  payload += "\"clearance_m\":"        + jsonNumberOrNull(clearance_m, 3)       + ",";
  payload += "\"clearance_critical\":" + String(clearanceCritical ? "true" : "false") + ",";
  payload += "\"relay_tripped\":"      + String(relayTripped ? "true" : "false");
  payload += "}";

  int httpCode = http.POST(payload);
  sendCount++;

  if (httpCode > 0) {
    failCount = 0;
    Serial.printf("[OK #%d] POST %d | V:%.2fV I:%.2fA | C1 S:%.2fm Clr:%.2fm (%s) | C2 S:%.2fm Clr:%.2fm (%s)\n",
                  sendCount, httpCode, line_voltage_V, line_current_A,
                  sag1_m, clearance1_m, levelJsonStr(cond1Level),
                  sag2_m, clearance2_m, levelJsonStr(cond2Level));
  } else {
    failCount++;
    Serial.printf("[FAIL #%d] HTTP %d: %s\n",
                  sendCount, httpCode, http.errorToString(httpCode).c_str());
  }

  http.end();
}

// ---------------------------------------------------------------------------
// Update 20x4 I2C LCD Display
// ---------------------------------------------------------------------------
void updateLCDScreen() {
  char buf[21];
  lcd.clear();

  switch (displayPage) {
    case 0: // Conductor 1 Sag & Ground Clearance
      lcd.setCursor(0, 0);
      snprintf(buf, sizeof(buf), "== COND 1 [%s] ==", levelShortStr(cond1Level));
      lcd.print(buf);
      if (isnan(sag1_m)) snprintf(buf, sizeof(buf), "Sag1 :    ERR       ");
      else snprintf(buf, sizeof(buf), "Sag1 : %6.3f m     ", sag1_m);
      lcd.setCursor(0, 1); lcd.print(buf);

      if (isnan(clearance1_m)) snprintf(buf, sizeof(buf), "Clr1 :    ERR       ");
      else snprintf(buf, sizeof(buf), "Clr1 : %6.3f m     ", clearance1_m);
      lcd.setCursor(0, 2); lcd.print(buf);

      snprintf(buf, sizeof(buf), "Pole : %6.2f m     ", POLE_HEIGHT_M);
      lcd.setCursor(0, 3); lcd.print(buf);
      break;

    case 1: // Conductor 2 Sag & Ground Clearance
      lcd.setCursor(0, 0);
      snprintf(buf, sizeof(buf), "== COND 2 [%s] ==", levelShortStr(cond2Level));
      lcd.print(buf);
      if (isnan(sag2_m)) snprintf(buf, sizeof(buf), "Sag2 :    ERR       ");
      else snprintf(buf, sizeof(buf), "Sag2 : %6.3f m     ", sag2_m);
      lcd.setCursor(0, 1); lcd.print(buf);

      if (isnan(clearance2_m)) snprintf(buf, sizeof(buf), "Clr2 :    ERR       ");
      else snprintf(buf, sizeof(buf), "Clr2 : %6.3f m     ", clearance2_m);
      lcd.setCursor(0, 2); lcd.print(buf);

      snprintf(buf, sizeof(buf), "Pole : %6.2f m     ", POLE_HEIGHT_M);
      lcd.setCursor(0, 3); lcd.print(buf);
      break;

    case 2: // Electrical (PZEM)
      lcd.setCursor(0, 0);
      lcd.print("== LINE ELECTRICAL ==");
      if (isnan(line_voltage_V) || isnan(line_current_A)) {
        snprintf(buf, sizeof(buf), "V:  ERR   I:  ERR  ");
      } else {
        snprintf(buf, sizeof(buf), "V:%6.1fV I:%6.2fA", line_voltage_V, line_current_A);
      }
      lcd.setCursor(0, 1); lcd.print(buf);

      if (isnan(line_power_W) || isnan(line_pf)) {
        snprintf(buf, sizeof(buf), "P:  ERR   PF: ERR  ");
      } else {
        snprintf(buf, sizeof(buf), "P:%6.1fW PF:%4.2f", line_power_W, line_pf);
      }
      lcd.setCursor(0, 2); lcd.print(buf);

      if (isnan(line_energy_kWh)) {
        snprintf(buf, sizeof(buf), "E:  ERR   RLY:%s", relayTripped ? "TRIP" : "OK  ");
      } else {
        snprintf(buf, sizeof(buf), "E:%7.3fkWh RLY:%s", line_energy_kWh, relayTripped ? "TRIP" : "OK  ");
      }
      lcd.setCursor(0, 3); lcd.print(buf);
      break;

    case 3: // Thermal, Environment & Link Status
      lcd.setCursor(0, 0);
      lcd.print("=== THERMAL & LINK ==");
      if (isnan(conductor_temp_C)) snprintf(buf, sizeof(buf), "Wire :    ERR       ");
      else snprintf(buf, sizeof(buf), "Wire : %6.1f C     ", conductor_temp_C);
      lcd.setCursor(0, 1); lcd.print(buf);

      if (isnan(ambient_temp_C) || isnan(humidity_pct)) {
        snprintf(buf, sizeof(buf), "Amb: ERR  Hum: ERR ");
      } else {
        snprintf(buf, sizeof(buf), "Amb:%5.1fC Hum:%4.0f%%", ambient_temp_C, humidity_pct);
      }
      lcd.setCursor(0, 2); lcd.print(buf);

      snprintf(buf, sizeof(buf), "%s S:%d F:%d",
               WiFi.status() == WL_CONNECTED ? "WiFi:OK" : "WiFi:--", sendCount, failCount);
      lcd.setCursor(0, 3); lcd.print(buf);
      break;
  }

  displayPage = (displayPage + 1) % 4;
}

// ---------------------------------------------------------------------------
// Setup
// ---------------------------------------------------------------------------
void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\n=== ZESCO DLR DUAL-CONDUCTOR PROTOTYPE (0.40m) ===");

  pinMode(DHT_PIN, INPUT_PULLUP);
  pinMode(DS18B20_PIN, INPUT_PULLUP);

  pinMode(RELAY_PIN, OUTPUT);
  overcurrentTripped = false;
  clearanceCritical  = false;
  updateRelayOutput();

  pinMode(TRIG1_PIN, OUTPUT);
  pinMode(ECHO1_PIN, INPUT);
  pinMode(TRIG2_PIN, OUTPUT);
  pinMode(ECHO2_PIN, INPUT);
  digitalWrite(TRIG1_PIN, LOW);
  digitalWrite(TRIG2_PIN, LOW);

  Wire.begin(SDA_PIN, SCL_PIN);
  lcd.init();
  lcd.backlight();
  lcd.clear();
  lcd.setCursor(0, 0);
  lcd.print("ZESCO DLR 0.40m Rig");
  lcd.setCursor(0, 1);
  lcd.print("C1(13/34) C2(14/35)");

  dht.begin();
  ds18b20.begin();
  ds18b20.setResolution(12);

  gpsSerial.begin(GPS_BAUD, SERIAL_8N1, GPS_RX_PIN, GPS_TX_PIN);

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  int attempts = 0;
  while (WiFi.status() != WL_CONNECTED && attempts < 20) {
    delay(500);
    Serial.print(".");
    attempts++;
  }

  lcd.clear();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("\n[OK] Wi-Fi connected. IP: %s\n", WiFi.localIP().toString().c_str());
    lcd.setCursor(0, 0); lcd.print("WiFi Connected!");
    lcd.setCursor(0, 1); lcd.print(WiFi.localIP().toString().c_str());
  } else {
    Serial.println("\n[WARN] Wi-Fi not connected yet.");
    lcd.setCursor(0, 0); lcd.print("WiFi Pending...");
    lcd.setCursor(0, 1); lcd.print("No WiFi link");
  }
  delay(1500);

  readAllSensors();
  sendTelemetryToServer();
  updateLCDScreen();
  lastSampleTime = millis();
  lastDisplaySwitch = millis();
}

// ---------------------------------------------------------------------------
// Main Loop
// ---------------------------------------------------------------------------
void loop() {
  unsigned long now = millis();

  // Keep the GPS parser fed every loop so a fix is ready when we sample.
  while (gpsSerial.available() > 0) {
    gps.encode(gpsSerial.read());
  }

  if (now - lastWiFiCheck >= WIFI_INTERVAL) {
    lastWiFiCheck = now;
    if (WiFi.status() != WL_CONNECTED) {
      WiFi.reconnect();
    }
  }

  if (now - lastSampleTime >= SAMPLE_INTERVAL) {
    lastSampleTime = now;
    readAllSensors();
    sendTelemetryToServer();
  }

  if (now - lastDisplaySwitch >= LCD_INTERVAL) {
    lastDisplaySwitch = now;
    updateLCDScreen();
  }
}