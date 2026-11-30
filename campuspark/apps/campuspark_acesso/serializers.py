from rest_framework import serializers
from .models import RegistroAcesso, SentidoAbertura

class RegistroAcessoSerializer(serializers.ModelSerializer):
    permanencia_segundos = serializers.SerializerMethodField()

    class Meta:
        model = RegistroAcesso
        fields = ["id", "veiculo", "operador", "data_entrada", "data_saida", "status", "permanencia_segundos"]
        read_only_fields = ["id", "data_entrada"]

    def get_permanencia_segundos(self, obj):
        return int(obj.permanencia.total_seconds())


class AcessoFacialSerializer(serializers.Serializer):
    imagem = serializers.ImageField(help_text="Frame da câmera com o rosto do motorista.")
    sentido = serializers.ChoiceField(choices=SentidoAbertura.choices, default=SentidoAbertura.ENTRADA)
    tag_rfid = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
