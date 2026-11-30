from apps.campuspark_usuario.models import Aluno
from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils import timezone
from django.views import View
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from apps.campuspark_biometria.services import BiometriaService, RostoNaoDetectado
from apps.campuspark_veiculo.models import TipoVeiculo
from core.exportacao import ExportacaoBloqueada, ip_do_request, registrar_exportacao
from core.permissions import (
    operador_login_required, administrador_required, OperadorAutenticado, DispositivoAutorizado,
)
from .historico import COLUNAS_OPERADOR, filtrar_registros, formatar_permanencia, resposta_csv
from .services import (
    AcessoService, AcessoNegado, CancelaFalhou, anunciar_rosto, anunciar_acesso, vagas_ocupadas,
)
from .serializers import AcessoFacialSerializer, RegistroAcessoSerializer
from .models import (
    RegistroAcesso, StatusAcesso, ConfiguracaoEstacionamento,
    AberturaCancela, SentidoAbertura,
)


@method_decorator(operador_login_required, name="dispatch")
class DashboardView(View):
    """Tela inicial: vagas, veículos dentro do estacionamento e histórico de acessos (RF10, RF12)."""

    template_name = "operador/dashboard.html"

    def get(self, request):
        config = ConfiguracaoEstacionamento.obter()
        carros_dentro = vagas_ocupadas(TipoVeiculo.CARRO)
        motos_dentro = vagas_ocupadas(TipoVeiculo.MOTO)
        historico = (
            RegistroAcesso.objects
            .select_related("veiculo", "veiculo__aluno", "operador")
            .order_by("-data_entrada")[:10]
        )
        context = {
            "operador": request.operador,
            "secao": "dashboard",
            "config": config,
            "carros_dentro": carros_dentro,
            "motos_dentro": motos_dentro,
            "vagas_carro_livres": max(config.vagas_carro - carros_dentro, 0),
            "vagas_moto_livres": max(config.vagas_moto - motos_dentro, 0),
            "historico": historico,
        }
        return render(request, self.template_name, context)


def _historico_filtrado(request):
    registros = (
        RegistroAcesso.objects
        .select_related("veiculo", "veiculo__aluno", "operador")
        .order_by("-data_entrada")
    )
    return filtrar_registros(registros, request.GET)


@method_decorator(operador_login_required, name="dispatch")
class HistoricoAcessosView(View):
    """Histórico completo de acessos com filtros (RF10, RF12)."""

    template_name = "operador/historico.html"

    def get(self, request):
        registros, filtros, erros = _historico_filtrado(request)
        pagina = Paginator(registros, 25).get_page(request.GET.get("pagina"))
        for registro in pagina:
            registro.permanencia_formatada = formatar_permanencia(registro.permanencia)

        # Mesma query string (sem a página) para a paginação e a exportação.
        params = request.GET.copy()
        params.pop("pagina", None)

        return render(request, self.template_name, {
            "operador": request.operador,
            "secao": "historico",
            "pagina": pagina,
            "paginas": pagina.paginator.get_elided_page_range(pagina.number, on_each_side=2, on_ends=1),
            "filtros": filtros,
            "erros": erros,
            "query_filtros": params.urlencode(),
            "status_choices": StatusAcesso.choices,
            "tipo_choices": TipoVeiculo.choices,
        })


@method_decorator(operador_login_required, name="dispatch")
class ExportarHistoricoView(View):
    """Exporta em CSV o histórico com os mesmos filtros da tela."""

    def get(self, request):
        try:
            registrar_exportacao(
                "operador", request.operador.pk, ip_do_request(request),
                f"historico ?{request.GET.urlencode()}",
            )
        except ExportacaoBloqueada as e:
            messages.warning(request, e.como_html())
            destino = reverse("historico-acessos")
            if request.GET:
                destino += f"?{request.GET.urlencode()}"
            return redirect(destino)

        registros, _, _ = _historico_filtrado(request)
        nome = f"historico_acessos_{timezone.localtime():%Y%m%d_%H%M}.csv"
        return resposta_csv(registros, nome, COLUNAS_OPERADOR)


@method_decorator(administrador_required, name="dispatch")
class AtualizarVagasView(View):
    """Atualiza a capacidade máxima de vagas (carro/moto) — restrito a Administrador (RF15)."""

    def post(self, request):
        config = ConfiguracaoEstacionamento.obter()
        try:
            vagas_carro = int(request.POST.get("vagas_carro", ""))
            vagas_moto = int(request.POST.get("vagas_moto", ""))
            if vagas_carro < 0 or vagas_moto < 0:
                raise ValueError
        except ValueError:
            messages.error(request, "Informe valores numéricos válidos para as vagas.")
            return redirect("dashboard")

        config.vagas_carro = vagas_carro
        config.vagas_moto = vagas_moto
        config.save(update_fields=["vagas_carro", "vagas_moto"])
        messages.success(request, "Capacidade do estacionamento atualizada com sucesso.")
        return redirect("dashboard")


@method_decorator(operador_login_required, name="dispatch")
class CancelaView(View):
    """Controle da cancela: simulação da liberação automática (TAG + rosto), entrada/saída manual
    pelo operador (aluno cadastrado ou visitante), abertura avulsa e histórico das aberturas."""

    template_name = "operador/cancela.html"

    def _contexto(self, request, **extra):
        aberturas = (
            AberturaCancela.objects
            .select_related("veiculo", "operador")
            .order_by("-data_hora")[:30]
        )
        dentro = (
            RegistroAcesso.objects.filter(status=StatusAcesso.DENTRO)
            .select_related("veiculo", "veiculo__aluno")
            .order_by("-data_entrada")
        )
        context = {
            "operador": request.operador,
            "secao": "cancela",
            "aberturas": aberturas,
            "config": ConfiguracaoEstacionamento.obter(),
            "dentro": dentro,
            "tipos_veiculo": TipoVeiculo.choices,
            "cancela_modo": settings.CANCELA_MODO,
            "facial_sem_tag": settings.ACESSO_FACIAL_SEM_TAG,
        }
        context.update(extra)
        return context

    def get(self, request):
        extra = {}
        if "placa" in request.GET:
            extra["consulta"] = self._consultar(request.GET.get("placa", ""))
        return render(request, self.template_name, self._contexto(request, **extra))

    def post(self, request):
        acao = request.POST.get("acao")
        if acao == "simular":
            return self._simular(request)
        if acao == "entrada_manual":
            return self._entrada_manual(request)
        if acao == "saida_manual":
            return self._saida_manual(request)
        if acao == "manual":
            return self._manual(request)
        if acao == "fechar":
            return self._fechar(request)
        if acao == "face_saida":
            return self._face_saida(request)
        return render(request, self.template_name, self._contexto(request))

    def _face_saida(self, request):
        ativo = request.POST.get("ativo") == "1"
        AcessoService.definir_face_saida(request.operador, ativo)
        extra = {"sucesso_face_saida": "Saída pela face ativada." if ativo else "Saída pela face desativada."}
        return render(request, self.template_name, self._contexto(request, **extra))

    @staticmethod
    def _consultar(placa):
        """Passo 1 da entrada manual: a placa é de um veículo cadastrado ou de um visitante?"""
        try:
            placa, veiculo = AcessoService.consultar_placa(placa)
        except AcessoNegado as e:
            return {"erro": str(e), "placa": placa}
        bloqueado = veiculo is not None and (not veiculo.autorizado or not veiculo.aluno.ativo)
        return {"placa": placa, "veiculo": veiculo, "bloqueado": bloqueado}

    def _entrada_manual(self, request):
        placa = request.POST.get("placa", "")
        try:
            registro, aviso = AcessoService.entrada_manual(
                request.operador, placa,
                motivo=request.POST.get("motivo", ""),
                tipo=request.POST.get("tipo", ""),
                nome=request.POST.get("nome", ""),
                documento=request.POST.get("documento", ""),
            )
        except AcessoNegado as e:
            extra = {
                "consulta": self._consultar(placa),
                "erro_entrada_manual": str(e),
                "valores_manual": request.POST,
            }
            return render(request, self.template_name, self._contexto(request, **extra), status=400)

        quem = "Visitante" if registro.eh_visitante else "Aluno"
        extra = {
            "sucesso_entrada_manual": f"Entrada de {registro.placa_exibicao} registrada ({quem}: "
                                      f"{registro.nome_exibicao}). A cancela foi aberta.",
            "aviso_entrada_manual": aviso,
        }
        return render(request, self.template_name, self._contexto(request, **extra))

    def _saida_manual(self, request):
        try:
            registro = AcessoService.saida_manual(
                request.operador, request.POST.get("registro_id"), request.POST.get("motivo_saida", ""),
            )
        except (AcessoNegado, ValueError) as e:
            extra = {"erro_saida_manual": str(e) if isinstance(e, AcessoNegado) else "Registro inválido."}
            return render(request, self.template_name, self._contexto(request, **extra), status=400)
        extra = {"sucesso_saida_manual": f"Saída de {registro.placa_exibicao} registrada. A cancela foi aberta."}
        return render(request, self.template_name, self._contexto(request, **extra))

    def _simular(self, request):
        tag = request.POST.get("tag_rfid", "").strip()
        matricula = request.POST.get("matricula", "").strip()
        sentido = request.POST.get("sentido", SentidoAbertura.ENTRADA)
        extra = {"tag_digitada": tag, "matricula_digitada": matricula}

        aluno = None
        if matricula:
            aluno = Aluno.objects.filter(matricula=matricula).first()
            if aluno is None:
                extra["erro_auto"] = "Aluno com essa matrícula não foi encontrado."
                return render(request, self.template_name, self._contexto(request, **extra))
            anunciar_rosto(aluno)

        try:
            if sentido == SentidoAbertura.SAIDA:
                registro = AcessoService.registrar_saida(tag, aluno_reconhecido=aluno)
            else:
                sentido = SentidoAbertura.ENTRADA
                registro = AcessoService.validar_entrada(tag, aluno_reconhecido=aluno)
        except AcessoNegado as e:
            print(f"[ACESSO NEGADO] {e}")
            extra["erro_auto"] = str(e)
            return render(request, self.template_name, self._contexto(request, **extra))

        anunciar_acesso(registro, sentido)
        extra["resultado"] = {
            "sentido": "Entrada" if sentido == SentidoAbertura.ENTRADA else "Saída",
            "placa": registro.veiculo.placa,
            "aluno": registro.veiculo.aluno.nome_completo,
            "matricula": registro.veiculo.aluno.matricula,
            "entrada": registro.data_entrada,
            "saida": registro.data_saida,
            "permanencia": str(registro.permanencia).split(".")[0],
            "rosto_verificado": aluno is not None,
        }
        return render(request, self.template_name, self._contexto(request, **extra))

    def _fechar(self, request):
        try:
            AcessoService.fechar_cancela(request.operador, request.POST.get("sentido", ""))
        except AcessoNegado as e:
            extra = {"erro_fechar": str(e)}
        else:
            extra = {"sucesso_fechar": "Comando de fechamento confirmado pela cancela."}
        return render(request, self.template_name, self._contexto(request, **extra))

    def _manual(self, request):
        try:
            AcessoService.liberar_manual(
                request.operador,
                request.POST.get("sentido", ""),
                request.POST.get("motivo", ""),
                request.POST.get("placa", ""),
            )
        except AcessoNegado as e:
            extra = {"erro_manual": str(e)}
        else:
            extra = {"sucesso_manual": "Cancela aberta manualmente. A abertura foi registrada no histórico."}
        return render(request, self.template_name, self._contexto(request, **extra))


class AlunoReconhecidoInvalido(Exception):
    pass


def _aluno_reconhecido(request):
    """Aluno identificado pelo reconhecimento facial (campo opcional 'aluno_id'), ou None se não enviado."""
    aluno_id = request.data.get("aluno_id")  # vem do reconhecimento facial (Thomas)
    if aluno_id is None:
        return None
    aluno = Aluno.objects.filter(pk=aluno_id).first()
    if aluno is None:
        raise AlunoReconhecidoInvalido("Aluno reconhecido pela face não encontrado no sistema.")
    return aluno


class EntradaView(APIView):
    permission_classes = [OperadorAutenticado | DispositivoAutorizado]

    def post(self, request):
        tag = request.data.get("tag_rfid")
        try:
            aluno_reconhecido = _aluno_reconhecido(request)
        except AlunoReconhecidoInvalido as e:
            return Response({"erro": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            registro = AcessoService.validar_entrada(tag, aluno_reconhecido=aluno_reconhecido)
        except CancelaFalhou as e:
            return Response({"erro": str(e)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except AcessoNegado as e:
            return Response({"erro": str(e)}, status=status.HTTP_403_FORBIDDEN)
        return Response(RegistroAcessoSerializer(registro).data, status=201)


class SaidaView(APIView):
    permission_classes = [OperadorAutenticado | DispositivoAutorizado]

    def post(self, request):
        tag = request.data.get("tag_rfid")
        try:
            aluno_reconhecido = _aluno_reconhecido(request)
        except AlunoReconhecidoInvalido as e:
            return Response({"erro": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            registro = AcessoService.registrar_saida(tag, aluno_reconhecido=aluno_reconhecido)
        except CancelaFalhou as e:
            return Response({"erro": str(e)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except AcessoNegado as e:
            return Response({"erro": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(RegistroAcessoSerializer(registro).data, status=200)


class AcessoFacialView(APIView):
    """Liberação automática pelo rosto (tela da cancela ou câmera da portaria).

    Recebe 1 frame, reconhece o rosto AQUI no servidor e, se reconhecido, tenta a entrada/saída.
    O aluno vem sempre do reconhecimento feito no servidor — nunca de um id enviado pelo cliente.

    Respostas: 200 {reconhecido: false} quando não há rosto conhecido (não é erro);
    201 entrada / 200 saída autorizadas; 403 acesso negado (regra de negócio);
    503 a cancela não confirmou (nada gravado); 422 imagem inválida."""

    permission_classes = [OperadorAutenticado | DispositivoAutorizado]

    def post(self, request):
        serializer = AcessoFacialSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        dados = serializer.validated_data

        try:
            aluno, score = BiometriaService.reconhecer(dados["imagem"])
        except RostoNaoDetectado as e:
            return Response({"erro": str(e)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        if aluno is None:
            return Response({"reconhecido": False, "score": round(score, 4)}, status=status.HTTP_200_OK)

        resposta = {
            "reconhecido": True,
            "aluno_id": aluno.id,
            "nome": aluno.nome_completo,
            "matricula": aluno.matricula,
            "score": round(score, 4),
            "sentido": dados["sentido"],
        }
        entrada = dados["sentido"] == SentidoAbertura.ENTRADA
        try:
            if entrada:
                registro = AcessoService.entrada_por_rosto(aluno, dados["tag_rfid"])
            else:
                registro = AcessoService.saida_por_rosto(aluno, dados["tag_rfid"])
        except CancelaFalhou as e:
            return Response({**resposta, "autorizado": False, "erro": str(e)},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except AcessoNegado as e:
            return Response({**resposta, "autorizado": False, "erro": str(e)},
                            status=status.HTTP_403_FORBIDDEN)

        anunciar_acesso(registro, dados["sentido"])
        resposta.update(
            autorizado=True,
            placa=registro.veiculo.placa,
            registro=RegistroAcessoSerializer(registro).data,
        )
        return Response(resposta, status=status.HTTP_201_CREATED if entrada else status.HTTP_200_OK)


class CancelaStatusView(APIView):
    """Status da cancela física para a tela do operador (online/offline, aberta/fechada)."""

    permission_classes = [OperadorAutenticado]

    def get(self, request):
        return Response(AcessoService.status_cancela())
