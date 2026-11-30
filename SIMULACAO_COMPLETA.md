# CampusPark — Rodar o sistema completo com a cancela simulada

Passo a passo para subir o CampusPark e testar a cancela **sem a placa**: abertura manual,
abertura automática por reconhecimento facial, sensor, falhas e histórico.
Tudo roda no seu computador, sem conta em serviço externo.

```
 Navegador 1: sistema (localhost:8000)        Navegador 2: cancela virtual (index.html)
 câmera + tela do operador                     braço, semáforo, carros, display, ESP32
            │                                               ▲
            ▼                                               │ WebSocket (localhost:9001)
     Django (Docker) ── MQTT (mqtt:1883) ──► broker Mosquitto (Docker) ─┘
```

> Quer usar a **placa ESP32 real**, o **Wokwi** ou máquinas em **redes diferentes**? Faça este
> guia primeiro e depois veja a seção 9, "Trocar para o HiveMQ Cloud".

---

## 1. Preparar o Docker no Windows (uma vez só)

1. **Virtualização ligada:** abra o Gerenciador de Tarefas (`Ctrl+Shift+Esc`) › **Desempenho** ›
   **CPU** e confira **Virtualização: Habilitado**. Se estiver desabilitado, entre na BIOS (nos
   notebooks Acer, aperte `F2` ao ligar) e ative **Intel VT-x** (ou **AMD-V/SVM**). Salve com `F10`.
2. **WSL 2:** abra o **PowerShell como administrador** e rode:
   ```powershell
   wsl --install
   ```
   Reinicie o computador quando ele pedir. Depois, ainda no PowerShell:
   ```powershell
   wsl --update
   wsl --status
   ```
   O `wsl --status` deve mostrar **Versão padrão: 2**.
3. **Docker Desktop:** baixe em https://www.docker.com/products/docker-desktop/ (Windows, AMD64)
   e instale com a opção **"Use WSL 2 instead of Hyper-V"** marcada. Ao terminar, saia da sessão
   do Windows ou reinicie.
4. **Abra o Docker Desktop**, aceite os termos (o login é opcional, pode pular) e espere aparecer
   **"Engine running"** no canto inferior esquerdo.
5. **Teste** no PowerShell (normal, não precisa ser administrador):
   ```powershell
   docker --version
   docker compose version
   docker run --rm hello-world
   ```
   O último comando deve mostrar **"Hello from Docker!"**.
6. **Git:** `git --version` também deve responder. Se não, instale em https://git-scm.com/downloads.

> Se o Docker Desktop fechar sozinho com erro de "Inference manager", veja a solução em
> `COMO_RODAR.md`, seção 8.

Para a simulação você também precisa do **Chrome ou Edge** e de uma **webcam** (a do notebook serve).

## 2. Configurar o `.env`

O `campuspark/.env` precisa ter o bloco abaixo (no `.env` da Mileine ele **já foi adicionado**).
Para outra pessoa do grupo, crie o `.env` a partir do `.env.example` (`COMO_RODAR.md`, seção 3) e
acrescente:

```
CANCELA_MODO=mqtt
CANCELA_TIMEOUT=5
MQTT_HOST=mqtt
MQTT_PORT=1883
MQTT_TLS=False
MQTT_USUARIO=
MQTT_SENHA=
MQTT_TOPICO_BASE=campuspark/cancela
ACESSO_FACIAL_SEM_TAG=False
```

- `MQTT_HOST=mqtt` é o nome do broker **dentro** do Docker.
- `ACESSO_FACIAL_SEM_TAG=False` mantém a regra RN07 (TAG + rosto). `True` permite entrar só com o rosto.
- **Banco de dados:** com `DATABASE_URL` preenchido, os testes gravam no **banco do time**, e todos
  veem os cadastros. Para testar num banco só seu, comente a linha (`# DATABASE_URL=...`): o Docker
  sobe um PostgreSQL local, que começa vazio.

## 3. Subir o sistema + broker

Na pasta raiz do projeto (onde está o `docker-compose.yml`):

```powershell
docker compose --profile simulacao up --build
```

O `--profile simulacao` sobe também o broker MQTT local (Mosquitto). Sem ele, a cancela fica
offline. Espere aparecer no log:

```
web-1  | System check identified no issues (0 silenced).
```

Deixe esse terminal aberto. Para parar: `Ctrl + C`.

## 4. Abrir a cancela virtual

1. No Explorador de Arquivos, abra `hardware\simulador_visual\` e dê dois cliques em
   **`index.html`**. Ele abre no navegador. O arquivo `mqtt.min.js` precisa estar na mesma pasta.
2. No painel **"1. Conectar ao broker"**, preencha:
   - **Host:** `localhost`
   - **Porta WS:** `9001`
   - **Usuário** e **Senha:** deixe em branco
   - **Tópico base:** `campuspark/cancela`
3. Clique em **Conectar**. O selo do topo fica verde (**ESP32 online**), o ESP32 desenhado mostra
   **online** e o display mostra "Sistema online".

## 5. Preparar os dados (só na primeira vez)

**5.1 — Cadastrar o aluno (com o rosto):** abra http://localhost:8000/cadastro/
- Preencha o nome, o **RA com 7 números**, o **CPF com 11 números**, o e-mail e uma senha com no
  mínimo 6 caracteres.
- Ligue a câmera, permita o acesso e tire as fotos **de frente, com boa luz**.
- Crie a conta. Você vai direto para o **cadastro do veículo**: informe a placa (ex.: `ABC1D23`),
  o modelo e o ano, e salve.

**5.2 — Operador, vagas e TAG, com um comando** (em outro terminal, na pasta do projeto). Troque o
CPF, a senha e a placa pelos seus:

```powershell
docker compose exec web python manage.py preparar_simulacao --cpf 12345678901 --senha minhasenha --placa ABC1D23 --tag TAG001
```

Esse comando:
- cria (ou atualiza) um **operador Administrador** com esse CPF e senha;
- configura **10 vagas** de carro e 10 de moto (mude com `--vagas-carro` e `--vagas-moto`);
- associa a **TAG `TAG001`** ao veículo da placa.

A primeira linha da saída mostra em qual banco ele gravou. Pode rodar de novo sem problema.

> A TAG também pode ser trocada pela tela: **Veículos › Editar › TAG RFID** (só Administrador).

**5.3 — Entrar como operador:** http://localhost:8000/operador/login/ com o CPF e a senha do
passo 5.2.

## 6. Conferir a ligação sistema ↔ cancela

Abra http://localhost:8000/operador/cancela/ (link **Cancela** no menu). No topo, "Cancela física
(ESP32)" deve mostrar **Modo: ESP32 via MQTT** e **Situação: online**.

Ponha as duas janelas lado a lado: **Windows + ←** no sistema e **Windows + →** na cancela virtual.

## 7. Roteiro de demonstração

| # | Na cancela virtual | No sistema (`/operador/cancela/`) | O que deve acontecer |
|---|---|---|---|
| 1 | 🚗 **Carro chegando (entrada)** | — | O carro para na faixa amarela, com o semáforo vermelho |
| 2 | — | **Abertura avulsa**: motivo "teste" › *Abrir cancela* | O braço sobe, o semáforo fica verde, o display mostra a mensagem e o carro passa. Fecha sozinha em 5 s. A abertura aparece em "Últimas aberturas" |
| 3 | 🚗 Carro chegando (entrada) | **Liberação automática por reconhecimento facial**: sentido *Entrada*, TAG `TAG001` › **Ligar câmera** › olhe para a câmera | Conta 1/3, 2/3, 3/3 → **ACESSO AUTORIZADO** nas duas telas; o carro entra. O veículo aparece em "Veículos no estacionamento" e no Dashboard |
| 4 | 🚙 **Carro chegando (saída)** | Mesmo bloco, sentido **Saída** (com a mesma TAG) | A saída abre; o carro sai pela faixa de baixo; o veículo some da lista |
| 5 | — | Sentido *Entrada* de novo, mas outra pessoa olha para a câmera | **ACESSO NEGADO**: "não corresponde"; a cancela não se mexe |
| 6 | — | Faça a entrada (passo 3) e repita a entrada | **NEGADO**: "já possui uma entrada em aberto" (RN05) |
| 7 | "Fecha sozinha após" = **2** s; 🚗 Carro chegando | Abra (avulsa) e, com o carro **embaixo do braço**, clique em **Fechar cancela agora** | O sensor pisca; a cancela **não fecha** ("obstáculo sob a cancela"); ela fecha quando o carro passa |
| 8 | **Simular defeito: recusar comandos** | Tente abrir | O display mostra ERRO; o sistema mostra "Não foi possível abrir a cancela… Nada foi registrado" |
| 9 | **Simular defeito: não responder** | Tente abrir | Depois de 5 s, o mesmo erro (timeout) |
| 10 | **Desligar ESP** | Recarregue a página (F5) | Situação **offline**; nenhuma abertura é aceita |
| 11 | Volte para "Funcionando normalmente" e clique em **Conectar** | F5 | Volta a ficar **online** |
| 12 | ☑ **Duas cancelas** | Libere a entrada e depois a saída | Cada braço se move sozinho |

Para conferir o que ficou gravado: menu **Histórico de Acessos** e a tabela
**Últimas aberturas da cancela**.

> Sem câmera? Use o bloco **"Liberação automática (simulação por matrícula)"**: TAG + matrícula do
> aluno fazem o mesmo papel do rosto.

## 8. Encerrar

1. Na cancela virtual, clique em **Desligar ESP**.
2. No terminal do Docker, `Ctrl + C`. Ou, em outro terminal: `docker compose --profile simulacao down`.

## 9. Trocar para o HiveMQ Cloud (placa real, Wokwi ou redes diferentes)

O broker local só funciona no seu computador. Para o ESP32 de verdade, o Wokwi ou para rodar a
cancela virtual em **outra** máquina ou rede, crie o broker gratuito no HiveMQ Cloud
(`hardware/README.md`, seção 3) e troque no `.env`:

```
MQTT_HOST=<url-do-cluster>.s1.eu.hivemq.cloud
MQTT_PORT=8883
MQTT_TLS=True
MQTT_USUARIO=campuspark-servidor
MQTT_SENHA=<senha>
```

Suba com `docker compose up --build` (sem o profile). Na cancela virtual, use o host do cluster,
a **porta 8884** e a credencial do ESP. Para a placa física, veja `hardware/README.md`, seção 4.

## 10. Problemas comuns

| Sintoma | Solução |
|---|---|
| A cancela virtual não conecta (selo vermelho) | Confira se subiu com `--profile simulacao` e se usou host `localhost` e porta `9001`. Veja `docker compose ps`: o serviço `mqtt` precisa estar *running* |
| Sistema mostra **offline** com a página online | O `MQTT_TOPICO_BASE` do `.env` precisa ser igual ao tópico da página, e o `.env` precisa ter `MQTT_HOST=mqtt`. Depois de editar o `.env`, rode de novo o `docker compose --profile simulacao up --build` |
| Sistema mostra **Modo: simulado** | Falta `CANCELA_MODO=mqtt` no `.env` (e rodar o `up --build` de novo) |
| "Informe a TAG RFID: o acesso automático exige TAG + rosto" | Preencha a TAG no bloco facial, ou use `ACESSO_FACIAL_SEM_TAG=True` no `.env` (e rode o `up --build` de novo) |
| `preparar_simulacao`: "Veiculo … nao encontrado" | Faça antes o passo 5.1 (aluno + veículo) e use a mesma placa |
| "TAG não encontrada no sistema" | Faltou a TAG (passo 5.2, ou Veículos › Editar), ou ela foi digitada diferente: a TAG diferencia maiúsculas de minúsculas |
| "Não há vagas disponíveis" | Rode o passo 5.2 (configura as vagas) ou ajuste no Dashboard |
| Fica em "Procurando rosto cadastrado…" | Pouca luz, rosto de lado ou fotos ruins no cadastro. Refaça o cadastro com boa iluminação |
| A câmera não liga | Abra o sistema por `http://localhost:8000`, não pelo IP. Feche outros programas usando a câmera |
| Depois de cadastrar o aluno, saí do operador | É esperado: o cadastro encerra a sessão do navegador. Entre de novo em `/operador/login/` |
| Mudei o código e nada mudou | `docker compose --profile simulacao up --build` |
| Dois "ESPs" respondendo | Deixe só um ligado: a página, o `simular_esp`, o Wokwi ou a placa |
