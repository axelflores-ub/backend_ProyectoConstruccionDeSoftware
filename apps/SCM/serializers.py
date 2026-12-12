from rest_framework import serializers

from apps.SCM import services
from apps.SCM.models import MovimientoInventario, Producto, Rubro


class RubroSerializer(serializers.ModelSerializer):
    class Meta:
        model = Rubro
        fields = ["id", "nombre", "descripcion", "activo"]
        # El estado solo cambia a través de la baja lógica (DELETE).
        read_only_fields = ["activo"]

    def validate_nombre(self, value):
        value = value.strip()
        qs = Rubro.objects.filter(nombre__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Ya existe un rubro con ese nombre.")
        return value

    def update(self, instance, validated_data):
        # save() sin update_fields escribe TODAS las columnas con el valor
        # que tenga el objeto en memoria. Si en paralelo se dio de baja este
        # rubro (activo=False ya commiteado), este guardado revertiría esa
        # baja usando el "activo" viejo que cargó esta instancia en memoria.
        # Limitar la escritura a los campos que realmente cambiaron evita
        # pisar el estado puesto por otra operación concurrente.
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        update_fields = list(validated_data.keys())
        instance.save(update_fields=update_fields or None)
        return instance


class ProductoSerializer(serializers.ModelSerializer):
    rubro_nombre = serializers.CharField(source="rubro.nombre", read_only=True)
    necesita_reposicion = serializers.BooleanField(read_only=True)

    class Meta:
        model = Producto
        fields = [
            "id",
            "codigo",
            "nombre",
            "descripcion",
            "precio",
            "rubro",
            "rubro_nombre",
            "stock_actual",
            "stock_minimo",
            "necesita_reposicion",
            "activo",
        ]
        # El stock solo cambia a través de movimientos de inventario, y el
        # estado solo a través de la baja lógica (DELETE).
        read_only_fields = ["stock_actual", "activo"]

    def validate_codigo(self, value):
        value = value.strip()
        # Unicidad sobre todos los productos, inactivos incluidos: un código
        # ART dado de baja no se puede reutilizar.
        qs = Producto.objects.filter(codigo=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Ya existe un producto con ese código.")
        return value

    def validate_precio(self, value):
        if value <= 0:
            raise serializers.ValidationError("El precio debe ser mayor a cero.")
        return value

    def validate_stock_minimo(self, value):
        if value < 0:
            raise serializers.ValidationError("El stock mínimo no puede ser negativo.")
        return value

    def validate(self, attrs):
        rubro = attrs.get("rubro", getattr(self.instance, "rubro", None))
        activo_actual = self.instance.activo if self.instance else True
        if rubro is not None and not rubro.activo and activo_actual:
            raise serializers.ValidationError(
                {"rubro": "No se puede asignar un producto activo a un rubro inactivo."}
            )
        return attrs

    def update(self, instance, validated_data):
        # Mismo motivo que en RubroSerializer.update(): restringir el save()
        # a los campos enviados evita que una edición cualquiera (ej. precio)
        # pise, con el "activo" viejo en memoria, una baja lógica concurrente.
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        update_fields = list(validated_data.keys())
        instance.save(update_fields=update_fields or None)
        return instance


class MovimientoInventarioSerializer(serializers.ModelSerializer):
    producto_codigo = serializers.CharField(source="producto.codigo", read_only=True)

    class Meta:
        model = MovimientoInventario
        fields = [
            "id",
            "producto",
            "producto_codigo",
            "usuario",
            "tipo",
            "cantidad",
            "fecha",
            "observacion",
        ]
        read_only_fields = ["usuario", "fecha"]

    def validate_cantidad(self, value):
        if value == 0:
            raise serializers.ValidationError("La cantidad no puede ser cero.")
        return value

    def validate(self, attrs):
        tipo = attrs.get("tipo")
        cantidad = attrs.get("cantidad")
        if tipo != MovimientoInventario.Tipo.AJUSTE and cantidad is not None and cantidad < 0:
            raise serializers.ValidationError(
                {"cantidad": "Solo los ajustes admiten cantidad negativa."}
            )
        return attrs

    def create(self, validated_data):
        return services.registrar_movimiento(
            producto=validated_data["producto"],
            tipo=validated_data["tipo"],
            cantidad=validated_data["cantidad"],
            usuario=self.context["request"].user,
            observacion=validated_data.get("observacion", ""),
        )
