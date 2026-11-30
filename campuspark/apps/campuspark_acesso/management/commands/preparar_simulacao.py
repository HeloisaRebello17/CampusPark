# Uso (no Docker):
#   docker compose exec web python manage.py preparar_simulacao --cpf 12345678901 --senha minhasenha
#   docker compose exec web python manage.py preparar_simulacao --cpf 12345678901 --senha minhasenha --placa ABC1D23 --tag TAG001
#
# Deixa o banco pronto para testar a cancela:
#   - cria (ou atualiza) um operador ADMINISTRADOR para entrar em /operador/login/;
#   - configura as vagas (com 0 vagas toda entrada e negada);
#   - opcionalmente associa uma TAG RFID ao veiculo da placa informada.
# O aluno (com as fotos do rosto) e o veiculo continuam sendo cadastrados pela tela /cadastro/.
# Pode rodar de novo sem problema: so atualiza o que ja existe.

import re

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.campuspark_acesso.models import ConfiguracaoEstacionamento
from apps.campuspark_usuario.models import Operador, TipoOperador
from apps.campuspark_veiculo.models import Veiculo
from apps.campuspark_veiculo.validators import TAG_REGEX, validar_tag_unica


class Command(BaseCommand):
    help = "Cria o operador administrador, configura vagas e (opcional) a TAG de um veiculo para a simulacao."

    def add_arguments(self, parser):
        parser.add_argument("--cpf", required=True, help="CPF do operador (login em /operador/login/).")
        parser.add_argument("--senha", required=True, help="Senha do operador (minimo 6 caracteres).")
        parser.add_argument("--nome", default="Administrador da Simulacao", help="Nome do operador.")
        parser.add_argument("--email", default="admin.simulacao@catolicasc.org", help="E-mail do operador.")
        parser.add_argument("--vagas-carro", type=int, default=10)
        parser.add_argument("--vagas-moto", type=int, default=10)
        parser.add_argument("--placa", help="Placa do veiculo (ja cadastrado) que vai receber a TAG.")
        parser.add_argument("--tag", help="TAG RFID para o veiculo da --placa (ex.: TAG001).")

    def handle(self, *args, **o):
        cpf = re.sub(r"\D", "", o["cpf"])
        if len(cpf) != 11:
            raise CommandError("O CPF deve ter 11 numeros.")
        if len(o["senha"]) < 6:
            raise CommandError("A senha deve ter pelo menos 6 caracteres.")
        if o["vagas_carro"] < 0 or o["vagas_moto"] < 0:
            raise CommandError("As vagas nao podem ser negativas.")
        if bool(o["placa"]) != bool(o["tag"]):
            raise CommandError("Informe --placa e --tag juntos.")

        banco = settings.DATABASES["default"]
        self.stdout.write(f"Banco de dados: {banco.get('HOST')}/{banco.get('NAME')}")

        with transaction.atomic():
            tipo, _ = TipoOperador.objects.get_or_create(descricao="Administrador")
            operador, criado = Operador.objects.update_or_create(
                cpf=cpf,
                defaults={
                    "tipo_operador": tipo,
                    "nome_completo": o["nome"],
                    "email": o["email"],
                    "senha_hash": make_password(o["senha"]),
                    "ativo": True,
                },
            )

            config = ConfiguracaoEstacionamento.obter()
            config.vagas_carro, config.vagas_moto = o["vagas_carro"], o["vagas_moto"]
            config.save(update_fields=["vagas_carro", "vagas_moto"])

            veiculo = None
            if o["placa"]:
                placa = re.sub(r"[^A-Za-z0-9]", "", o["placa"]).upper()
                tag = o["tag"].strip()
                veiculo = Veiculo.objects.select_related("aluno").filter(placa=placa).first()
                if veiculo is None:
                    raise CommandError(
                        f"Veiculo {placa} nao encontrado. Cadastre o aluno e o veiculo em /cadastro/ primeiro."
                    )
                if not TAG_REGEX.match(tag):
                    raise CommandError("TAG invalida: use ate 30 letras, numeros, hifen ou sublinhado.")
                try:
                    validar_tag_unica(tag, veiculo_id=veiculo.pk)
                except ValidationError as e:
                    raise CommandError(" ".join(e.messages))
                veiculo.tag_rfid = tag
                veiculo.save(update_fields=["tag_rfid"])

        self.stdout.write(self.style.SUCCESS(
            f"Operador administrador {'criado' if criado else 'atualizado'}: CPF {cpf} "
            f"(entre em http://localhost:8000/operador/login/)."
        ))
        self.stdout.write(self.style.SUCCESS(f"Vagas: {config.vagas_carro} carro / {config.vagas_moto} moto."))
        if veiculo:
            self.stdout.write(self.style.SUCCESS(
                f"TAG {veiculo.tag_rfid} associada ao veiculo {veiculo.placa} ({veiculo.aluno.nome_completo})."
            ))
