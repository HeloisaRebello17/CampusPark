# Testes do protótipo da cancela física (ADR-007): falha da cancela, entrada/saída pelo rosto,
# fechamento manual, API /api/acesso/facial/ e status da cancela.
import io
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.campuspark_usuario.models import Aluno, Operador, TipoOperador
from apps.campuspark_veiculo.models import Veiculo
from integrations.cancela import CancelaIndisponivel
from .models import AberturaCancela, ConfiguracaoEstacionamento, RegistroAcesso, StatusAcesso
from .services import AcessoNegado, AcessoService, CancelaFalhou


def _imagem():
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), "white").save(buf, "JPEG")
    return SimpleUploadedFile("quadro.jpg", buf.getvalue(), content_type="image/jpeg")


def _cancela_quebrada():
    """Cancela cujo ESP não responde (substitui integrations.cancela.Cancela no serviço)."""
    falsa = mock.MagicMock()
    falsa.return_value.abrir.side_effect = CancelaIndisponivel("A cancela nao respondeu em 5s.")
    falsa.return_value.fechar.side_effect = CancelaIndisponivel("A cancela nao respondeu em 5s.")
    return mock.patch("apps.campuspark_acesso.services.Cancela", falsa)


class Base(TestCase):
    def setUp(self):
        ConfiguracaoEstacionamento.objects.update_or_create(pk=1, defaults={"vagas_carro": 5, "vagas_moto": 5})
        self.aluno = Aluno.objects.create(
            matricula="1112223", cpf="44444444444", nome_completo="Aluna Facial",
            email_institucional="facial@catolicasc.org", senha_hash="x",
        )
        self.outro = Aluno.objects.create(
            matricula="9998887", cpf="55555555555", nome_completo="Outro Aluno",
            email_institucional="outro@catolicasc.org", senha_hash="x",
        )
        self.veiculo = Veiculo.objects.create(aluno=self.aluno, placa="FAC1A23", tipo="carro", tag_rfid="TAGF")
        Veiculo.objects.create(aluno=self.outro, placa="OUT1234", tipo="carro", tag_rfid="TAGO")
        tipo = TipoOperador.objects.create(descricao="Porteiro")
        self.operador = Operador.objects.create(
            tipo_operador=tipo, cpf="66666666666", nome_completo="Porteiro Facial",
            email="pf@catolicasc.org", senha_hash="x",
        )

    def logar(self):
        session = self.client.session
        session["operador_id"] = self.operador.id
        session.save()


class FalhaDaCancelaTest(Base):
    """Se o ESP não confirma, nada do acesso pode ficar gravado (transaction.atomic)."""

    def test_entrada_automatica_nao_grava_nada(self):
        with _cancela_quebrada(), self.assertRaisesMessage(CancelaFalhou, "nao respondeu"):
            AcessoService.validar_entrada("TAGF")
        self.assertFalse(RegistroAcesso.objects.exists())
        self.assertFalse(AberturaCancela.objects.exists())

    def test_cancela_falhou_e_acesso_negado_para_as_telas(self):
        self.assertTrue(issubclass(CancelaFalhou, AcessoNegado))

    def test_saida_automatica_mantem_veiculo_dentro(self):
        registro = AcessoService.validar_entrada("TAGF")
        with _cancela_quebrada(), self.assertRaises(CancelaFalhou):
            AcessoService.registrar_saida("TAGF")
        registro.refresh_from_db()
        self.assertEqual(registro.status, StatusAcesso.DENTRO)
        self.assertIsNone(registro.data_saida)
        self.assertEqual(AberturaCancela.objects.count(), 1)  # só a da entrada

    def test_entrada_manual_nao_grava_nada(self):
        with _cancela_quebrada(), self.assertRaises(CancelaFalhou):
            AcessoService.entrada_manual(self.operador, "VIS1234", "Palestrante", tipo="carro",
                                         nome="Fulano", documento="12345678")
        self.assertFalse(RegistroAcesso.objects.exists())

    def test_api_entrada_responde_503(self):
        self.logar()
        with _cancela_quebrada():
            resp = self.client.post(reverse("acesso-entrada"), {"tag_rfid": "TAGF"})
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(RegistroAcesso.objects.exists())

    def test_tela_mostra_erro_amigavel(self):
        self.logar()
        with _cancela_quebrada():
            resp = self.client.post(reverse("cancela"), {"acao": "simular", "tag_rfid": "TAGF", "sentido": "ENTRADA"})
        self.assertContains(resp, "Não foi possível abrir a cancela")


class TagAusenteTest(Base):
    """Antes, tag_rfid=None virava 'IS NULL' no SQL e casava com veículos sem TAG / visitantes."""

    def test_entrada_sem_tag_nao_pega_veiculo_sem_tag(self):
        Veiculo.objects.create(aluno=self.outro, placa="SEM1234", tipo="carro", tag_rfid=None)
        for tag in (None, "", "   "):
            with self.assertRaisesMessage(AcessoNegado, "Informe a TAG"):
                AcessoService.validar_entrada(tag)
        self.assertFalse(RegistroAcesso.objects.exists())

    def test_saida_sem_tag_nao_finaliza_visitante(self):
        registro, _ = AcessoService.entrada_manual(self.operador, "VIS1234", "Palestrante", tipo="carro",
                                                   nome="Fulano", documento="12345678")
        with self.assertRaises(AcessoNegado):
            AcessoService.registrar_saida(None)
        registro.refresh_from_db()
        self.assertEqual(registro.status, StatusAcesso.DENTRO)

    def test_api_saida_sem_tag(self):
        self.logar()
        resp = self.client.post(reverse("acesso-saida"), {})
        self.assertEqual(resp.status_code, 400)


class EntradaSaidaPorRostoTest(Base):
    def test_rosto_mais_tag_do_mesmo_aluno(self):
        registro = AcessoService.entrada_por_rosto(self.aluno, "TAGF")
        self.assertEqual(registro.veiculo, self.veiculo)
        self.assertIn("reconhecimento facial", AberturaCancela.objects.get().motivo)

    def test_rosto_de_outro_aluno_com_a_tag(self):
        with self.assertRaisesMessage(AcessoNegado, "não corresponde"):
            AcessoService.entrada_por_rosto(self.outro, "TAGF")
        self.assertFalse(RegistroAcesso.objects.exists())

    def test_rosto_nao_reconhecido(self):
        with self.assertRaises(AcessoNegado):
            AcessoService.entrada_por_rosto(None, "TAGF")

    def test_sem_tag_exige_configuracao(self):
        with self.assertRaisesMessage(AcessoNegado, "RN07"):
            AcessoService.entrada_por_rosto(self.aluno)
        with self.assertRaisesMessage(AcessoNegado, "RN07"):
            AcessoService.saida_por_rosto(self.aluno)

    @override_settings(ACESSO_FACIAL_SEM_TAG=True)
    def test_so_rosto_usa_unico_veiculo_e_depois_sai(self):
        registro = AcessoService.entrada_por_rosto(self.aluno)
        self.assertEqual(registro.veiculo, self.veiculo)
        with self.assertRaisesMessage(AcessoNegado, "entrada em aberto"):
            AcessoService.entrada_por_rosto(self.aluno)  # RN05
        saida = AcessoService.saida_por_rosto(self.aluno)
        self.assertEqual(saida.status, StatusAcesso.FINALIZADO)
        with self.assertRaisesMessage(AcessoNegado, "Não há entrada em aberto"):
            AcessoService.saida_por_rosto(self.aluno)  # RN06

    @override_settings(ACESSO_FACIAL_SEM_TAG=True)
    def test_so_rosto_com_dois_veiculos_pede_tag(self):
        Veiculo.objects.create(aluno=self.aluno, placa="FAC2B34", tipo="moto", tag_rfid="TAGF2")
        with self.assertRaisesMessage(AcessoNegado, "mais de um veículo"):
            AcessoService.entrada_por_rosto(self.aluno)
        # com a TAG funciona normalmente
        self.assertEqual(AcessoService.entrada_por_rosto(self.aluno, "TAGF2").veiculo.placa, "FAC2B34")

    @override_settings(ACESSO_FACIAL_SEM_TAG=True)
    def test_so_rosto_veiculo_bloqueado_ou_aluno_inativo(self):
        self.veiculo.autorizado = False
        self.veiculo.save()
        with self.assertRaisesMessage(AcessoNegado, "não possui veículo autorizado"):
            AcessoService.entrada_por_rosto(self.aluno)
        self.veiculo.autorizado = True
        self.veiculo.save()
        self.aluno.ativo = False
        self.aluno.save()
        with self.assertRaisesMessage(AcessoNegado, "não autorizado"):
            AcessoService.entrada_por_rosto(self.aluno)

    @override_settings(ACESSO_FACIAL_SEM_TAG=True)
    def test_so_rosto_respeita_lotacao(self):
        ConfiguracaoEstacionamento.objects.filter(pk=1).update(vagas_carro=0)
        with self.assertRaisesMessage(AcessoNegado, "vagas"):
            AcessoService.entrada_por_rosto(self.aluno)

    def test_saida_rosto_mais_tag_de_outro_aluno(self):
        AcessoService.validar_entrada("TAGF")
        with self.assertRaisesMessage(AcessoNegado, "não corresponde"):
            AcessoService.saida_por_rosto(self.outro, "TAGF")
        self.assertEqual(RegistroAcesso.objects.get().status, StatusAcesso.DENTRO)


class FecharCancelaTest(Base):
    def test_exige_operador_e_sentido_valido(self):
        with self.assertRaises(AcessoNegado):
            AcessoService.fechar_cancela(None, "ENTRADA")
        with self.assertRaises(AcessoNegado):
            AcessoService.fechar_cancela(self.operador, "LADO")

    def test_fecha(self):
        AcessoService.fechar_cancela(self.operador, "SAIDA")  # modo simulado: só não pode falhar

    def test_falha_vira_cancela_falhou(self):
        with _cancela_quebrada(), self.assertRaisesMessage(CancelaFalhou, "fechar"):
            AcessoService.fechar_cancela(self.operador, "ENTRADA")

    def test_tela_fechar(self):
        self.logar()
        resp = self.client.post(reverse("cancela"), {"acao": "fechar", "sentido": "ENTRADA"})
        self.assertContains(resp, "fechamento confirmado")
        with _cancela_quebrada():
            resp = self.client.post(reverse("cancela"), {"acao": "fechar", "sentido": "ENTRADA"})
        self.assertContains(resp, "Não foi possível fechar")

    def test_tela_mostra_painel_da_cancela_e_modo(self):
        self.logar()
        resp = self.client.get(reverse("cancela"))
        self.assertContains(resp, "Cancela física (ESP32)")
        self.assertContains(resp, "simulado (sem hardware)")
        self.assertContains(resp, "data-facial-auto")


@mock.patch("apps.campuspark_acesso.views.BiometriaService.reconhecer")
class AcessoFacialApiTest(Base):
    def setUp(self):
        super().setUp()
        self.url = reverse("acesso-facial")

    def post(self, **dados):
        return self.client.post(self.url, {"imagem": _imagem(), **dados})

    def test_exige_login_ou_chave(self, reconhecer):
        self.assertEqual(self.post(tag_rfid="TAGF").status_code, 403)
        reconhecer.assert_not_called()

    @override_settings(CAMPUSPARK_API_KEY="chave-da-portaria")
    def test_dispositivo_com_chave(self, reconhecer):
        reconhecer.return_value = (self.aluno, 0.8)
        resp = self.client.post(self.url, {"imagem": _imagem(), "tag_rfid": "TAGF"},
                                HTTP_X_API_KEY="chave-da-portaria")
        self.assertEqual(resp.status_code, 201)

    def test_rosto_desconhecido_nao_e_erro(self, reconhecer):
        self.logar()
        reconhecer.return_value = (None, 0.12)
        resp = self.post(tag_rfid="TAGF")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["reconhecido"])
        self.assertFalse(RegistroAcesso.objects.exists())

    def test_entrada_autorizada(self, reconhecer):
        self.logar()
        reconhecer.return_value = (self.aluno, 0.81)
        resp = self.post(tag_rfid="TAGF", sentido="ENTRADA")
        self.assertEqual(resp.status_code, 201)
        dados = resp.json()
        self.assertTrue(dados["autorizado"])
        self.assertEqual(dados["placa"], "FAC1A23")
        self.assertEqual(RegistroAcesso.objects.get().status, StatusAcesso.DENTRO)

    def test_saida_autorizada(self, reconhecer):
        self.logar()
        AcessoService.validar_entrada("TAGF")
        reconhecer.return_value = (self.aluno, 0.81)
        resp = self.post(tag_rfid="TAGF", sentido="SAIDA")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(RegistroAcesso.objects.get().status, StatusAcesso.FINALIZADO)

    def test_negado(self, reconhecer):
        self.logar()
        reconhecer.return_value = (self.outro, 0.8)
        resp = self.post(tag_rfid="TAGF")
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(resp.json()["autorizado"])
        self.assertIn("não corresponde", resp.json()["erro"])

    def test_cancela_offline_503(self, reconhecer):
        self.logar()
        reconhecer.return_value = (self.aluno, 0.8)
        with _cancela_quebrada():
            resp = self.post(tag_rfid="TAGF")
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(RegistroAcesso.objects.exists())

    def test_sentido_invalido_e_sem_imagem(self, reconhecer):
        self.logar()
        self.assertEqual(self.post(sentido="LADO").status_code, 400)
        self.assertEqual(self.client.post(self.url, {"tag_rfid": "TAGF"}).status_code, 400)
        reconhecer.assert_not_called()

    def test_nao_aceita_aluno_id_do_cliente(self, reconhecer):
        """O aluno vem do reconhecimento no servidor, mesmo que o cliente mande outro id."""
        self.logar()
        reconhecer.return_value = (self.outro, 0.8)
        resp = self.post(tag_rfid="TAGF", aluno_id=self.aluno.id)
        self.assertEqual(resp.status_code, 403)


class CancelaStatusApiTest(Base):
    def test_exige_login(self):
        self.assertEqual(self.client.get(reverse("cancela-status")).status_code, 403)

    def test_status_simulado(self):
        self.logar()
        resp = self.client.get(reverse("cancela-status"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["modo"], "simulado")

class SaidaPelaFaceComCancelaTest(Base):
    """Módulo "saída pela face" (main) junto com o reconhecimento facial e a cancela (ADR-007)."""

    def setUp(self):
        super().setUp()
        ConfiguracaoEstacionamento.objects.filter(pk=1).update(exigir_face_saida=True)
        AcessoService.validar_entrada("TAGF")

    def test_saida_so_com_tag_e_negada(self):
        self.logar()
        resp = self.client.post(reverse("acesso-saida"), {"tag_rfid": "TAGF"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("reconhecimento facial", resp.json()["erro"])
        self.assertEqual(RegistroAcesso.objects.get().status, StatusAcesso.DENTRO)

    @mock.patch("apps.campuspark_acesso.views.BiometriaService.reconhecer")
    def test_saida_pela_camera_atende_o_modulo(self, reconhecer):
        self.logar()
        reconhecer.return_value = (self.aluno, 0.8)
        resp = self.client.post(reverse("acesso-facial"),
                                {"imagem": _imagem(), "tag_rfid": "TAGF", "sentido": "SAIDA"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(RegistroAcesso.objects.get().status, StatusAcesso.FINALIZADO)

    def test_cancela_offline_na_saida_com_rosto_nao_grava(self):
        with _cancela_quebrada(), self.assertRaises(CancelaFalhou):
            AcessoService.registrar_saida("TAGF", aluno_reconhecido=self.aluno)
        self.assertEqual(RegistroAcesso.objects.get().status, StatusAcesso.DENTRO)
