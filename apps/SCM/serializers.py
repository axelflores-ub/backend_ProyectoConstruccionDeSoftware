from rest_framework import serializers

from apps.SCM import services
from apps.SCM.models import MovimientoInventario, Producto, Rubro


# Mensajes de error propios: cada uno dice qué campo falló y por qué, en vez
# de los textos genéricos de DRF ("Este campo no puede estar en blanco.",
# "Clave primaria \"0\" inválida - objeto no existe.", etc.).
def _texto(campo, max_length=None):
    mensajes = {
        "required": f"Falta completar {campo}.",
        "blank": f"Falta completar {campo}.",
        "null": f"Falta completar {campo}.",
        "invalid": f"{campo[0].upper()}{campo[1:]} no es un texto válido.",
    }
    if max_length:
        mensajes["max_length"] = f"{campo[0].upper()}{campo[1:]} no puede tener más de {{max_length}} caracteres."
    return {"error_messages": mensajes}


def _entero(campo):
    nombre = f"{campo[0].upper()}{campo[1:]}"
    return {
        "error_messages": {
            "required": f"Falta completar {campo}.",
            "null": f"Falta completar {campo}.",
            "invalid": f"{nombre} tiene que ser un número entero.",
            "max_string_length": f"{nombre} es demasiado grande.",
            "max_value": f"{nombre} no puede ser mayor a {{max_value}}.",
            "min_value": f"{nombre} no puede ser menor a {{min_value}}.",
        }
    }


def _referencia(campo):
    nombre = f"{campo[0].upper()}{campo[1:]}"
    return {
        "error_messages": {
            "required": f"Falta elegir {campo}.",
            "null": f"Falta elegir {campo}.",
            "does_not_exist": f"{nombre} elegido no existe.",
            "incorrect_type": f"{nombre} elegido no es válido.",
        }
    }


class RubroSerializer(serializers.ModelSerializer):
    class Meta:
        model = Rubro
        fields = ["id", "nombre", "descripcion", "activo"]
        # El estado solo cambia a través de la baja lógica (DELETE).
        read_only_fields = ["activo"]
        extra_kwargs = {
            # La unicidad la valida validate_nombre (sin distinguir mayúsculas),
            # así hay un solo mensaje para el nombre repetido.
            "nombre": {**_texto("el nombre del rubro", max_length=True), "validators": []},
            "descripcion": _texto("la descripción del rubro", max_length=True),
        }

    def validate_nombre(self, value):
        value = value.strip()
        qs = Rubro.objects.filter(nombre__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(f'Ya existe un rubro llamado "{value}".')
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
        extra_kwargs = {
            # Opcional: si no se envía, lo asigna services.asignar_codigo_producto.
            # La unicidad la valida validate_codigo, con un solo mensaje.
            "codigo": {
                **_texto("el código del producto", max_length=True),
                "required": False,
                "validators": [],
            },
            "nombre": _texto("el nombre del producto", max_length=True),
            "descripcion": _texto("la descripción del producto", max_length=True),
            "precio": {
                "error_messages": {
                    "invalid": "El precio tiene que ser un número.",
                    "null": "Falta completar el precio.",
                    "max_digits": "El precio no puede tener más de {max_digits} dígitos.",
                    "max_whole_digits": "El precio no puede tener más de {max_whole_digits} dígitos enteros.",
                    "max_decimal_places": "El precio no puede tener más de {max_decimal_places} decimales.",
                    "max_string_length": "El precio es demasiado grande.",
                }
            },
            "rubro": _referencia("el rubro"),
            "stock_minimo": _entero("el stock mínimo"),
        }

    def validate_codigo(self, value):
        value = value.strip()
        # Unicidad sobre todos los productos, inactivos incluidos: un código
        # ART dado de baja no se puede reutilizar. Sin distinguir mayúsculas:
        # "art-0001" y "ART-0001" son el mismo código.
        qs = Producto.objects.filter(codigo__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(f'Ya existe un producto con el código "{value}".')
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
        extra_kwargs = {
            "producto": _referencia("el producto"),
            "tipo": {
                "error_messages": {
                    "required": "Falta elegir el tipo de movimiento.",
                    "null": "Falta elegir el tipo de movimiento.",
                    "blank": "Falta elegir el tipo de movimiento.",
                    "invalid_choice": (
                        'El tipo de movimiento "{input}" no es válido. '
                        "Usá ENTRADA, SALIDA, AJUSTE o DEVOLUCION."
                    ),
                }
            },
            "cantidad": _entero("la cantidad"),
            "observacion": _texto("la observación", max_length=True),
        }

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
