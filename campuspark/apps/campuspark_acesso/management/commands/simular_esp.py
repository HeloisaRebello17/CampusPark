# Uso (com CANCELA_MODO=mqtt e o broker configurado no .env):
#   python manage.py simular_esp
#   python manage.py simular_esp --duas-cancelas --tempo-aberta 8
#   python manage.py simular_esp --recusar      (responde "nao" a todo comando)
#   python manage.py simular_esp --sem-resposta (recebe e nao confirma: testa o timeout)
#
# No Docker: docker compose exec web python manage.py simular_esp
#
# Simula o ESP32 da cancela (hardware/esp32_cancela) com o MESMO protocolo MQTT:
# recebe <base>/cmd, responde <base>/ack, publica <base>/status (retido) e deixa o
# Last Will {"online": false}. Serve para testar o sistema inteiro sem a placa.
# Ctrl+C encerra (e a tela do operador passa a mostrar a cancela offline).

import json
import threading
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from integrations.cancela import Cancela, CancelaIndisponivel


class Command(BaseCommand):
    help = "Simula o ESP32 da cancela (mesmo protocolo MQTT do firmware), para testar sem hardware."

    def add_arguments(self, parser):
        parser.add_argument("--usuario", help="Credencial MQTT do ESP (padrao: MQTT_USUARIO do .env).")
        parser.add_argument("--senha", help="Senha da credencial MQTT do ESP (padrao: MQTT_SENHA do .env).")
        parser.add_argument("--tempo-aberta", type=float, default=5, help="Segundos ate fechar sozinha (padrao 5).")
        parser.add_argument("--duas-cancelas", action="store_true", help="Entrada e saida com cancelas separadas.")
        parser.add_argument("--recusar", action="store_true", help="Responde ok=false a todo comando.")
        parser.add_argument("--sem-resposta", action="store_true", help="Nao envia o ack (o servidor da timeout).")

    def handle(self, *args, **opts):
        if not settings.MQTT_HOST:
            raise CommandError("Configure MQTT_HOST (e usuario/senha) no .env antes de simular o ESP.")

        base = settings.MQTT_TOPICO_BASE.strip("/")
        t_cmd, t_ack, t_status = f"{base}/cmd", f"{base}/ack", f"{base}/status"
        self.duas = opts["duas_cancelas"]
        self.tempo_aberta = opts["tempo_aberta"]
        self.estado = {"ENTRADA": {"aberta": False, "ate": 0.0}, "SAIDA": {"aberta": False, "ate": 0.0}}
        self.trava = threading.Lock()
        ultimo = {"id": None, "ok": True}

        try:
            cliente = Cancela("mqtt")._novo_cliente(prefixo_id="campuspark-esp-simulado")
        except CancelaIndisponivel as e:
            raise CommandError(str(e))
        if opts["usuario"]:
            cliente.username_pw_set(opts["usuario"], opts["senha"] or "")
        cliente.will_set(t_status, json.dumps({"online": False}), qos=1, retain=True)

        def publicar_status():
            dados = {"online": True, "entrada": self._txt("ENTRADA"), "duas_cancelas": self.duas,
                     "rssi": -50, "ip": "simulado", "simulado": True}
            if self.duas:
                dados["saida"] = self._txt("SAIDA")
            cliente.publish(t_status, json.dumps(dados), qos=1, retain=True)

        def ack(cmd_id, ok, sentido, erro=None):
            dados = {"id": cmd_id, "ok": ok, "sentido": sentido, "estado": self._txt(sentido)}
            if erro:
                dados["erro"] = erro
            cliente.publish(t_ack, json.dumps(dados), qos=1)

        def on_connect(c, userdata, flags, reason_code, properties):
            if reason_code.is_failure:
                self.stderr.write(f"Broker recusou a conexao: {reason_code}. Confira usuario e senha.")
                return
            c.subscribe(t_cmd, qos=1)
            publicar_status()
            self.stdout.write(self.style.SUCCESS(f"ESP simulado ONLINE em {settings.MQTT_HOST} | topico {base}"))
            self._desenhar()

        def on_message(c, userdata, msg):
            try:
                cmd = json.loads(msg.payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.stderr.write("Comando invalido (nao e JSON), ignorado.")
                return
            cmd_id, acao = cmd.get("id", ""), cmd.get("acao", "")
            sentido = cmd.get("sentido", "ENTRADA")
            if not cmd_id:
                return
            if cmd_id == ultimo["id"]:  # QoS 1 pode repetir: so confirma de novo
                ack(cmd_id, ultimo["ok"], sentido)
                return
            self.stdout.write(f"[{time.strftime('%H:%M:%S')}] comando: {acao} {sentido}")
            if opts["sem_resposta"]:
                self.stdout.write(self.style.WARNING("  (--sem-resposta) nao vou confirmar."))
                return
            if opts["recusar"]:
                ultimo.update(id=cmd_id, ok=False)
                ack(cmd_id, False, sentido, "recusado pelo simulador (--recusar)")
                return
            if sentido not in ("ENTRADA", "SAIDA") or acao not in ("abrir", "fechar"):
                ultimo.update(id=cmd_id, ok=False)
                ack(cmd_id, False, sentido, "comando invalido")
                return
            with self.trava:
                chave = self._chave(sentido)
                if acao == "abrir":
                    self.estado[chave].update(aberta=True, ate=time.time() + self.tempo_aberta)
                else:
                    self.estado[chave]["aberta"] = False
            ultimo.update(id=cmd_id, ok=True)
            ack(cmd_id, True, sentido)
            publicar_status()
            self._desenhar()

        cliente.on_connect = on_connect
        cliente.on_message = on_message
        try:
            cliente.connect(settings.MQTT_HOST, settings.MQTT_PORT, keepalive=30)
        except OSError as e:
            raise CommandError(f"Nao foi possivel conectar ao broker: {e}")

        cliente.loop_start()
        self.stdout.write("Ctrl+C para desligar o ESP simulado.")
        proximo_status = time.time() + 30
        try:
            while True:
                time.sleep(0.2)
                fechou = False
                with self.trava:
                    for dados in self.estado.values():
                        if dados["aberta"] and time.time() >= dados["ate"]:
                            dados["aberta"] = False
                            fechou = True
                if fechou:
                    self.stdout.write(f"[{time.strftime('%H:%M:%S')}] fechamento automatico")
                    publicar_status()
                    self._desenhar()
                if time.time() >= proximo_status:
                    publicar_status()
                    proximo_status = time.time() + 30
        except KeyboardInterrupt:
            pass
        finally:
            cliente.publish(t_status, json.dumps({"online": False}), qos=1, retain=True).wait_for_publish(3)
            cliente.disconnect()
            cliente.loop_stop()
            self.stdout.write("ESP simulado desligado (status offline publicado).")

    def _chave(self, sentido):
        return "SAIDA" if self.duas and sentido == "SAIDA" else "ENTRADA"

    def _txt(self, sentido):
        return "ABERTA" if self.estado[self._chave(sentido)]["aberta"] else "FECHADA"

    def _desenhar(self):
        def braco(aberta):
            return "  |\n  |\n  |__ ABERTA  (LED verde)" if aberta else "  ======== FECHADA (LED vermelho)"
        self.stdout.write(f"  ENTRADA:\n{braco(self.estado['ENTRADA']['aberta'])}")
        if self.duas:
            self.stdout.write(f"  SAIDA:\n{braco(self.estado['SAIDA']['aberta'])}")
