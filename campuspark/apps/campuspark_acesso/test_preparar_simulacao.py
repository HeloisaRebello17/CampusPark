from io import StringIO

from django.contrib.auth.hashers import check_password
from django.core.management import CommandError, call_command
from django.test import TestCase

from apps.campuspark_usuario.models import Aluno, Operador
from apps.campuspark_veiculo.models import Veiculo
from .models import ConfiguracaoEstacionamento


class PrepararSimulacaoTest(TestCase):
    def rodar(self, *args):
        call_command("preparar_simulacao", *args, stdout=StringIO())

    def test_cria_operador_admin_e_vagas(self):
        self.rodar("--cpf", "123.456.789-01", "--senha", "segredo1", "--vagas-carro", "7")
        op = Operador.objects.get(cpf="12345678901")
        self.assertTrue(op.is_administrador)
        self.assertTrue(check_password("segredo1", op.senha_hash))
        self.assertEqual(ConfiguracaoEstacionamento.obter().vagas_carro, 7)

    def test_rodar_de_novo_atualiza(self):
        self.rodar("--cpf", "12345678901", "--senha", "segredo1")
        self.rodar("--cpf", "12345678901", "--senha", "outrasenha")
        self.assertEqual(Operador.objects.count(), 1)
        self.assertTrue(check_password("outrasenha", Operador.objects.get().senha_hash))

    def test_associa_tag(self):
        aluno = Aluno.objects.create(matricula="1112223", cpf="11122233344", nome_completo="A",
                                     email_institucional="a@catolicasc.org", senha_hash="x")
        Veiculo.objects.create(aluno=aluno, placa="ABC1D23", tipo="carro")
        self.rodar("--cpf", "12345678901", "--senha", "segredo1", "--placa", "abc-1d23", "--tag", "TAG001")
        self.assertEqual(Veiculo.objects.get().tag_rfid, "TAG001")

    def test_validacoes(self):
        for args in (["--cpf", "123", "--senha", "segredo1"],
                     ["--cpf", "12345678901", "--senha", "123"],
                     ["--cpf", "12345678901", "--senha", "segredo1", "--placa", "ABC1D23"],
                     ["--cpf", "12345678901", "--senha", "segredo1", "--placa", "ZZZ9Z99", "--tag", "T1"]):
            with self.assertRaises(CommandError):
                self.rodar(*args)
        # placa inexistente: nada fica gravado (tudo numa transação)
        self.assertFalse(Operador.objects.exists())
