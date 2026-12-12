import pytest
from rest_framework.test import APIClient

from apps.SCM.models import Producto, Rubro

pytestmark = pytest.mark.django_db

URL = "/api/scm/productos/"


def crear(rubro, codigo, nombre, precio="100.00", stock_actual=0, stock_minimo=0):
    return Producto.objects.create(
        codigo=codigo,
        nombre=nombre,
        precio=precio,
        rubro=rubro,
        stock_actual=stock_actual,
        stock_minimo=stock_minimo,
    )


def codigos(response):
    return [p["codigo"] for p in response.data["results"]]


# --- Edición y borrado ------------------------------------------------------


def test_put_reemplaza_el_producto(api_client, producto, rubro):
    response = api_client.put(
        f"{URL}{producto.id}/",
        {
            "codigo": "CEM-001",
            "nombre": "Cemento renombrado",
            "precio": "13000.00",
            "rubro": rubro.id,
            "stock_minimo": 8,
        },
        format="json",
    )

    assert response.status_code == 200
    producto.refresh_from_db()
    assert producto.nombre == "Cemento renombrado"
    assert str(producto.precio) == "13000.00"
    assert producto.stock_minimo == 8
    assert producto.stock_actual == 20


def test_patch_modifica_solo_lo_enviado(api_client, producto):
    response = api_client.patch(f"{URL}{producto.id}/", {"precio": "15000.00"}, format="json")

    assert response.status_code == 200
    producto.refresh_from_db()
    assert str(producto.precio) == "15000.00"
    assert producto.nombre == "Cemento Portland 50kg"


def test_patch_con_precio_invalido_da_400(api_client, producto):
    response = api_client.patch(f"{URL}{producto.id}/", {"precio": "-1"}, format="json")

    assert response.status_code == 400
    producto.refresh_from_db()
    assert str(producto.precio) == "12000.00"


def test_patch_con_codigo_de_otro_producto_da_400(api_client, producto, rubro):
    crear(rubro, "ARE-001", "Arena")

    response = api_client.patch(f"{URL}{producto.id}/", {"codigo": "ARE-001"}, format="json")

    assert response.status_code == 400
    assert "codigo" in response.data


# --- Baja lógica -------------------------------------------------------
#
# DELETE ya no borra físicamente: marca activo=False y conserva la fila,
# el historial y las relaciones. Bloquea solo si el producto tiene stock
# disponible (> 0). El historial de movimientos o de ventas YA NO bloquea
# la baja (antes sí, porque era un borrado físico protegido por FK).


def test_baja_producto_sin_stock_es_logica_y_conserva_la_fila(api_client, rubro):
    p = crear(rubro, "SIN-STOCK", "Sin stock", stock_actual=0)

    response = api_client.delete(f"{URL}{p.id}/")

    assert response.status_code == 204
    p.refresh_from_db()
    assert p.activo is False
    assert Producto.objects.filter(pk=p.pk).exists()


def test_baja_producto_con_stock_disponible_da_409(api_client, producto):
    assert producto.stock_actual == 20
    api_client.raise_request_exception = False

    response = api_client.delete(f"{URL}{producto.id}/")

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "No se puede dar de baja un producto con stock disponible."
    )
    producto.refresh_from_db()
    assert producto.activo is True
    assert Producto.objects.filter(pk=producto.pk).exists()


def test_baja_producto_con_movimientos_pero_sin_stock_es_logica(api_client, rubro):
    """Un producto con historial de movimientos SÍ puede darse de baja si su
    stock quedó en 0 — el historial se conserva, ya no hay borrado físico."""
    p = crear(rubro, "HIST-001", "Con historial", stock_actual=5)
    api_client.post(
        "/api/scm/movimientos-inventario/",
        {"producto": p.id, "tipo": "SALIDA", "cantidad": 5},
        format="json",
    )
    p.refresh_from_db()
    assert p.stock_actual == 0

    response = api_client.delete(f"{URL}{p.id}/")

    assert response.status_code == 204
    p.refresh_from_db()
    assert p.activo is False
    assert p.movimientos.count() == 1


def test_baja_producto_con_detalle_de_venta_y_sin_stock_es_logica(api_client, rubro):
    """A diferencia del borrado físico anterior (que daba 409 por la FK
    PROTECT), la baja lógica no está bloqueada por tener detalles de venta:
    el detalle de venta se conserva intacto apuntando al producto inactivo."""
    from apps.Ventas.models import Cliente, EstadoOrdenVenta, OrdenVenta, OrdenVentaDetalle

    p = crear(rubro, "VTA-001", "Con venta", stock_actual=0)
    cliente = Cliente.objects.create(nombre="Cliente Test")
    estado, _ = EstadoOrdenVenta.objects.get_or_create(nombre="Pendiente")
    orden = OrdenVenta.objects.create(cliente=cliente, estado=estado, forma_pago="EFECTIVO")
    OrdenVentaDetalle.objects.create(
        orden_venta=orden, producto=p, cantidad=1, precio_unitario="10.00"
    )

    response = api_client.delete(f"{URL}{p.id}/")

    assert response.status_code == 204
    p.refresh_from_db()
    assert p.activo is False
    assert OrdenVentaDetalle.objects.filter(producto=p).exists()


def test_baja_producto_repetida_es_idempotente(api_client, rubro):
    p = crear(rubro, "IDEM-001", "Idempotente", stock_actual=0)

    primera = api_client.delete(f"{URL}{p.id}/")
    segunda = api_client.delete(f"{URL}{p.id}/")

    assert primera.status_code == 204
    assert segunda.status_code == 204
    p.refresh_from_db()
    assert p.activo is False


def test_listado_excluye_productos_inactivos_por_defecto(api_client, rubro):
    crear(rubro, "ACT-001", "Activo", stock_actual=5)
    inactivo = crear(rubro, "INA-001", "Inactivo", stock_actual=0)
    api_client.delete(f"{URL}{inactivo.id}/")

    response = api_client.get(URL)

    assert codigos(response) == ["ACT-001"]


def test_incluir_inactivos_trae_tambien_los_dados_de_baja(api_client, rubro):
    crear(rubro, "ACT-001", "Activo", stock_actual=5)
    inactivo = crear(rubro, "INA-001", "Inactivo", stock_actual=0)
    api_client.delete(f"{URL}{inactivo.id}/")

    response = api_client.get(f"{URL}?incluir_inactivos=true")

    assert sorted(codigos(response)) == ["ACT-001", "INA-001"]


def test_detalle_de_producto_inactivo_sigue_disponible(api_client, rubro):
    p = crear(rubro, "INA-002", "Inactivo", stock_actual=0)
    api_client.delete(f"{URL}{p.id}/")

    response = api_client.get(f"{URL}{p.id}/")

    assert response.status_code == 200
    assert response.data["activo"] is False


def test_codigo_art_de_producto_dado_de_baja_no_se_puede_reutilizar(api_client, rubro):
    p = crear(rubro, "ART-001", "Original", stock_actual=0)
    api_client.delete(f"{URL}{p.id}/")

    response = api_client.post(
        URL,
        {"codigo": "ART-001", "nombre": "Otro", "precio": "100.00", "rubro": rubro.id},
        format="json",
    )

    assert response.status_code == 400
    assert "codigo" in response.data


def test_no_se_puede_crear_producto_en_rubro_inactivo(api_client, rubro):
    assert api_client.delete(f"/api/scm/rubros/{rubro.id}/").status_code == 204

    response = api_client.post(
        URL,
        {"codigo": "NUEVO-001", "nombre": "Nuevo", "precio": "100.00", "rubro": rubro.id},
        format="json",
    )

    assert response.status_code == 400
    assert "rubro" in response.data


def test_crear_producto_via_api_con_rubro_activo_funciona(api_client, rubro):
    """Camino normal de perform_create: el rubro está activo, no hay carrera
    ni bloqueo, el producto se crea activo por defecto."""
    response = api_client.post(
        URL,
        {"codigo": "API-001", "nombre": "Creado por API", "precio": "100.00", "rubro": rubro.id},
        format="json",
    )

    assert response.status_code == 201
    assert response.data["activo"] is True
    assert Producto.objects.get(codigo="API-001").rubro_id == rubro.id


def test_no_se_puede_reasignar_producto_activo_a_rubro_inactivo(api_client, producto):
    otro_rubro = Rubro.objects.create(nombre="Otro")
    assert api_client.delete(f"/api/scm/rubros/{otro_rubro.id}/").status_code == 204

    response = api_client.patch(f"{URL}{producto.id}/", {"rubro": otro_rubro.id}, format="json")

    assert response.status_code == 400
    assert "rubro" in response.data
    producto.refresh_from_db()
    assert producto.rubro_id != otro_rubro.id


def test_detalle_de_producto_inexistente_da_404(api_client):
    assert api_client.get(f"{URL}99999/").status_code == 404


# --- Filtro bajo_stock ------------------------------------------------------


@pytest.fixture
def surtido(rubro):
    crear(rubro, "BAJ-001", "Bajo", stock_actual=2, stock_minimo=5)
    crear(rubro, "IGU-001", "Igual", stock_actual=5, stock_minimo=5)
    crear(rubro, "OK-001", "Suficiente", stock_actual=50, stock_minimo=5)


@pytest.mark.parametrize("valor", ["true", "TRUE", "True", "1"])
def test_bajo_stock_acepta_valores_verdaderos(api_client, surtido, valor):
    response = api_client.get(f"{URL}?bajo_stock={valor}")

    assert sorted(codigos(response)) == ["BAJ-001", "IGU-001"]


@pytest.mark.parametrize("valor", ["false", "0", "", "cualquiera"])
def test_bajo_stock_con_otro_valor_no_filtra(api_client, surtido, valor):
    response = api_client.get(f"{URL}?bajo_stock={valor}")

    assert sorted(codigos(response)) == ["BAJ-001", "IGU-001", "OK-001"]


def test_bajo_stock_sin_productos_devuelve_lista_vacia(api_client, rubro):
    crear(rubro, "OK-001", "Suficiente", stock_actual=50, stock_minimo=5)

    response = api_client.get(f"{URL}?bajo_stock=true")

    assert response.status_code == 200
    assert response.data["count"] == 0


# --- necesita_reposicion ----------------------------------------------------


@pytest.mark.parametrize(
    ("stock_actual", "stock_minimo", "esperado"),
    [(2, 5, True), (5, 5, True), (6, 5, False), (0, 0, True)],
)
def test_necesita_reposicion_en_la_respuesta(
    api_client, rubro, stock_actual, stock_minimo, esperado
):
    p = crear(rubro, "T-001", "T", stock_actual=stock_actual, stock_minimo=stock_minimo)

    response = api_client.get(f"{URL}{p.id}/")

    assert response.data["necesita_reposicion"] is esperado


# --- Búsqueda y orden -------------------------------------------------------


def test_buscar_producto_por_codigo_y_por_nombre(api_client, rubro):
    crear(rubro, "CEM-001", "Cemento")
    crear(rubro, "ARE-001", "Arena fina")

    assert codigos(api_client.get(f"{URL}?search=cem-0")) == ["CEM-001"]
    assert codigos(api_client.get(f"{URL}?search=fina")) == ["ARE-001"]
    assert codigos(api_client.get(f"{URL}?search=noexiste")) == []


def test_orden_por_defecto_es_por_nombre(api_client, rubro):
    crear(rubro, "B", "Zinc")
    crear(rubro, "A", "Arena")

    assert codigos(api_client.get(URL)) == ["A", "B"]


def test_ordering_por_precio_y_por_stock(api_client, rubro):
    crear(rubro, "A", "Arena", precio="500.00", stock_actual=1)
    crear(rubro, "B", "Barro", precio="100.00", stock_actual=9)
    crear(rubro, "C", "Cal", precio="300.00", stock_actual=5)

    assert codigos(api_client.get(f"{URL}?ordering=precio")) == ["B", "C", "A"]
    assert codigos(api_client.get(f"{URL}?ordering=-precio")) == ["A", "C", "B"]
    assert codigos(api_client.get(f"{URL}?ordering=-stock_actual")) == ["B", "C", "A"]


def test_ordering_con_valores_repetidos_es_estable_entre_pedidos(api_client, rubro):
    """Tres productos con el mismo precio no tienen un orden definido entre
    ellos salvo que se desempate por un campo único (id) — sin eso, dos
    pedidos consecutivos podrían devolver órdenes distintas."""
    crear(rubro, "R1", "Repetido 1", precio="100.00")
    crear(rubro, "R2", "Repetido 2", precio="100.00")
    crear(rubro, "R3", "Repetido 3", precio="100.00")

    primera = codigos(api_client.get(f"{URL}?ordering=precio"))
    segunda = codigos(api_client.get(f"{URL}?ordering=precio"))

    assert primera == segunda == ["R1", "R2", "R3"]


def test_ordering_por_defecto_con_nombres_repetidos_es_estable(api_client, rubro):
    crear(rubro, "N1", "Mismo nombre")
    crear(rubro, "N2", "Mismo nombre")
    crear(rubro, "N3", "Mismo nombre")

    primera = codigos(api_client.get(URL))
    segunda = codigos(api_client.get(URL))

    assert primera == segunda == ["N1", "N2", "N3"]


# --- Seguridad --------------------------------------------------------------


@pytest.mark.parametrize("metodo", ["get", "post"])
def test_productos_sin_token_da_401_en_todos_los_metodos(metodo):
    response = getattr(APIClient(), metodo)(URL, {}, format="json")

    assert response.status_code == 401
