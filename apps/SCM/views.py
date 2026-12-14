from django.db import transaction
from django.db.models import F
from rest_framework import mixins, viewsets
from rest_framework.filters import OrderingFilter, SearchFilter

from apps.SCM import services
from apps.SCM.errores import ErroresScmMixin
from apps.SCM.models import MovimientoInventario, Producto, Rubro
from apps.SCM.serializers import (
    MovimientoInventarioSerializer,
    ProductoSerializer,
    RubroSerializer,
)


class OrderingConDesempate(OrderingFilter):
    """OrderingFilter que siempre agrega "id" como último criterio de orden.

    Sin esto, un ordenamiento (por defecto o pedido por ?ordering=) sobre un
    campo con valores repetidos (ej. dos productos con el mismo nombre) no
    garantiza el mismo orden entre una página y la siguiente.
    """

    def get_ordering(self, request, queryset, view):
        ordering = super().get_ordering(request, queryset, view)
        if ordering and not any(campo.lstrip("-") == "id" for campo in ordering):
            ordering = list(ordering) + ["id"]
        return ordering


class RubroViewSet(ErroresScmMixin, viewsets.ModelViewSet):
    queryset = Rubro.objects.all()
    serializer_class = RubroSerializer
    search_fields = ["nombre"]
    ordering_fields = ["nombre"]
    ordering = ["nombre", "id"]
    filter_backends = [SearchFilter, OrderingConDesempate]

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == "list" and self.request.query_params.get(
            "incluir_inactivos", ""
        ).lower() not in {"true", "1"}:
            queryset = queryset.filter(activo=True)
        return queryset

    def perform_destroy(self, instance):
        services.dar_de_baja_rubro(instance)


class ProductoViewSet(ErroresScmMixin, viewsets.ModelViewSet):
    """Catálogo + stock actual.

    `?bajo_stock=true` lista los productos con stock_actual <= stock_minimo,
    que son los candidatos a una orden de reposición. `?incluir_inactivos=true`
    trae también los productos dados de baja (excluidos por defecto).
    """

    queryset = Producto.objects.select_related("rubro").all()
    serializer_class = ProductoSerializer
    search_fields = ["codigo", "nombre"]
    ordering_fields = ["nombre", "precio", "stock_actual"]
    ordering = ["nombre", "id"]
    filter_backends = [SearchFilter, OrderingConDesempate]

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == "list" and self.request.query_params.get(
            "incluir_inactivos", ""
        ).lower() not in {"true", "1"}:
            queryset = queryset.filter(activo=True)
        if self.request.query_params.get("bajo_stock", "").lower() in {"true", "1"}:
            queryset = queryset.filter(stock_actual__lte=F("stock_minimo"))
        return queryset

    def perform_destroy(self, instance):
        services.dar_de_baja_producto(instance)

    def perform_create(self, serializer):
        # El serializer ya valida rubro.activo de forma optimista (sin lock)
        # en su validate(). Esta segunda verificación, bajo select_for_update
        # y en la misma transacción que el guardado, cierra la ventana de
        # carrera con dar_de_baja_rubro() (que toma el mismo lock). El código
        # se asigna acá por el mismo motivo: dos altas a la vez no lo repiten.
        with transaction.atomic():
            services.verificar_rubro_activo(serializer.validated_data.get("rubro"))
            codigo = services.asignar_codigo_producto(serializer.validated_data.get("codigo"))
            serializer.save(codigo=codigo)

    def perform_update(self, serializer):
        # "activo" es read_only: esta actualización nunca lo cambia, así que
        # el estado resultante es siempre el que ya tiene la instancia.
        if serializer.instance.activo:
            rubro = serializer.validated_data.get("rubro", serializer.instance.rubro)
            with transaction.atomic():
                services.verificar_rubro_activo(rubro)
                serializer.save()
        else:
            serializer.save()


class MovimientoInventarioViewSet(
    ErroresScmMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Solo alta y consulta: el historial de movimientos no se edita ni se borra.

    Filtros: `?producto=<id>` y `?tipo=ENTRADA|SALIDA|AJUSTE|DEVOLUCION`.
    """

    queryset = MovimientoInventario.objects.select_related("producto", "usuario").all()
    serializer_class = MovimientoInventarioSerializer
    search_fields = ["producto__codigo", "producto__nombre"]
    ordering_fields = ["fecha"]
    filter_backends = [SearchFilter, OrderingConDesempate]

    def get_queryset(self):
        queryset = super().get_queryset()
        producto_id = self.request.query_params.get("producto")
        if producto_id:
            queryset = queryset.filter(producto_id=producto_id)
        tipo = self.request.query_params.get("tipo")
        if tipo:
            queryset = queryset.filter(tipo=tipo.upper())
        return queryset
