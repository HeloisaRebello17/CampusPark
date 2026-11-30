# cancela.py
# Comunicacao com a cancela fisica (ADR-004, ADR-007).
#
# Dois modos, escolhidos por CANCELA_MODO no .env:
#   - "simulado" (padrao): so escreve no console/log. E o que roda nos testes e no CI.
#   - "mqtt": manda o comando para o ESP32 por um broker MQTT na nuvem (ex.: HiveMQ Cloud).
#     O servidor e o ESP so fazem conexoes de SAIDA ate o broker, entao funcionam em redes
#     diferentes (o servidor pode continuar em localhost, o ESP em qualquer Wi-Fi).
#
# Topicos (MQTT_TOPICO_BASE = "campuspark/cancela" por padrao):
#   <base>/cmd     servidor -> ESP   {"id": "...", "acao": "abrir"|"fechar", "sentido": "ENTRADA"|"SAIDA",
#                                     "info": "texto curto p/ display (opcional, o firmware ignora)"}
#   <base>/ack     ESP -> servidor   {"id": "...", "ok": true|false, "estado": "ABERTA"|"FECHADA", "erro": "..."}
#   <base>/status  ESP (retain)      {"online": true|false, "entrada": "...", "saida": "...", ...}
#
# Abrir/fechar so retornam depois que o ESP confirma (ack com o mesmo id). Sem confirmacao
# dentro de CANCELA_TIMEOUT segundos, levanta CancelaIndisponivel -- o AcessoService chama a
# cancela dentro de transaction.atomic(), entao nesse caso o acesso NAO fica gravado.

import json
import logging
import ssl
import threading
import uuid

from django.conf import settings

logger = logging.getLogger("campuspark.cancela")

SENTIDOS = ("ENTRADA", "SAIDA")


class CancelaIndisponivel(Exception):
    """A cancela nao confirmou o comando (ESP desligado, broker fora, credencial errada, timeout...)."""


def _cfg(nome, padrao=None):
    return getattr(settings, nome, padrao)


class Cancela:
    """Interface unica da cancela. Uso: Cancela().abrir(motivo, sentido) / .fechar(sentido) / .status()."""

    def __init__(self, modo: str | None = None):
        self.modo = (modo or _cfg("CANCELA_MODO", "simulado") or "simulado").strip().lower()
        if self.modo not in ("simulado", "mqtt"):
            raise CancelaIndisponivel(f"CANCELA_MODO invalido: '{self.modo}'. Use 'simulado' ou 'mqtt'.")

    # ---------------- API publica ----------------

    def abrir(self, motivo: str = "", sentido: str = "ENTRADA") -> dict:
        sentido = self._validar_sentido(sentido)
        if self.modo == "simulado":
            print(f"[CANCELA] Abrindo cancela. {motivo}".strip())
            return {"ok": True, "estado": "ABERTA", "sentido": sentido, "simulado": True}
        resposta = self._enviar_comando("abrir", sentido, info=motivo)
        logger.info("Cancela %s aberta pelo ESP. %s", sentido, motivo)
        return resposta

    def fechar(self, sentido: str = "ENTRADA") -> dict:
        sentido = self._validar_sentido(sentido)
        if self.modo == "simulado":
            print(f"[CANCELA] Fechando cancela ({sentido}).")
            return {"ok": True, "estado": "FECHADA", "sentido": sentido, "simulado": True}
        resposta = self._enviar_comando("fechar", sentido)
        logger.info("Cancela %s fechada pelo ESP.", sentido)
        return resposta

    def status(self) -> dict:
        """Ultimo status publicado pelo ESP (mensagem retida no broker). Nunca levanta excecao:
        em caso de falha retorna {"online": False, "erro": "..."} para a tela mostrar."""
        if self.modo == "simulado":
            return {"online": True, "modo": "simulado", "entrada": "FECHADA", "saida": "FECHADA"}
        try:
            dados = self._ler_status()
        except CancelaIndisponivel as e:
            return {"online": False, "modo": "mqtt", "erro": str(e)}
        dados.setdefault("online", False)
        dados["modo"] = "mqtt"
        return dados

    # ---------------- internos ----------------

    @staticmethod
    def _validar_sentido(sentido: str) -> str:
        sentido = (sentido or "ENTRADA").upper()
        if sentido not in SENTIDOS:
            raise CancelaIndisponivel(f"Sentido invalido para a cancela: '{sentido}'.")
        return sentido

    @staticmethod
    def _topico(sufixo: str) -> str:
        base = (_cfg("MQTT_TOPICO_BASE", "campuspark/cancela") or "campuspark/cancela").strip("/")
        return f"{base}/{sufixo}"

    def _novo_cliente(self, prefixo_id: str = "campuspark-servidor"):
        """Cria o cliente MQTT ja configurado (credenciais + TLS). Separado para os testes mockarem.
        Tambem usado pelo comando simular_esp (ESP32 simulado)."""
        host = _cfg("MQTT_HOST", "")
        if not host:
            raise CancelaIndisponivel("Cancela em modo MQTT, mas MQTT_HOST nao esta configurado no .env.")
        try:
            import paho.mqtt.client as mqtt
        except ImportError as e:  # pragma: no cover - dependencia listada em requirements.txt
            raise CancelaIndisponivel("Biblioteca paho-mqtt nao instalada (pip install -r requirements.txt).") from e

        cliente = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"{prefixo_id}-{uuid.uuid4().hex[:12]}",
            protocol=mqtt.MQTTv311,
        )
        usuario = _cfg("MQTT_USUARIO", "")
        if usuario:
            cliente.username_pw_set(usuario, _cfg("MQTT_SENHA", ""))
        if _cfg("MQTT_TLS", True):
            # CERT_REQUIRED + CAs do sistema: valida o certificado do broker (Let's Encrypt no HiveMQ).
            cliente.tls_set(cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
        cliente.connect_timeout = float(_cfg("CANCELA_TIMEOUT", 5))
        return cliente

    def _conversar(self, topico_escuta: str, ao_inscrever, aceitar_mensagem, msg_timeout: str = "") -> dict:
        """Conecta, inscreve em 'topico_escuta', chama ao_inscrever(cliente) e espera a primeira
        mensagem que aceitar_mensagem(dados) aprovar. Retorna os dados dessa mensagem."""
        timeout = float(_cfg("CANCELA_TIMEOUT", 5))
        cliente = self._novo_cliente()
        pronto = threading.Event()
        resultado: dict = {}
        falha: dict = {}

        def on_connect(c, userdata, flags, reason_code, properties):
            if reason_code.is_failure:
                falha["erro"] = f"Broker MQTT recusou a conexao ({reason_code}). Confira usuario e senha."
                pronto.set()
                return
            c.subscribe(topico_escuta, qos=1)

        def on_subscribe(c, userdata, mid, reason_code_list, properties):
            if any(rc.is_failure for rc in reason_code_list):
                falha["erro"] = "Broker MQTT negou a inscricao no topico (permissao da credencial)."
                pronto.set()
                return
            try:
                ao_inscrever(c)
            except Exception as e:  # noqa: BLE001 - qualquer erro de publicacao vira indisponibilidade
                falha["erro"] = f"Falha ao publicar o comando: {e}"
                pronto.set()

        def on_message(c, userdata, msg):
            try:
                dados = json.loads(msg.payload.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                logger.warning("Mensagem MQTT invalida ignorada em %s", msg.topic)
                return
            if isinstance(dados, dict) and aceitar_mensagem(dados):
                resultado.update(dados)
                pronto.set()

        cliente.on_connect = on_connect
        cliente.on_subscribe = on_subscribe
        cliente.on_message = on_message

        try:
            cliente.connect(_cfg("MQTT_HOST"), int(_cfg("MQTT_PORT", 8883)), keepalive=30)
        except (OSError, ssl.SSLError, ValueError) as e:
            raise CancelaIndisponivel(f"Nao foi possivel conectar ao broker MQTT: {e}") from e

        cliente.loop_start()
        try:
            confirmou = pronto.wait(timeout)
        finally:
            try:
                cliente.disconnect()
            finally:
                cliente.loop_stop()

        if falha:
            raise CancelaIndisponivel(falha["erro"])
        if not confirmou:
            raise CancelaIndisponivel(
                msg_timeout
                or f"A cancela nao respondeu em {timeout:.0f}s. Verifique se o ESP32 esta ligado e conectado."
            )
        return resultado

    def _enviar_comando(self, acao: str, sentido: str, info: str = "") -> dict:
        comando_id = uuid.uuid4().hex
        comando = {"id": comando_id, "acao": acao, "sentido": sentido}
        if info:
            comando["info"] = info[:80]  # so para exibir (cancela virtual); o firmware ignora
        payload = json.dumps(comando)

        def publicar(cliente):
            cliente.publish(self._topico("cmd"), payload, qos=1)

        resposta = self._conversar(
            self._topico("ack"), publicar, lambda dados: dados.get("id") == comando_id,
        )
        if not resposta.get("ok"):
            raise CancelaIndisponivel(f"A cancela recusou o comando: {resposta.get('erro') or 'erro desconhecido'}.")
        return resposta

    def _ler_status(self) -> dict:
        # O status e publicado com retain: o broker entrega a ultima mensagem assim que inscrevemos.
        return self._conversar(
            self._topico("status"), lambda cliente: None, lambda dados: "online" in dados,
            msg_timeout="Nenhum status do ESP32 no broker: ele ainda nao conectou ou o MQTT_TOPICO_BASE esta diferente.",
        )
