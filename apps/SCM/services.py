"""Lógica de negocio del módulo SCM que no encaja en un solo modelo."""

from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import APIException

from apps.SCM.models import MovimientoInventario, Producto, Rubro

SUMAN_STOCK = {MovimientoInventario.Tipo.ENTRADA, MovimientoInventario.Tipo.DEVOLUCION}
RESTAN_STOCK = {MovimientoInventario.Tipo.SALIDA}


class BajaBloqueada(APIException):
    """Se usa para bloquear una baja lógica que violaría una regla de negocio."""

    status_code = 409
    default_detail = "No se puede realizar la baja en este momento."
    default_code = "baja_bloqueada"


def _delta_stock(tipo: str, cantidad: int) -> int:
    if tipo == MovimientoInventario.Tipo.AJUSTE:
        return cantidad
    if tipo in SUMAN_STOCK:
        return abs(cantidad)
    if tipo in RESTAN_STOCK:
        return -abs(cantidad)
    raise serializers.ValidationError(
        {"tipo": f"El tipo de movimiento \"{tipo}\" no es válido."}
    )


@transaction.atomic
def registrar_movimiento(
    *, producto: Producto, tipo: str, cantidad: int, usuario, observacion: str = ""
) -> MovimientoInventario:
    """Aplica un movimiento de inventario y actualiza producto.stock_actual.

    Rechaza el movimiento si dejaría el stock en negativo.
    """
    producto = Producto.objects.select_for_update().get(pk=producto.pk)

    delta = _delta_stock(tipo, cantidad)
    nuevo_stock = producto.stock_actual + delta
    if nuevo_stock < 0:
        raise serializers.ValidationError(
            {
                "cantidad": (
                    f"Stock insuficiente para \"{producto.nombre}\": hay "
                    f"{producto.stock_actual} y el movimiento descuenta {abs(delta)}."
                )
            }
        )

    producto.stock_actual = nuevo_stock
    producto.save(update_fields=["stock_actual"])

    return MovimientoInventario.objects.create(
        producto=producto,
        usuario=usuario,
        tipo=tipo,
        cantidad=cantidad,
        observacion=observacion,
    )


@transaction.atomic
def registrar_recepcion_orden_compra(orden, usuario) -> list[MovimientoInventario]:
    """Suma al stock lo recibido: una ENTRADA por cada renglón de la orden.

    Lo llama Compras cuando una orden pasa al estado "Recibida".
    """
    movimientos = []
    for detalle in orden.detalles.all():
        try:
            producto = Producto.objects.get(pk=detalle.producto_id)
        except Producto.DoesNotExist:
            raise serializers.ValidationError(
                {"detalles": f"El producto {detalle.producto_id} no existe en SCM."}
            ) from None
        movimientos.append(
            registrar_movimiento(
                producto=producto,
                tipo=MovimientoInventario.Tipo.ENTRADA,
                cantidad=detalle.cantidad,
                usuario=usuario,
                observacion=f"Recepción de orden de compra #{orden.pk}",
            )
        )
    return movimientos


@transaction.atomic
def dar_de_baja_producto(producto: Producto) -> Producto:
    """Baja lógica de un producto: nunca borra la fila, solo marca activo=False.

    Bloquea si el producto tiene stock disponible. No valida operaciones
    pendientes en Compras/Ventas (ver limitación documentada en el informe:
    SCM no lee modelos de otros módulos). Idempotente: si ya está inactivo,
    no vuelve a aplicar ninguna validación.
    """
    producto = Producto.objects.select_for_update().get(pk=producto.pk)
    if not producto.activo:
        return producto
    if producto.stock_actual > 0:
        raise BajaBloqueada("No se puede dar de baja un producto con stock disponible.")
    producto.activo = False
    producto.save(update_fields=["activo"])
    return producto


@transaction.atomic
def dar_de_baja_rubro(rubro: Rubro) -> Rubro:
    """Baja lógica de un rubro: nunca borra la fila, solo marca activo=False.

    Bloquea si el rubro tiene algún producto activo asociado. No da de baja
    en cascada a sus productos. Idempotente igual que dar_de_baja_producto.
    """
    rubro = Rubro.objects.select_for_update().get(pk=rubro.pk)
    if not rubro.activo:
        return rubro
    if rubro.productos.filter(activo=True).exists():
        raise BajaBloqueada("No se puede dar de baja un rubro con productos activos.")
    rubro.activo = False
    rubro.save(update_fields=["activo"])
    return rubro


def verificar_rubro_activo(rubro: Rubro | None) -> None:
    """Rechaza asignar un producto activo a un rubro inactivo.

    Re-lee el rubro con select_for_update(): debe llamarse dentro de la misma
    transacción atómica que va a guardar el Producto, para serializarse
    correctamente contra dar_de_baja_rubro() (que toma el mismo lock) y así
    cerrar la ventana de carrera entre "dar de baja un rubro" y "crear o
    reasignar un producto activo a ese rubro" al mismo tiempo.
    """
    if rubro is None:
        return
    rubro = Rubro.objects.select_for_update().get(pk=rubro.pk)
    if not rubro.activo:
        raise serializers.ValidationError(
            {"rubro": "No se puede asignar un producto activo a un rubro inactivo."}
        )
