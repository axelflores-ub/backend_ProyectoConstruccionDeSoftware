"""Asignación del código de producto (serie ART-0001, ART-0002, ...)."""

import threading

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from rest_framework.test import APIClient

from apps.SCM.models import Producto

pytestmark = pytest.mark.django_db

URL = "/api/scm/productos/"


def alta(api_client, **datos):
    return api_client.post(URL, {"nombre": "Ladrillo", "stock_minimo": 0, **datos}, format="json")


def existente(codigo, **datos):
    return Producto.objects.create(codigo=codigo, nombre=codigo, **datos)


def test_el_primer_producto_recibe_art_0001(api_client):
    response = alta(api_client)

    assert response.status_code == 201
    assert response.data["codigo"] == "ART-0001"


def test_los_codigos_son_consecutivos(api_client):
    assert [alta(api_client).data["codigo"] for _ in range(3)] == [
        "ART-0001",
        "ART-0002",
        "ART-0003",
    ]


def test_despues_de_9999_se_suma_un_digito(api_client):
    existente("ART-9999")

    assert alta(api_client).data["codigo"] == "ART-10000"
    # Como texto "ART-9999" > "ART-10000": acá se rompería una serie mal ordenada.
    assert alta(api_client).data["codigo"] == "ART-10001"


def test_ignora_los_codigos_que_no_son_de_la_serie(api_client):
    existente("CEM-9000")
    existente("ART-12B")
    existente("ART-0007")

    assert alta(api_client).data["codigo"] == "ART-0008"


def test_no_reutiliza_el_codigo_de_un_producto_dado_de_baja(api_client):
    existente("ART-0001")
    existente("ART-0002", activo=False)

    assert alta(api_client).data["codigo"] == "ART-0003"


def test_soporta_un_numero_manual_muy_grande(api_client):
    existente("ART-" + "9" * 30)

    assert alta(api_client).data["codigo"] == "ART-1" + "0" * 30


def test_respeta_el_codigo_enviado(api_client):
    assert alta(api_client, codigo="CEM-001").data["codigo"] == "CEM-001"


def test_codigo_repetido_con_otras_mayusculas_da_400(api_client):
    existente("ART-0001")

    response = alta(api_client, codigo="art-0001")

    assert response.status_code == 400
    assert response.data["codigo"] == ['Ya existe un producto con el código "art-0001".']


def test_editar_sin_enviar_codigo_lo_conserva(api_client):
    producto = existente("ART-0005")

    response = api_client.put(f"{URL}{producto.id}/", {"nombre": "Renombrado"}, format="json")

    assert response.status_code == 200
    assert response.data["codigo"] == "ART-0005"


def altas_simultaneas(cantidad, **datos):
    """Hace N POST a la vez, cada uno con su conexión, y devuelve las respuestas."""
    usuario = get_user_model().objects.create_user(username="concurrente", password="x")
    barrera = threading.Barrier(cantidad)
    respuestas = []

    def trabajo():
        try:
            cliente = APIClient()
            cliente.force_authenticate(user=usuario)
            barrera.wait()
            respuestas.append(alta(cliente, **datos))
        finally:
            connection.close()

    hilos = [threading.Thread(target=trabajo) for _ in range(cantidad)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join()
    return respuestas


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_altas_simultaneas_reciben_codigos_distintos():
    respuestas = altas_simultaneas(8)

    assert [r.status_code for r in respuestas] == [201] * 8
    assert sorted(r.data["codigo"] for r in respuestas) == [f"ART-{n:04d}" for n in range(1, 9)]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_altas_simultaneas_con_el_mismo_codigo_manual_crean_una_sola():
    respuestas = altas_simultaneas(5, codigo="CEM-001")

    assert sorted(r.status_code for r in respuestas) == [201, 400, 400, 400, 400]
    assert Producto.objects.filter(codigo="CEM-001").count() == 1
