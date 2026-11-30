# CampusPark — Protótipo da cancela com ESP32

Guia para montar a cancela física, conectar ao sistema e testar a abertura e o fechamento,
manual e automático (reconhecimento facial). Decisão técnica: **ADR-007** em
`docs_projeto/CampusPark_Decisoes_Tecnicas.md`.

## Como funciona

```
[Webcam no navegador] ─► Django (localhost:8000) ─► AcessoService (regras) ─► integrations/cancela.py
                                                                                     │ MQTT + TLS
                                                                                     ▼
                                     [ESP32 em qualquer Wi-Fi] ◄──── broker HiveMQ Cloud (internet)
                                       servo + LEDs + buzzer (+ sensor)
```

O servidor e o ESP32 **só fazem conexões de saída** até o broker. Por isso **não precisam estar na
mesma rede**: o Django pode estar no seu notebook e o ESP no Wi-Fi da faculdade ou no roteador do
celular. Toda abertura espera a confirmação do ESP. Se ela não chega, o acesso **não é gravado** e
a tela mostra o erro.

| Tópico | Quem publica | Conteúdo |
|---|---|---|
| `campuspark/cancela/cmd` | Django | `{"id":"…","acao":"abrir"\|"fechar","sentido":"ENTRADA"\|"SAIDA","info":"texto p/ display"}` (o firmware ignora `info`) |
| `campuspark/cancela/ack` | ESP32 | `{"id":"…","ok":true,"estado":"ABERTA"}` (mesmo `id` do comando) |
| `campuspark/cancela/status` | ESP32 (retido) | `{"online":true,"entrada":"FECHADA","rssi":-60,…}`; ao cair: `{"online":false}` |

---

## 1. Material

| Item | Qtd. | Obrigatório? |
|---|---|---|
| ESP32 DevKit (30 ou 38 pinos) + cabo USB **de dados** | 1 | sim |
| Micro servo SG90 (ou MG90S): é o braço da cancela | 1 (2 para entrada e saída separadas) | sim |
| LED verde + LED vermelho | 1 de cada | sim |
| Resistor 220 Ω (para os LEDs) | 2 | sim |
| Protoboard + jumpers macho-macho | 1 kit | sim |
| Buzzer **ativo** 3,3–5 V | 1 | opcional |
| Sensor ultrassônico HC-SR04 + resistores 1 kΩ e 2 kΩ | 1 | opcional |
| Capacitor eletrolítico 470 µF (estabiliza o servo) | 1 | recomendado |
| Fonte 5 V externa (só se usar 2 servos) | 1 | opcional |
| Palito de picolé ou canudo colado no braço do servo | 1 | para ficar com cara de cancela 🙂 |

## 2. Ligações

> Faça as ligações **com o ESP desligado da USB**. Todos os GND precisam estar ligados entre si.

| Componente | Pino do componente | Liga em (ESP32) |
|---|---|---|
| Servo SG90 | marrom/preto (GND) | **GND** |
| | vermelho (+5 V) | **VIN** (ou 5V): é o 5 V da USB |
| | laranja/amarelo (sinal) | **GPIO 18** |
| LED verde | perna longa (+) → resistor 220 Ω → | **GPIO 25** |
| | perna curta (−) | GND |
| LED vermelho | perna longa (+) → resistor 220 Ω → | **GPIO 26** |
| | perna curta (−) | GND |
| Buzzer ativo (opcional) | + | **GPIO 27** |
| | − | GND |
| HC-SR04 (opcional) | VCC | VIN (5 V) |
| | GND | GND |
| | TRIG | **GPIO 32** |
| | ECHO → **divisor de tensão** | **GPIO 34** (veja abaixo) |
| Capacitor 470 µF | + no 5 V do servo, − no GND | perto do servo |

**Divisor de tensão do ECHO (obrigatório se usar o HC-SR04):** o ECHO sai em 5 V e o ESP32 aceita
no máximo 3,3 V. Ligue `ECHO ── 1 kΩ ──┬── GPIO 34` e `┴── 2 kΩ ── GND`, ou seja, o GPIO 34 fica
no ponto entre os dois resistores. Sem isso o pino pode queimar.

**Duas cancelas (entrada e saída separadas):** ligue o segundo servo no **GPIO 19** e, no
`config.h`, troque `PINO_SERVO_SAIDA` de `-1` para `19`. Com dois servos, alimente-os por uma fonte
5 V externa (GND da fonte ligado ao GND do ESP), porque a USB não aguenta dois servos e o ESP fica
reiniciando.

## 3. Criar o broker MQTT (HiveMQ Cloud, gratuito)

1. Acesse https://console.hivemq.cloud, crie a conta e escolha o plano **Serverless (Free)**.
2. Abra o cluster criado. Em **Overview**, copie a **URL do cluster** (algo como
   `abc123….s1.eu.hivemq.cloud`) e confira a porta **8883** (TLS).
3. Em **Access Management**, crie **duas credenciais**:
   - `campuspark-servidor`: usada pelo Django;
   - `cancela-esp32`: usada pelo ESP.

   Se o plano permitir permissões por tópico, deixe o ESP só **ler** `…/cmd` e **escrever**
   `…/ack` e `…/status`. Assim, quem extrair a senha do ESP não consegue mandar abrir a cancela.
4. Guarde as senhas: elas vão no `campuspark/.env` e no `config.h`, **nunca no Git**.

## 4. Gravar o firmware no ESP32

1. Instale o **Arduino IDE 2** (https://www.arduino.cc/en/software).
2. **Placa:** em *Ferramentas › Placa › Gerenciador de placas*, instale **esp32 (Espressif Systems)**.
3. **Bibliotecas:** em *Ferramentas › Gerenciar bibliotecas*, instale:
   - **PubSubClient** (Nick O'Leary)
   - **ArduinoJson** (Benoit Blanchon), versão 7
   - **ESP32Servo** (Kevin Harrington)
4. Na pasta `hardware/esp32_cancela/`, **copie `config.example.h` para `config.h`** e preencha:
   - `WIFI_SSID` / `WIFI_SENHA` (o ESP32 só enxerga redes **2,4 GHz**);
   - `MQTT_HOST` (URL do cluster), `MQTT_USUARIO`/`MQTT_SENHA` (credencial **cancela-esp32**);
   - o certificado: abra https://letsencrypt.org/certs/isrgrootx1.pem, copie **todo** o texto
     (de `-----BEGIN CERTIFICATE-----` até `-----END CERTIFICATE-----`) e cole no lugar do texto
     de exemplo em `CA_RAIZ`.
5. Abra `hardware/esp32_cancela/esp32_cancela.ino` no Arduino IDE.
6. Selecione a placa **ESP32 Dev Module** e a porta **COMx** do ESP.
   - Se a porta não aparecer, instale o driver **CP210x** ou **CH340** (depende do chip USB da
     placa) e use um cabo USB que transmita dados.
7. Clique em **Carregar**. Se ficar em `Connecting....`, segure o botão **BOOT** da placa até
   começar a gravar.
8. Abra o **Monitor Serial** em **115200**. O esperado é:
   ```
   === CampusPark - cancela ESP32 ===
   [WIFI] conectado. IP 192.168.x.x, sinal -55 dBm
   [NTP] sincronizando hora... ok
   [MQTT] conectando em abc123....hivemq.cloud:8883 ... ok
   ```

## 5. Configurar o sistema (Django)

No `campuspark/.env` (crie a partir do `.env.example` se ainda não tiver), adicione:

```
CANCELA_MODO=mqtt
CANCELA_TIMEOUT=5
MQTT_HOST=abc123….s1.eu.hivemq.cloud
MQTT_PORT=8883
MQTT_USUARIO=campuspark-servidor
MQTT_SENHA=<senha da credencial do servidor>
MQTT_TLS=True
MQTT_TOPICO_BASE=campuspark/cancela
ACESSO_FACIAL_SEM_TAG=False
```

- `MQTT_TOPICO_BASE` precisa ser **igual** ao do `config.h`.
- `ACESSO_FACIAL_SEM_TAG=True` libera entrada e saída **só pelo rosto**, sem TAG. Isso muda a
  regra RN07 (TAG + identidade), então combine com o grupo antes de ligar. Com aluno que tem 2 ou
  mais veículos autorizados, o sistema pede a TAG mesmo assim.
- Com `CANCELA_MODO=simulado` (padrão) tudo funciona como antes, sem ESP.

Depois rode `docker compose up --build`.

**Preparação dos dados (uma vez só):**
1. Crie o superusuário (`docker compose exec web python manage.py createsuperuser`), entre em
   http://localhost:8000/admin/ e cadastre um **Operador** do tipo **Administrador** (com senha).
   Só o Administrador consegue alterar as vagas.
2. Faça login como operador em http://localhost:8000/operador/login/ (CPF + senha). No
   **Dashboard**, configure as **vagas** (o padrão é 0, e com 0 vagas toda entrada é negada).
3. Cadastre um aluno em http://localhost:8000/cadastro/ **tirando as fotos do rosto**. Depois,
   logado como esse aluno, cadastre um veículo **com TAG RFID** (ex.: `TAG001`).

## 5.1 Testar sem a placa (simuladores)

Dá para testar tudo antes de ter o ESP32 montado. Use **uma** das opções no lugar do ESP real
(não deixe dois "ESPs" ligados no mesmo tópico ao mesmo tempo).

### Opção A: ESP simulado em Python (mais rápido, sem instalar nada)

Fala exatamente o mesmo protocolo do firmware e roda dentro do Docker, usando o broker do `.env`:

```powershell
docker compose exec web python manage.py simular_esp
```

O terminal desenha a cancela (ABERTA/FECHADA) a cada comando e fecha sozinho após 5 s. Variações
úteis para os testes de falha:

| Comando | Para testar |
|---|---|
| `... simular_esp --tempo-aberta 10` | Fechamento automático mais lento |
| `... simular_esp --duas-cancelas` | Entrada e saída separadas |
| `... simular_esp --recusar` | ESP recusando o comando: a tela mostra o erro e nada é gravado |
| `... simular_esp --sem-resposta` | ESP mudo: o servidor dá timeout (teste 15) |
| `Ctrl+C` | Desliga o ESP: a tela passa a mostrar **offline** |

> Por padrão o simulador usa a credencial do **servidor** (`MQTT_USUARIO` do `.env`). Para testar
> com a credencial do ESP: `--usuario cancela-esp32 --senha <senha>`.

### Opção B: Cancela virtual animada (a mais visual — boa para apresentar)

Uma página que faz o papel do ESP32 e mostra a cena inteira:
- a rua com faixas de entrada e saída;
- o braço da cancela subindo e descendo;
- o semáforo e o display da portaria com a mensagem ("ACESSO LIBERADO · placa");
- os carros passando;
- o sensor que impede o fechamento em cima do carro;
- o ESP32 piscando a cada mensagem e o log MQTT.

Usa o mesmo protocolo do firmware, então o sistema não percebe a diferença.

**Passo a passo:**

1. **Porta WebSocket do broker:** o navegador fala MQTT por WebSocket. No HiveMQ Cloud, em
   **Overview**, confira a porta **TLS WebSocket** (normalmente **8884**).
2. **Abra a página:** dê dois cliques em `hardware/simulador_visual/index.html` (Chrome ou Edge).
   O arquivo `mqtt.min.js` precisa ficar na mesma pasta.
3. **Conecte:** preencha **Host** (URL do cluster), **Porta WS** (8884), **Usuário/Senha** (a
   credencial do ESP) e o **Tópico base** (igual ao `MQTT_TOPICO_BASE` do `.env`) e clique em
   **Conectar**. O ESP32 desenhado fica **online** e o display mostra "Sistema online".
   A senha não é salva; host, usuário e tópico ficam lembrados no navegador.
4. **Suba o sistema** com `CANCELA_MODO=mqtt` no `.env` (`docker compose up --build`) e abra
   **http://localhost:8000/operador/cancela/**. "Cancela física (ESP32)" deve mostrar **online**.
5. **Deixe as duas janelas lado a lado** (Windows + ← e Windows + →).
6. **Roteiro de demonstração:**

   | Na cancela virtual | No sistema | O que aparece |
   |---|---|---|
   | 🚗 Carro chegando (entrada) | — | O carro para na faixa amarela, com o semáforo vermelho |
   | — | Abertura avulsa (motivo) → *Abrir cancela* | O braço sobe, o semáforo fica verde, o display mostra a mensagem e o carro passa |
   | 🚗 Carro chegando (entrada) | Reconhecimento facial: TAG + *Ligar câmera*, rosto na frente | Depois de "3/3", ACESSO AUTORIZADO nas duas telas e o carro passa |
   | 🚙 Carro chegando (saída) | Reconhecimento facial com sentido *Saída* | A saída abre e o carro sai pela faixa de baixo |
   | Fecha sozinha após **2 s** | Abra e, com o carro embaixo, clique em *Fechar cancela agora* | O sensor pisca, a cancela **não fecha** e a tela avisa "obstáculo"; fecha depois que o carro passa |
   | Simular defeito: **recusar** | Tente abrir | O display mostra ERRO e o sistema recusa: "Não foi possível abrir… Nada foi registrado" |
   | Simular defeito: **não responder** | Tente abrir | Depois de `CANCELA_TIMEOUT` segundos, mesmo erro (timeout) |
   | **Desligar ESP** | Recarregue a tela da cancela | Indicador **offline** (vem do Last Will) |
   | Duas cancelas ☑ | Libere entrada e saída | Cada braço se move sozinho |

> A página é só o "ESP": nenhuma regra de acesso roda nela. Os botões **bancada** equivalem às teclas
> `a`/`f` do firmware: mexem só na cena e **não** passam pelo sistema nem geram registro.

### Opção C: Wokwi (ESP32 virtual, roda o mesmo firmware com servo e LEDs na tela)

O Wokwi (https://wokwi.com) simula o ESP32 no navegador e tem um Wi-Fi virtual com internet
(`Wokwi-GUEST`, sem senha), então o ESP virtual conecta no HiveMQ como se fosse a placa.

1. Em https://wokwi.com, crie um projeto novo **ESP32** (Arduino).
2. Substitua o conteúdo de `sketch.ino` pelo de `hardware/esp32_cancela/esp32_cancela.ino`.
3. Na aba `diagram.json`, cole o conteúdo de `hardware/wokwi/diagram.json`: ESP32, servo, LEDs,
   buzzer e HC-SR04 já ligados nos mesmos pinos da montagem real.
4. Clique na seta ao lado das abas › **New file…** e crie:
   - `libraries.txt` com o conteúdo de `hardware/wokwi/libraries.txt`;
   - `config.h` com o conteúdo do seu `config.example.h` preenchido, usando
     `WIFI_SSID "Wokwi-GUEST"`, `WIFI_SENHA ""` e a linha `#define WIFI_CANAL 6` descomentada.
5. Clique em ▶ (Start). O Monitor Serial do Wokwi deve mostrar WIFI, NTP e MQTT **ok**. Depois é só
   seguir o roteiro abaixo: o servo virtual gira e os LEDs acendem.
6. Teclas `a`/`f`/`s` funcionam no Monitor Serial do Wokwi (teste 1). Para o sensor, clique no
   HC-SR04 durante a simulação e baixe a distância para menos de 12 cm (teste 17).

> ⚠️ **Projetos salvos no Wokwi podem ficar públicos.** Não salve o projeto com a senha real do
> broker no `config.h`: crie no HiveMQ uma credencial só para o simulador e apague-a depois, ou
> rode sem salvar. O buzzer virtual pode ficar mudo (ele espera um tom, e o firmware liga o pino
> direto); isso não afeta o teste.

## 6. Roteiro de testes

Marque cada item conforme for testando.

| # | Teste | Como fazer | Resultado esperado |
|---|---|---|---|
| 1 | Servo e LEDs (bancada) | No Monitor Serial, digite `a`, depois `f`, depois `s` | `a`: o braço sobe para 90°, o LED verde acende e o buzzer apita. `f`: o braço desce e o vermelho acende. `s`: mostra Wi-Fi, MQTT e se há obstáculo |
| 2 | Fechamento automático | `a` e espere | Fecha sozinho após 5 s (`TEMPO_ABERTA_MS`) |
| 3 | ESP no broker | No console HiveMQ, abra o **Web Client**, conecte com a credencial do servidor e assine `campuspark/cancela/#` | Aparece o `status` com `"online":true` |
| 4 | Comando direto pelo broker | No Web Client, publique em `campuspark/cancela/cmd`: `{"id":"t1","acao":"abrir","sentido":"ENTRADA"}` | O servo abre e chega um `ack` com `"id":"t1","ok":true` |
| 5 | Status na tela | Acesse http://localhost:8000/operador/cancela/ | "Cancela física (ESP32)" mostra **online** e o sinal do Wi-Fi |
| 6 | Abertura manual | Na seção **Abertura avulsa**, informe o motivo e clique em *Abrir cancela* | O servo abre e a abertura aparece em "Últimas aberturas" com o seu nome |
| 7 | Fechamento manual | Abra de novo e clique logo em **Fechar cancela agora** | Fecha antes dos 5 s; aparece "fechamento confirmado" |
| 8 | Entrada manual de visitante | **Entrada manual** → placa sem cadastro → dados → *Liberar visitante* | Abre e o visitante aparece em "Veículos no estacionamento" |
| 9 | Automático por matrícula (sem câmera) | **Simulação por matrícula**: TAG + matrícula → *Simular leitura* | ACESSO AUTORIZADO e o servo abre |
| 10 | **Automático por reconhecimento facial** | Seção **Liberação automática por reconhecimento facial**: sentido *Entrada*, TAG do veículo → *Ligar câmera* → fique de frente | Conta "1/3, 2/3, 3/3", mostra ACESSO AUTORIZADO e a cancela abre sozinha |
| 11 | Saída facial | Mesmo processo com sentido *Saída* | Saída liberada; o veículo sai da lista "no estacionamento" |
| 12 | Rosto não confere | TAG do aluno A e o rosto de outra pessoa cadastrada | ACESSO NEGADO "não corresponde"; a cancela **não** abre |
| 13 | Rosto desconhecido | Pessoa sem cadastro na frente da câmera | Fica em "Procurando rosto cadastrado…" e nada abre |
| 14 | Regras continuam valendo | Repita a entrada do mesmo veículo; bloqueie o veículo; zere as vagas | Negado: "entrada em aberto" / "não autorizado" / "não há vagas" |
| 15 | **ESP desligado** | Tire o ESP da USB, espere ~45 s e tente abrir (avulsa ou facial) | Tela **offline**; aparece "Não foi possível abrir a cancela… Nada foi registrado" e nada entra no histórico |
| 16 | **Redes diferentes** | Ligue o ESP no roteador do celular (troque o Wi-Fi no `config.h`) com o notebook em outra rede | Tudo funciona igual |
| 17 | Sensor (se tiver) | `USAR_SENSOR 1`, abra e coloque a mão sob o sensor | Não fecha enquanto houver obstáculo; fecha ao tirar a mão |
| 18 | Testes automáticos | `docker compose exec web python manage.py test` | Todos passam (`OK`) |

**Portaria pelo .exe (opcional):** com o `.env` configurado,
`CampusPark_Reconhecimento.exe --acesso entrada --tag TAG001` faz o mesmo do teste 10 numa
janela própria, sem navegador.

## 7. Problemas comuns

| Sintoma no Monitor Serial / tela | Causa provável | Solução |
|---|---|---|
| `[WIFI] falhou` | Senha errada ou rede 5 GHz | Use uma rede 2,4 GHz e confira SSID e senha |
| `[MQTT] ... falhou (estado -2)` | Host/porta errados, certificado ou hora | Confira `MQTT_HOST`, porta 8883, o certificado colado inteiro e se o NTP deu "ok". Para isolar o problema, teste uma vez com `TLS_SEM_VALIDAR 1` |
| `falhou (estado 4)` ou `5` | Usuário/senha do broker errados | Confira a credencial `cancela-esp32` |
| ESP reinicia quando o servo mexe (`Brownout detector`) | O servo puxa corrente demais | Coloque o capacitor de 470 µF, troque o cabo USB ou use fonte 5 V externa |
| Servo treme ou não mexe | Sinal no pino errado ou sem GND comum | Sinal no GPIO 18 e todos os GND juntos |
| Tela mostra **offline** com o ESP ligado | Tópico base diferente entre `.env` e `config.h`, ou o servidor está com a credencial errada | Iguale o `MQTT_TOPICO_BASE` e confira usuário/senha no `.env` |
| "A cancela não respondeu em 5s" | ESP fora do ar, ou Wi-Fi fraco | Veja o Monitor Serial. Se a internet for lenta, aumente `CANCELA_TIMEOUT` |
| Câmera não liga na tela da cancela | Página aberta pelo IP da máquina | Use `http://localhost:8000` |
| Rosto nunca é reconhecido | Fotos do cadastro ruins ou pouca luz | Refaça o cadastro com boa iluminação, olhando para a câmera |
