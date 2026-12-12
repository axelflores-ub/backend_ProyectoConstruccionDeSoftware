import threading

import pytest
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from rest_framework.exceptions import ValidationError

from apps.SCM import services
from apps.SCM.models import MovimientoInventario, Producto, Rubro
from apps.SCM.serializers import ProductoSerializer, RubroSerializer


def ejecutar_en_paralelo(funcion, cantidad_de_hilos):
    """Lanza `funcion` en N hilos que arrancan a la vez y devuelve sus resultados."""
    barrera = threading.Barrier(cantidad_de_hilos)
    resultados = []

    def trabajo():
        try:
            barrera.wait()
            resultados.append(funcion())
        except Exception as error:  # noqa: BLE001 - el test inspecciona cualquier fallo
            resultados.append(error)
        finally:
            connection.close()  # cada hilo abre su propia conexión

    hilos = [threading.Thread(target=trabajo) for _ in range(cantidad_de_hilos)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join()
    return resultados


def ejecutar_funciones_en_paralelo(funciones):
    """Como ejecutar_en_paralelo, pero cada hilo corre una función distinta."""
    barrera = threading.Barrier(len(funciones))
    resultados = [None] * len(funciones)

    def trabajo(indice, funcion):
        try:
            barrera.wait()
            resultados[indice] = funcion()
        except Exception as error:  # noqa: BLE001
            resultados[indice] = error
        finally:
            connection.close()

    hilos = [threading.Thread(target=trabajo, args=(i, f)) for i, f in enumerate(funciones)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join()
    return resultados


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_dos_salidas_simultaneas_no_dejan_el_stock_negativo(producto):
    """Con stock 20, dos salidas de 15 a la vez: solo una puede tener éxito."""
    usuario = get_user_model().objects.create_user(username="concurrente", password="x")

    resultados = ejecutar_en_paralelo(
        lambda: services.registrar_movimiento(
            producto=producto, tipo="SALIDA", cantidad=15, usuario=usuario
        ),
        cantidad_de_hilos=2,
    )

    exitos = [r for r in resultados if isinstance(r, MovimientoInventario)]
    rechazos = [r for r in resultados if isinstance(r, ValidationError)]
    assert len(exitos) == 1, resultados
    assert len(rechazos) == 1, resultados

    producto.refresh_from_db()
    assert producto.stock_actual == 5
    assert MovimientoInventario.objects.filter(producto=producto).count() == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_entradas_simultaneas_no_pierden_actualizaciones(producto):
    """Cinco entradas de 1 a la vez deben sumar exactamente 5 (sin lost update)."""
    usuario = get_user_model().objects.create_user(username="concurrente2", password="x")

    resultados = ejecutar_en_paralelo(
        lambda: services.registrar_movimiento(
            producto=producto, tipo="ENTRADA", cantidad=1, usuario=usuario
        ),
        cantidad_de_hilos=5,
    )

    assert all(isinstance(r, MovimientoInventario) for r in resultados), resultados
    assert Producto.objects.get(pk=producto.pk).stock_actual == 25
    assert MovimientoInventario.objects.filter(producto=producto).count() == 5


# --- Concurrencia de la baja lógica -----------------------------------------


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_baja_de_producto_concurrente_con_una_edicion_no_revive_el_producto(producto):
    """Antes de que ProductoSerializer.update() usara update_fields, un save()
    de fila completa en un hilo que solo edita el precio podía revertir, con
    el "activo" viejo que tenía cargado en memoria, una baja lógica que el
    otro hilo acababa de confirmar."""
    Producto.objects.filter(pk=producto.pk).update(stock_actual=0)

    def dar_de_baja():
        return services.dar_de_baja_producto(Producto.objects.get(pk=producto.pk))

    def editar_precio():
        instancia = Producto.objects.get(pk=producto.pk)
        serializer = ProductoSerializer(instance=instancia, data={"precio": "999.00"}, partial=True)
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    resultados = ejecutar_funciones_en_paralelo([dar_de_baja, editar_precio])

    errores = [r for r in resultados if isinstance(r, Exception)]
    assert not errores, resultados

    actual = Producto.objects.get(pk=producto.pk)
    assert actual.activo is False
    assert str(actual.precio) == "999.00"


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_baja_de_rubro_concurrente_con_una_edicion_no_revive_el_rubro(rubro):
    """Mismo escenario que el anterior, pero sobre Rubro: editar la
    descripción en paralelo con la baja no debe revertir activo=False."""

    def dar_de_baja():
        return services.dar_de_baja_rubro(Rubro.objects.get(pk=rubro.pk))

    def editar_descripcion():
        instancia = Rubro.objects.get(pk=rubro.pk)
        serializer = RubroSerializer(
            instance=instancia, data={"descripcion": "Editado"}, partial=True
        )
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    resultados = ejecutar_funciones_en_paralelo([dar_de_baja, editar_descripcion])

    errores = [r for r in resultados if isinstance(r, Exception)]
    assert not errores, resultados

    actual = Rubro.objects.get(pk=rubro.pk)
    assert actual.activo is False
    assert actual.descripcion == "Editado"


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_baja_de_rubro_concurrente_con_alta_de_producto_no_deja_estado_inconsistente(rubro):
    """Dar de baja un rubro y crear un producto activo bajo ese mismo rubro
    al mismo tiempo nunca debe dejar un rubro inactivo con un producto activo
    asociado — sea cual sea el orden real en que Postgres resuelve el lock."""

    def dar_de_baja_rubro():
        return services.dar_de_baja_rubro(Rubro.objects.get(pk=rubro.pk))

    def crear_producto_activo():
        with transaction.atomic():
            r = Rubro.objects.get(pk=rubro.pk)
            services.verificar_rubro_activo(r)
            return Producto.objects.create(
                codigo="CONC-RUBRO-001", nombre="Concurrente", rubro=r, stock_actual=0
            )

    resultados = ejecutar_funciones_en_paralelo([dar_de_baja_rubro, crear_producto_activo])

    errores = [r for r in resultados if isinstance(r, Exception)]
    # A lo sumo una de las dos operaciones pierde la carrera; la otra gana.
    assert len(errores) <= 1, resultados

    rubro.refresh_from_db()
    productos_activos = Producto.objects.filter(rubro=rubro, activo=True).count()
    if not rubro.activo:
        assert productos_activos == 0, "quedó un rubro inactivo con un producto activo"
