// config.example.h
// COPIE este arquivo para "config.h" (mesma pasta) e preencha com os seus dados.
// O config.h tem senha do Wi-Fi e do broker: ele esta no .gitignore e NUNCA deve ir para o Git.

#pragma once

// ---------- Wi-Fi (qualquer rede com internet: casa, faculdade, roteador do celular) ----------
#define WIFI_SSID     "nome-da-rede"
#define WIFI_SENHA    "senha-da-rede"
// No simulador Wokwi use: WIFI_SSID "Wokwi-GUEST", WIFI_SENHA "" e descomente a linha abaixo
// #define WIFI_CANAL 6

// ---------- Broker MQTT (HiveMQ Cloud) ----------
// Host do cluster, ex: "abc123def456.s1.eu.hivemq.cloud" (aba "Overview" do cluster)
#define MQTT_HOST     "SEU-CLUSTER.s1.eu.hivemq.cloud"
#define MQTT_PORT     8883
// Credencial do ESP (crie uma separada da credencial do servidor, veja hardware/README.md)
#define MQTT_USUARIO  "cancela-esp32"
#define MQTT_SENHA    "senha-da-credencial-do-esp"
// Precisa ser IGUAL ao MQTT_TOPICO_BASE do campuspark/.env
#define MQTT_TOPICO_BASE "campuspark/cancela"

// ---------- Certificado do broker ----------
// 0 = valida o certificado (recomendado). Cole abaixo o conteudo de
//     https://letsencrypt.org/certs/isrgrootx1.pem (ISRG Root X1), incluindo as linhas BEGIN/END.
// 1 = NAO valida (so para o primeiro teste, se o certificado der problema). Inseguro.
#define TLS_SEM_VALIDAR 0

static const char CA_RAIZ[] = R"CERT(
-----BEGIN CERTIFICATE-----
COLE AQUI O CONTEUDO DO isrgrootx1.pem
-----END CERTIFICATE-----
)CERT";

// ---------- Pinos ----------
#define PINO_SERVO_ENTRADA  18
#define PINO_SERVO_SAIDA    -1   // -1 = uma cancela so (entrada e saida usam o mesmo servo). Ex: 19 para ter duas
#define PINO_LED_VERDE      25
#define PINO_LED_VERMELHO   26
#define PINO_BUZZER         27   // buzzer ATIVO (o que apita so com 3,3 V). -1 = sem buzzer

// Sensor ultrassonico HC-SR04 (opcional): segura a cancela aberta enquanto houver algo embaixo.
#define USAR_SENSOR         0    // 1 = usar
#define PINO_SENSOR_TRIG    32
#define PINO_SENSOR_ECHO    34   // ATENCAO: o ECHO do HC-SR04 sai em 5 V -> use divisor de tensao (ver README)
#define DISTANCIA_OBSTACULO_CM 12

// ---------- Comportamento ----------
#define ANGULO_FECHADA   0
#define ANGULO_ABERTA    90
#define TEMPO_ABERTA_MS  5000    // fecha sozinha depois desse tempo (fail-safe)
