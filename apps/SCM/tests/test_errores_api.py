"""Cada error de SCM tiene que decir qué falló y por qué, en español.

Se mantiene la forma estándar de DRF: errores por campo (lista de textos)
en un 400 y {"detail": "..."} en el resto.
"""

import pytest
from rest_framework.test import APIClient

from apps.SCM import services
from apps.SCM.errores import MENSAJE_ERROR_INTERNO
from apps.SCM.models import Rubro

pytestmark = pytest.mark.django_db

URL_PRODUCTOS = "/api/scm/productos/"
URL_RUBROS = "/api/scm/rubros/"
URL_MOVIMIENTOS = "/api/scm/movimientos-inventario/"


def crear_producto(api_client, **datos):
    base = {"codigo": "LAD-001", "nombre": "Ladrillo", "stock_minimo": 0}
    base.update(datos)
    return api_client.post(URL_PRODUCTOS, base, format="json")


# --- Productos: errores por campo --------------------------------------------


@pytest.mark.parametrize("nombre", ["", "   "])
def test_producto_sin_nombre(api_client, rubro, nombre):
    response = crear_producto(api_client, rubro=rubro.id, nombre=nombre)
    assert response.status_code == 400
    assert response.data["nombre"] == ["Falta completar el nombre del producto."]


def test_producto_nombre_demasiado_largo(api_client, rubro):
    response = crear_producto(api_client, rubro=rubro.id, nombre="x" * 151)
    assert response.status_code == 400
    assert response.data["nombre"] == [
        "El nombre del producto no puede tener más de 150 caracteres."
    ]


def test_producto_descripcion_demasiado_larga(api_client, rubro):
    response = crear_producto(api_client, rubro=rubro.id, descripcion="x" * 256)
    assert response.status_code == 400
    assert response.data["descripcion"] == [
        "La descripción del producto no puede tener más de 255 caracteres."
    ]


@pytest.mark.parametrize("rubro_id", [0, 99999])
def test_producto_con_rubro_inexistente(api_client, rubro_id):
    response = crear_producto(api_client, rubro=rubro_id)
    assert response.status_code == 400
    assert response.data["rubro"] == ["El rubro elegido no existe."]


def test_producto_con_rubro_de_tipo_incorrecto(api_client):
    response = crear_producto(api_client, rubro="abc")
    assert response.status_code == 400
    assert response.data["rubro"] == ["El rubro elegido no es válido."]


@pytest.mark.parametrize("codigo", ["CEM-001", "  CEM-001  "])
def test_producto_con_codigo_repetido_tiene_un_solo_mensaje(api_client, producto, codigo):
    response = crear_producto(api_client, codigo=codigo, rubro=producto.rubro_id)
    assert response.status_code == 400
    assert response.data["codigo"] == ['Ya existe un producto con el código "CEM-001".']


def test_producto_sin_codigo(api_client, rubro):
    response = crear_producto(api_client, codigo="", rubro=rubro.id)
    assert response.status_code == 400
    assert response.data["codigo"] == ["Falta completar el código del producto."]


@pytest.mark.parametrize(
    ("valor", "mensaje"),
    [
        ("abc", "El stock mínimo tiene que ser un número entero."),
        ("1.5", "El stock mínimo tiene que ser un número entero."),
        (-1, "El stock mínimo no puede ser negativo."),
        (2147483648, "El stock mínimo no puede ser mayor a 2147483647."),
    ],
)
def test_producto_stock_minimo_invalido(api_client, rubro, valor, mensaje):
    response = crear_producto(api_client, rubro=rubro.id, stock_minimo=valor)
    assert response.status_code == 400
    assert response.data["stock_minimo"] == [mensaje]


@pytest.mark.parametrize(
    ("valor", "mensaje"),
    [
        ("abc", "El precio tiene que ser un número."),
        ("0", "El precio debe ser mayor a cero."),
        ("12345678901", "El precio no puede tener más de 10 dígitos enteros."),
        ("1.123", "El precio no puede tener más de 2 decimales."),
    ],
)
def test_producto_precio_invalido(api_client, rubro, valor, mensaje):
    response = crear_producto(api_client, rubro=rubro.id, precio=valor)
    assert response.status_code == 400
    assert response.data["precio"] == [mensaje]


def test_producto_en_rubro_inactivo(api_client, rubro):
    rubro.activo = False
    rubro.save()
    response = crear_producto(api_client, rubro=rubro.id)
    assert response.status_code == 400
    assert response.data["rubro"] == ["No se puede asignar un producto activo a un rubro inactivo."]


# --- Rubros: errores por campo -------------------------------------------------


@pytest.mark.parametrize("nombre", ["Cemento", "cemento", "  CEMENTO "])
def test_rubro_repetido_tiene_un_solo_mensaje(api_client, rubro, nombre):
    response = api_client.post(URL_RUBROS, {"nombre": nombre}, format="json")
    assert response.status_code == 400
    assert response.data["nombre"] == [f'Ya existe un rubro llamado "{nombre.strip()}".']


@pytest.mark.parametrize("nombre", ["", "   "])
def test_rubro_sin_nombre(api_client, nombre):
    response = api_client.post(URL_RUBROS, {"nombre": nombre}, format="json")
    assert response.status_code == 400
    assert response.data["nombre"] == ["Falta completar el nombre del rubro."]


def test_rubro_sin_nombre_en_el_pedido(api_client):
    response = api_client.post(URL_RUBROS, {}, format="json")
    assert response.status_code == 400
    assert response.data["nombre"] == ["Falta completar el nombre del rubro."]


def test_rubro_textos_demasiado_largos(api_client):
    response = api_client.post(
        URL_RUBROS, {"nombre": "x" * 101, "descripcion": "x" * 201}, format="json"
    )
    assert response.status_code == 400
    assert response.data["nombre"] == ["El nombre del rubro no puede tener más de 100 caracteres."]
    assert response.data["descripcion"] == [
        "La descripción del rubro no puede tener más de 200 caracteres."
    ]


# --- Movimientos ----------------------------------------------------------------


def test_movimiento_con_stock_insuficiente_dice_producto_y_cantidades(api_client, producto):
    response = api_client.post(
        URL_MOVIMIENTOS,
        {"producto": producto.id, "tipo": "SALIDA", "cantidad": 25},
        format="json",
    )
    assert response.status_code == 400
    assert response.data["cantidad"] == [
        'Stock insuficiente para "Cemento Portland 50kg": hay 20 y el movimiento descuenta 25.'
    ]


def test_movimiento_con_tipo_invalido(api_client, producto):
    response = api_client.post(
        URL_MOVIMIENTOS,
        {"producto": producto.id, "tipo": "INVENTADO", "cantidad": 1},
        format="json",
    )
    assert response.status_code == 400
    assert response.data["tipo"] == [
        'El tipo de movimiento "INVENTADO" no es válido. Usá ENTRADA, SALIDA, AJUSTE o DEVOLUCION.'
    ]


def test_movimiento_con_producto_inexistente(api_client):
    response = api_client.post(
        URL_MOVIMIENTOS, {"producto": 99999, "tipo": "ENTRADA", "cantidad": 1}, format="json"
    )
    assert response.status_code == 400
    assert response.data["producto"] == ["El producto elegido no existe."]


def test_movimiento_sin_datos(api_client):
    response = api_client.post(URL_MOVIMIENTOS, {}, format="json")
    assert response.status_code == 400
    assert response.data["producto"] == ["Falta elegir el producto."]
    assert response.data["tipo"] == ["Falta elegir el tipo de movimiento."]
    assert response.data["cantidad"] == ["Falta completar la cantidad."]


def test_movimiento_con_cantidad_no_numerica(api_client, producto):
    response = api_client.post(
        URL_MOVIMIENTOS,
        {"producto": producto.id, "tipo": "ENTRADA", "cantidad": "abc"},
        format="json",
    )
    assert response.status_code == 400
    assert response.data["cantidad"] == ["La cantidad tiene que ser un número entero."]


# --- 404 ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "mensaje"),
    [
        (f"{URL_PRODUCTOS}99999/", "El producto pedido no existe."),
        (f"{URL_RUBROS}99999/", "El rubro pedido no existe."),
        (f"{URL_MOVIMIENTOS}99999/", "El movimiento de inventario pedido no existe."),
    ],
)
def test_recurso_inexistente_dice_cual(api_client, url, mensaje):
    response = api_client.get(url)
    assert response.status_code == 404
    assert response.data == {"detail": mensaje}


def test_editar_producto_inexistente(api_client):
    response = api_client.patch(f"{URL_PRODUCTOS}99999/", {"nombre": "X"}, format="json")
    assert response.status_code == 404
    assert response.data == {"detail": "El producto pedido no existe."}


def test_pagina_inexistente(api_client):
    response = api_client.get(f"{URL_PRODUCTOS}?page=999")
    assert response.status_code == 404
    assert response.data == {"detail": "La página pedida no existe."}


# --- 409 -------------------------------------------------------------------------


def test_baja_bloqueada_conserva_su_mensaje(api_client, producto):
    response = api_client.delete(f"{URL_PRODUCTOS}{producto.id}/")
    assert response.status_code == 409
    assert response.data == {"detail": "No se puede dar de baja un producto con stock disponible."}


# --- Sesión, método y formato -----------------------------------------------------


def test_sin_sesion():
    response = APIClient().get(URL_PRODUCTOS)
    assert response.status_code == 401
    assert response.data == {
        "detail": "No iniciaste sesión. Ingresá con tu usuario para continuar."
    }


def test_token_invalido():
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer token-que-no-existe")
    response = client.get(URL_PRODUCTOS)
    assert response.status_code == 401
    assert response.data == {"detail": "Tu sesión venció o no es válida. Volvé a iniciar sesión."}


def test_metodo_no_permitido(api_client):
    response = api_client.put(f"{URL_MOVIMIENTOS}1/", {}, format="json")
    assert response.status_code == 405
    assert response.data == {"detail": "La operación PUT no está permitida en este recurso."}


def test_json_mal_formado(api_client):
    response = api_client.generic(
        "POST", URL_RUBROS, data="{nombre: ", content_type="application/json"
    )
    assert response.status_code == 400
    assert response.data == {"detail": "Los datos enviados no tienen un formato JSON válido."}


def test_formato_no_soportado(api_client):
    response = api_client.generic("POST", URL_RUBROS, data="nombre", content_type="text/plain")
    assert response.status_code == 415
    assert response.data == {
        "detail": "El formato de los datos enviados no es compatible. Se espera JSON."
    }


# --- 500 ----------------------------------------------------------------------------


def test_error_no_controlado_responde_json_con_codigo_500(api_client, monkeypatch):
    def falla(_rubro):
        raise RuntimeError("falla inesperada")

    monkeypatch.setattr(services, "dar_de_baja_rubro", falla)
    rubro = Rubro.objects.create(nombre="Arena")

    response = api_client.delete(f"{URL_RUBROS}{rubro.id}/")

    assert response.status_code == 500
    assert response["Content-Type"] == "application/json"
    assert response.json() == {"detail": MENSAJE_ERROR_INTERNO}
    rubro.refresh_from_db()
    assert rubro.activo is True
