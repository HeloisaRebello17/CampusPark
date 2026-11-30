// esp32_cancela.ino
// Prototipo da cancela do CampusPark (ADR-007).
//
// O ESP32 se conecta ao Wi-Fi e a um broker MQTT na nuvem (HiveMQ Cloud, com TLS). O servidor
// Django publica comandos em <base>/cmd e o ESP responde em <base>/ack. Como os dois so fazem
// conexoes de SAIDA ate o broker, nao precisam estar na mesma rede.
//
//   <base>/cmd    (recebe)  {"id":"...","acao":"abrir"|"fechar","sentido":"ENTRADA"|"SAIDA"}
//   <base>/ack    (envia)   {"id":"...","ok":true,"estado":"ABERTA","sentido":"ENTRADA"}
//   <base>/status (envia, retido) {"online":true,"entrada":"FECHADA","saida":"FECHADA","rssi":-60,...}
//                 Last Will: {"online":false}  -> o servidor sabe quando o ESP caiu.
//
// A cancela fecha sozinha depois de TEMPO_ABERTA_MS (fail-safe). Com o sensor HC-SR04 ligado,
// ela so fecha quando nao ha nada embaixo dela.
//
// Teste de bancada (sem servidor), pelo Monitor Serial a 115200:  a = abrir  f = fechar  s = status
//
// Bibliotecas (Arduino IDE > Gerenciador de Bibliotecas):
//   PubSubClient (Nick O'Leary), ArduinoJson (Benoit Blanchon, v7), ESP32Servo (Kevin Harrington)
// Placa: "ESP32 Dev Module" (pacote "esp32" da Espressif).

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <time.h>

#include "config.h"   // copie config.example.h para config.h e preencha

// ---------------- Cancelas ----------------

struct Cancela {
  const char* nome;
  int pino;
  Servo servo;
  bool aberta;
  unsigned long abertaEm;
};

Cancela cancelas[2] = {
  {"ENTRADA", PINO_SERVO_ENTRADA},
  {"SAIDA",   PINO_SERVO_SAIDA},
};

const bool DUAS_CANCELAS = PINO_SERVO_SAIDA >= 0;

// Com uma cancela so, entrada e saida usam o mesmo servo.
Cancela* cancelaDo(const char* sentido) {
  if (DUAS_CANCELAS && strcmp(sentido, "SAIDA") == 0) return &cancelas[1];
  return &cancelas[0];
}

// ---------------- MQTT ----------------

WiFiClientSecure rede;
PubSubClient mqtt(rede);

String topicoCmd, topicoAck, topicoStatus;
String ultimoComandoId = "";
bool ultimoComandoOk = false;
unsigned long ultimaTentativaMqtt = 0;
unsigned long ultimoStatus = 0;
const unsigned long INTERVALO_STATUS_MS = 30000;

// ---------------- Sinalizacao ----------------

void atualizarLeds() {
  bool algumaAberta = cancelas[0].aberta || (DUAS_CANCELAS && cancelas[1].aberta);
  digitalWrite(PINO_LED_VERDE, algumaAberta ? HIGH : LOW);
  digitalWrite(PINO_LED_VERMELHO, algumaAberta ? LOW : HIGH);
}

void bipe(int ms) {
  if (PINO_BUZZER < 0) return;
  digitalWrite(PINO_BUZZER, HIGH);
  delay(ms);
  digitalWrite(PINO_BUZZER, LOW);
}

// ---------------- Sensor (opcional) ----------------

bool temObstaculo() {
#if USAR_SENSOR
  digitalWrite(PINO_SENSOR_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PINO_SENSOR_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PINO_SENSOR_TRIG, LOW);
  unsigned long duracao = pulseIn(PINO_SENSOR_ECHO, HIGH, 25000);  // ~4 m de alcance maximo
  if (duracao == 0) return false;                                  // nada no alcance
  float cm = duracao / 58.0;
  return cm < DISTANCIA_OBSTACULO_CM;
#else
  return false;
#endif
}

// ---------------- Acoes ----------------

void publicarStatus() {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["online"] = true;
  doc["entrada"] = cancelas[0].aberta ? "ABERTA" : "FECHADA";
  if (DUAS_CANCELAS) doc["saida"] = cancelas[1].aberta ? "ABERTA" : "FECHADA";
  doc["duas_cancelas"] = DUAS_CANCELAS;
  doc["rssi"] = WiFi.RSSI();
  doc["ip"] = WiFi.localIP().toString();
  doc["uptime_s"] = millis() / 1000;
  char buf[256];
  size_t n = serializeJson(doc, buf);
  mqtt.publish(topicoStatus.c_str(), (const uint8_t*)buf, n, true);  // retido
  ultimoStatus = millis();
}

void abrir(Cancela* c) {
  c->servo.write(ANGULO_ABERTA);
  c->aberta = true;
  c->abertaEm = millis();   // abrir de novo com ela aberta so renova o tempo
  atualizarLeds();
  bipe(120);
  Serial.printf("[CANCELA] %s ABERTA\n", c->nome);
  publicarStatus();
}

void fechar(Cancela* c) {
  c->servo.write(ANGULO_FECHADA);
  c->aberta = false;
  atualizarLeds();
  Serial.printf("[CANCELA] %s FECHADA\n", c->nome);
  publicarStatus();
}

void verificarFechamentoAutomatico() {
  int total = DUAS_CANCELAS ? 2 : 1;
  for (int i = 0; i < total; i++) {
    Cancela* c = &cancelas[i];
    if (!c->aberta || millis() - c->abertaEm < TEMPO_ABERTA_MS) continue;
    // O sensor fica na cancela de ENTRADA (ou na unica cancela).
    if (i == 0 && temObstaculo()) continue;  // nunca fecha em cima do carro
    fechar(c);
  }
}

void enviarAck(const char* id, bool ok, const char* sentido, const char* estado, const char* erro) {
  JsonDocument doc;
  doc["id"] = id;
  doc["ok"] = ok;
  doc["sentido"] = sentido;
  if (estado) doc["estado"] = estado;
  if (erro) doc["erro"] = erro;
  char buf[256];
  size_t n = serializeJson(doc, buf);
  mqtt.publish(topicoAck.c_str(), (const uint8_t*)buf, n, false);
}

void aoReceberMensagem(char* topico, byte* payload, unsigned int tamanho) {
  // O payload aponta para o buffer interno do PubSubClient, que e reaproveitado quando
  // publicamos (ack/status). Por isso os campos sao copiados para Strings antes de qualquer publish.
  JsonDocument doc;
  if (deserializeJson(doc, (const byte*)payload, tamanho)) {
    Serial.println("[MQTT] comando invalido (JSON), ignorado");
    return;
  }
  String idStr = doc["id"] | "";
  String acaoStr = doc["acao"] | "";
  String sentidoStr = doc["sentido"] | "ENTRADA";
  const char* id = idStr.c_str();
  const char* acao = acaoStr.c_str();
  const char* sentido = sentidoStr.c_str();
  if (idStr.length() == 0) return;

  // QoS 1 pode entregar a mesma mensagem duas vezes: so repete a confirmacao.
  if (ultimoComandoId == id) {
    Cancela* c = cancelaDo(sentido);
    enviarAck(id, ultimoComandoOk, sentido, c->aberta ? "ABERTA" : "FECHADA", nullptr);
    return;
  }

  Serial.printf("[MQTT] comando %s %s (%s)\n", acao, sentido, id);
  if (strcmp(sentido, "ENTRADA") != 0 && strcmp(sentido, "SAIDA") != 0) {
    enviarAck(id, false, sentido, nullptr, "sentido invalido");
    return;
  }

  Cancela* c = cancelaDo(sentido);
  bool ok = true;
  if (strcmp(acao, "abrir") == 0) {
    abrir(c);
  } else if (strcmp(acao, "fechar") == 0) {
    if (c == &cancelas[0] && temObstaculo()) {
      ok = false;
      enviarAck(id, false, sentido, "ABERTA", "obstaculo sob a cancela");
    } else {
      fechar(c);
    }
  } else {
    ok = false;
    enviarAck(id, false, sentido, nullptr, "acao desconhecida");
  }

  ultimoComandoId = id;
  ultimoComandoOk = ok;
  if (ok) enviarAck(id, true, sentido, c->aberta ? "ABERTA" : "FECHADA", nullptr);
}

// ---------------- Conexoes ----------------

void conectarWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("[WIFI] conectando em %s", WIFI_SSID);
  WiFi.mode(WIFI_STA);
#ifdef WIFI_CANAL
  WiFi.begin(WIFI_SSID, WIFI_SENHA, WIFI_CANAL);  // ex.: Wokwi-GUEST usa o canal 6
#else
  WiFi.begin(WIFI_SSID, WIFI_SENHA);
#endif
  unsigned long inicio = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - inicio < 20000) {
    delay(500);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("\n[WIFI] conectado. IP %s, sinal %d dBm\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
  } else {
    Serial.println("\n[WIFI] falhou. Confira SSID/senha (o ESP32 so enxerga redes 2,4 GHz).");
  }
}

void sincronizarHora() {
  // Validar o certificado TLS exige o relogio certo.
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  Serial.print("[NTP] sincronizando hora");
  unsigned long inicio = millis();
  while (time(nullptr) < 1700000000 && millis() - inicio < 15000) {
    delay(300);
    Serial.print(".");
  }
  Serial.println(time(nullptr) >= 1700000000 ? " ok" : " FALHOU (o TLS pode recusar o certificado)");
}

void conectarMqtt() {
  if (mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  if (millis() - ultimaTentativaMqtt < 5000 && ultimaTentativaMqtt != 0) return;  // tenta a cada 5 s
  ultimaTentativaMqtt = millis();

  String clienteId = "campuspark-esp32-" + String((uint32_t)ESP.getEfuseMac(), HEX);
  Serial.printf("[MQTT] conectando em %s:%d ... ", MQTT_HOST, MQTT_PORT);
  bool ok = mqtt.connect(clienteId.c_str(), MQTT_USUARIO, MQTT_SENHA,
                         topicoStatus.c_str(), 1, true, "{\"online\":false}");
  if (!ok) {
    // -2 = sem conexao/TLS (host, porta, certificado, hora) | 4 = usuario/senha | 5 = nao autorizado
    Serial.printf("falhou (estado %d)\n", mqtt.state());
    return;
  }
  Serial.println("ok");
  mqtt.subscribe(topicoCmd.c_str(), 1);
  publicarStatus();
}

void lerSerial() {
  if (!Serial.available()) return;
  char c = Serial.read();
  if (c == 'a') abrir(&cancelas[0]);
  else if (c == 'f') fechar(&cancelas[0]);
  else if (c == 's') {
    Serial.printf("[STATUS] wifi=%s mqtt=%s entrada=%s obstaculo=%s\n",
                  WiFi.status() == WL_CONNECTED ? "ok" : "off",
                  mqtt.connected() ? "ok" : "off",
                  cancelas[0].aberta ? "ABERTA" : "FECHADA",
                  temObstaculo() ? "sim" : "nao");
  }
}

// ---------------- setup / loop ----------------

void setup() {
  Serial.begin(115200);
  delay(300);
  Serial.println("\n=== CampusPark - cancela ESP32 ===");

  pinMode(PINO_LED_VERDE, OUTPUT);
  pinMode(PINO_LED_VERMELHO, OUTPUT);
  if (PINO_BUZZER >= 0) pinMode(PINO_BUZZER, OUTPUT);
#if USAR_SENSOR
  pinMode(PINO_SENSOR_TRIG, OUTPUT);
  pinMode(PINO_SENSOR_ECHO, INPUT);
#endif

  int total = DUAS_CANCELAS ? 2 : 1;
  for (int i = 0; i < total; i++) {
    cancelas[i].servo.setPeriodHertz(50);
    cancelas[i].servo.attach(cancelas[i].pino, 500, 2400);
    cancelas[i].servo.write(ANGULO_FECHADA);
  }
  atualizarLeds();

  String base = MQTT_TOPICO_BASE;
  topicoCmd = base + "/cmd";
  topicoAck = base + "/ack";
  topicoStatus = base + "/status";

  conectarWifi();
  sincronizarHora();

#if TLS_SEM_VALIDAR
  rede.setInsecure();
  Serial.println("[TLS] ATENCAO: certificado do broker NAO esta sendo validado");
#else
  rede.setCACert(CA_RAIZ);
#endif
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(aoReceberMensagem);
  mqtt.setBufferSize(512);
  mqtt.setKeepAlive(30);
  conectarMqtt();
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) conectarWifi();
  conectarMqtt();
  mqtt.loop();
  verificarFechamentoAutomatico();
  if (millis() - ultimoStatus > INTERVALO_STATUS_MS) publicarStatus();
  lerSerial();
  delay(10);
}
