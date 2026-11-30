# Testes da integracao com a cancela (modo simulado e modo MQTT com um broker falso).
import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from integrations.cancela import Cancela, CancelaIndisponivel


class _RC:
    def __init__(self, falha=False):
        self.is_failure = falha

    def __str__(self):
        return "Not authorized" if self.is_failure else "Success"


class _Msg:
    def __init__(self, topic, dados):
        self.topic = topic
        self.payload = (dados if isinstance(dados, bytes) else json.dumps(dados).encode())


class BrokerFalso:
    """Imita o paho-mqtt de forma sincrona: conecta, inscreve e responde aos comandos publicados."""

    def __init__(self, responder=None, retido=None, recusar_conexao=False, erro_conexao=None,
                 negar_inscricao=False):
        self.responder = responder          # f(comando_dict) -> lista de mensagens para o topico inscrito
        self.retido = retido                # mensagem retida entregue ao inscrever (status)
        self.recusar_conexao = recusar_conexao
        self.erro_conexao = erro_conexao
        self.negar_inscricao = negar_inscricao
        self.publicados = []
        self.inscrito = None
        self.desconectou = False

    def connect(self, host, port, keepalive=60):
        if self.erro_conexao:
            raise self.erro_conexao
        self.host, self.port = host, port

    def loop_start(self):
        self.on_connect(self, None, {}, _RC(self.recusar_conexao), None)

    def loop_stop(self):
        pass

    def disconnect(self):
        self.desconectou = True

    def subscribe(self, topico, qos=0):
        self.inscrito = topico
        self.on_subscribe(self, None, 1, [_RC(self.negar_inscricao)], None)
        if self.retido is not None:
            self.on_message(self, None, _Msg(topico, self.retido))

    def publish(self, topico, payload, qos=0):
        comando = json.loads(payload)
        self.publicados.append((topico, comando))
        for resposta in (self.responder(comando) if self.responder else []):
            self.on_message(self, None, _Msg(self.inscrito, resposta))


MQTT = dict(CANCELA_MODO="mqtt", MQTT_HOST="broker.teste", MQTT_PORT=8883,
            MQTT_TOPICO_BASE="campuspark/teste", CANCELA_TIMEOUT=0.2)


def ack_ok(comando):
    return [{"id": comando["id"], "ok": True, "estado": "ABERTA" if comando["acao"] == "abrir" else "FECHADA"}]


class CancelaSimuladaTest(SimpleTestCase):
    @override_settings(CANCELA_MODO="simulado")
    def test_abrir_e_fechar_simulado(self):
        with mock.patch("builtins.print") as p:
            self.assertTrue(Cancela().abrir("motivo x", "SAIDA")["ok"])
            self.assertEqual(Cancela().fechar("ENTRADA")["estado"], "FECHADA")
        self.assertIn("motivo x", p.call_args_list[0].args[0])

    def test_modo_invalido(self):
        with self.assertRaises(CancelaIndisponivel):
            Cancela("bluetooth")

    @override_settings(CANCELA_MODO="simulado")
    def test_sentido_invalido(self):
        with self.assertRaises(CancelaIndisponivel):
            Cancela().abrir("x", "LADO")

    @override_settings(CANCELA_MODO="simulado")
    def test_status_simulado(self):
        self.assertEqual(Cancela().status()["modo"], "simulado")


@override_settings(**MQTT)
class CancelaMqttTest(SimpleTestCase):
    def _cancela(self, broker):
        c = Cancela()
        c._novo_cliente = lambda: broker
        return c

    def test_abrir_publica_comando_e_aceita_ack_do_mesmo_id(self):
        broker = BrokerFalso(responder=ack_ok)
        resposta = self._cancela(broker).abrir("Entrada ABC1234", "ENTRADA")
        topico, comando = broker.publicados[0]
        self.assertEqual(topico, "campuspark/teste/cmd")
        self.assertEqual(broker.inscrito, "campuspark/teste/ack")
        self.assertEqual((comando["acao"], comando["sentido"]), ("abrir", "ENTRADA"))
        self.assertEqual(resposta["estado"], "ABERTA")
        self.assertTrue(broker.desconectou)

    def test_fechar(self):
        broker = BrokerFalso(responder=ack_ok)
        self._cancela(broker).fechar("SAIDA")
        self.assertEqual(broker.publicados[0][1]["acao"], "fechar")

    def test_ack_de_outro_comando_e_ignorado_e_da_timeout(self):
        broker = BrokerFalso(responder=lambda c: [{"id": "outro", "ok": True}])
        with self.assertRaisesMessage(CancelaIndisponivel, "nao respondeu"):
            self._cancela(broker).abrir()

    def test_sem_resposta_da_timeout(self):
        with self.assertRaises(CancelaIndisponivel):
            self._cancela(BrokerFalso()).abrir()

    def test_mensagem_invalida_e_ignorada(self):
        broker = BrokerFalso(responder=lambda c: [b"nao-e-json", {"id": c["id"], "ok": True}])
        self.assertTrue(self._cancela(broker).abrir()["ok"])

    def test_esp_recusa_comando(self):
        broker = BrokerFalso(responder=lambda c: [{"id": c["id"], "ok": False, "erro": "obstaculo sob a cancela"}])
        with self.assertRaisesMessage(CancelaIndisponivel, "obstaculo"):
            self._cancela(broker).fechar()

    def test_credencial_recusada(self):
        with self.assertRaisesMessage(CancelaIndisponivel, "usuario e senha"):
            self._cancela(BrokerFalso(recusar_conexao=True)).abrir()

    def test_inscricao_negada(self):
        with self.assertRaisesMessage(CancelaIndisponivel, "permissao"):
            self._cancela(BrokerFalso(negar_inscricao=True)).abrir()

    def test_broker_inacessivel(self):
        with self.assertRaisesMessage(CancelaIndisponivel, "conectar ao broker"):
            self._cancela(BrokerFalso(erro_conexao=OSError("Name or service not known"))).abrir()

    @override_settings(MQTT_USUARIO="servidor", MQTT_SENHA="segredo", MQTT_TLS=True)
    def test_cliente_real_configurado_com_tls_e_credenciais(self):
        cliente = Cancela()._novo_cliente()  # nao conecta: so monta o cliente paho
        self.assertEqual(cliente.username, "servidor")
        self.assertIsNotNone(cliente._ssl_context)

    @override_settings(MQTT_HOST="")
    def test_sem_host_configurado(self):
        with self.assertRaisesMessage(CancelaIndisponivel, "MQTT_HOST"):
            Cancela().abrir()

    def test_status_le_mensagem_retida(self):
        broker = BrokerFalso(retido={"online": True, "entrada": "FECHADA", "rssi": -60})
        status = self._cancela(broker).status()
        self.assertEqual(broker.inscrito, "campuspark/teste/status")
        self.assertTrue(status["online"])
        self.assertEqual(status["modo"], "mqtt")

    def test_status_com_esp_offline(self):
        status = self._cancela(BrokerFalso(retido={"online": False})).status()
        self.assertFalse(status["online"])

    def test_status_sem_broker_nao_levanta_excecao(self):
        status = self._cancela(BrokerFalso(erro_conexao=OSError("sem rede"))).status()
        self.assertFalse(status["online"])
        self.assertIn("sem rede", status["erro"])
