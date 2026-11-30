# TAG RFID na tela "Editar Veículo" do operador administrador.
from django.test import TestCase
from django.urls import reverse

from apps.campuspark_usuario.models import Aluno, Operador, TipoOperador
from apps.campuspark_veiculo.models import Veiculo


class EditarTagRfidTest(TestCase):
    def setUp(self):
        aluno = Aluno.objects.create(matricula="1231231", cpf="12312312312", nome_completo="Aluna TAG",
                                     email_institucional="tag@catolicasc.org", senha_hash="x")
        self.veiculo = Veiculo.objects.create(aluno=aluno, placa="TAG1A23", tipo="carro", modelo="Gol")
        self.outro = Veiculo.objects.create(aluno=aluno, placa="OUT1B23", tipo="moto", tag_rfid="TAG999")
        tipo = TipoOperador.objects.create(descricao="Administrador")
        operador = Operador.objects.create(tipo_operador=tipo, cpf="98798798798", nome_completo="Admin",
                                           email="adm@catolicasc.org", senha_hash="x")
        session = self.client.session
        session["operador_id"] = operador.id
        session.save()
        self.url = reverse("editar-veiculo", args=[self.veiculo.id])

    def post(self, **extra):
        dados = {"placa": "TAG1A23", "tipo": "carro", "modelo": "Gol", "autorizado": "on"}
        dados.update(extra)
        return self.client.post(self.url, dados)

    def test_tela_mostra_campo(self):
        self.assertContains(self.client.get(self.url), 'name="tag_rfid"')

    def test_define_tag(self):
        self.post(tag_rfid="  TAG001 ")
        self.veiculo.refresh_from_db()
        self.assertEqual(self.veiculo.tag_rfid, "TAG001")

    def test_mantem_maiusculas_e_minusculas(self):
        self.post(tag_rfid="Tag-a1")
        self.veiculo.refresh_from_db()
        self.assertEqual(self.veiculo.tag_rfid, "Tag-a1")

    def test_vazio_remove_tag_como_null(self):
        self.post(tag_rfid="TAG001")
        self.post(tag_rfid="")
        self.veiculo.refresh_from_db()
        self.assertIsNone(self.veiculo.tag_rfid)

    def test_post_sem_o_campo_nao_apaga_tag(self):
        self.post(tag_rfid="TAG001")
        self.post()  # formulário antigo, sem tag_rfid
        self.veiculo.refresh_from_db()
        self.assertEqual(self.veiculo.tag_rfid, "TAG001")

    def test_tag_duplicada(self):
        resp = self.post(tag_rfid="TAG999")
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "já está associada", status_code=400)
        self.veiculo.refresh_from_db()
        self.assertIsNone(self.veiculo.tag_rfid)

    def test_tag_invalida(self):
        resp = self.post(tag_rfid="TAG 001;")
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "TAG RFID inválida", status_code=400)

    def test_tag_antiga_fora_do_padrao_nao_bloqueia_edicao(self):
        Veiculo.objects.filter(pk=self.veiculo.pk).update(tag_rfid="TAG ANTIGA")
        self.post(tag_rfid="TAG ANTIGA", modelo="Gol G5")
        self.veiculo.refresh_from_db()
        self.assertEqual(self.veiculo.modelo, "Gol G5")
