from django.urls import path
from .views import AcessoFacialView, CancelaStatusView, EntradaView, SaidaView

urlpatterns = [
    path("entrada/", EntradaView.as_view(), name="acesso-entrada"),
    path("saida/", SaidaView.as_view(), name="acesso-saida"),
    path("facial/", AcessoFacialView.as_view(), name="acesso-facial"),
    path("cancela/status/", CancelaStatusView.as_view(), name="cancela-status"),
]
