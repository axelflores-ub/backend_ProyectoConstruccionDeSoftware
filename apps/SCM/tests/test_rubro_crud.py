import pytest
from rest_framework.test import APIClient

from apps.SCM.models import Producto, Rubro

pytestmark = pytest.mark.django_db

URL = "/api/scm/rubros/"


def test_listar_rubros_ordenados_por_nombre(api_client):
    Rubro.objects.create(nombre="Pinturas")
    Rubro.objects.create(nombre="Arena")
    Rubro.objects.create(nombre="Herramientas")

    response = api_client.get(URL)

    assert response.status_code == 200
    assert [r["nombre"] for r in response.data["results"]] == ["Arena", "Herramientas", "Pinturas"]


def test_listar_rubros_con_ordering_descendente(api_client):
    Rubro.objects.create(nombre="Arena")
    Rubro.objects.create(nombre="Pinturas")

    response = api_client.get(f"{URL}?ordering=-nombre")

    assert [r["nombre"] for r in response.data["results"]] == ["Pinturas", "Arena"]


def test_buscar_rubro_por_nombre(api_client):
    Rubro.objects.create(nombre="Pinturas")
    Rubro.objects.create(nombre="Arena")

    response = api_client.get(f"{URL}?search=pint")

    assert response.status_code == 200
    assert [r["nombre"] for r in response.data["results"]] == ["Pinturas"]


def test_detalle_de_rubro(api_client, rubro):
    response = api_client.get(f"{URL}{rubro.id}/")

    assert response.status_code == 200
    assert response.data == {
        "id": rubro.id,
        "nombre": "Cemento",
        "descripcion": "Bolsas y a granel",
        "activo": True,
    }


def test_detalle_de_rubro_inexistente_da_404(api_client):
    assert api_client.get(f"{URL}99999/").status_code == 404


def test_crear_rubro_sin_nombre_da_400(api_client):
    response = api_client.post(URL, {"descripcion": "Sin nombre"}, format="json")

    assert response.status_code == 400
    assert "nombre" in response.data


def test_put_reemplaza_el_rubro(api_client, rubro):
    response = api_client.put(
        f"{URL}{rubro.id}/", {"nombre": "Cales", "descripcion": "Cal hidratada"}, format="json"
    )

    assert response.status_code == 200
    rubro.refresh_from_db()
    assert (rubro.nombre, rubro.descripcion) == ("Cales", "Cal hidratada")


def test_patch_modifica_solo_lo_enviado(api_client, rubro):
    response = api_client.patch(f"{URL}{rubro.id}/", {"descripcion": "Nueva"}, format="json")

    assert response.status_code == 200
    rubro.refresh_from_db()
    assert rubro.nombre == "Cemento"
    assert rubro.descripcion == "Nueva"


def test_editar_rubro_con_nombre_de_otro_da_400(api_client, rubro):
    Rubro.objects.create(nombre="Arena")

    response = api_client.patch(f"{URL}{rubro.id}/", {"nombre": "arena"}, format="json")

    assert response.status_code == 400
    assert "nombre" in response.data
    rubro.refresh_from_db()
    assert rubro.nombre == "Cemento"


# --- Baja lógica -------------------------------------------------------
#
# DELETE ya no borra físicamente: marca activo=False y conserva la fila.
# Bloquea solo si el rubro tiene algún producto ACTIVO asociado. Si todos
# los productos asociados están inactivos, la baja se permite. Nunca da de
# baja en cascada a sus productos.


def test_baja_rubro_sin_productos_es_logica_y_conserva_la_fila(api_client):
    rubro = Rubro.objects.create(nombre="Vacío")

    response = api_client.delete(f"{URL}{rubro.id}/")

    assert response.status_code == 204
    rubro.refresh_from_db()
    assert rubro.activo is False
    assert Rubro.objects.filter(pk=rubro.pk).exists()


def test_baja_rubro_con_productos_activos_da_409(api_client, producto):
    api_client.raise_request_exception = False

    response = api_client.delete(f"{URL}{producto.rubro_id}/")

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "No se puede dar de baja un rubro con productos activos."
    )
    rubro = Rubro.objects.get(pk=producto.rubro_id)
    assert rubro.activo is True


def test_baja_rubro_con_productos_activos_no_lo_modifica(api_client, producto):
    """Ante el 409, el rubro y su producto deben seguir existiendo sin cambios."""
    api_client.raise_request_exception = False

    api_client.delete(f"{URL}{producto.rubro_id}/")

    assert Rubro.objects.filter(pk=producto.rubro_id).exists()
    producto.refresh_from_db()
    assert producto.rubro_id is not None


def test_baja_rubro_con_todos_sus_productos_inactivos_da_204(api_client, rubro):
    p = Producto.objects.create(
        codigo="INACT-001", nombre="Inactivo", rubro=rubro, stock_actual=0
    )
    assert api_client.delete(f"/api/scm/productos/{p.id}/").status_code == 204

    response = api_client.delete(f"{URL}{rubro.id}/")

    assert response.status_code == 204
    rubro.refresh_from_db()
    assert rubro.activo is False
    assert Rubro.objects.filter(pk=rubro.pk).exists()


def test_baja_rubro_no_da_de_baja_en_cascada_sus_productos(api_client, rubro):
    p = Producto.objects.create(
        codigo="INACT-002", nombre="Inactivo", rubro=rubro, stock_actual=0
    )
    api_client.delete(f"/api/scm/productos/{p.id}/")

    api_client.delete(f"{URL}{rubro.id}/")

    p.refresh_from_db()
    assert p.activo is False  # ya estaba inactivo por su propia baja, no por la del rubro


def test_baja_rubro_repetida_es_idempotente(api_client):
    rubro = Rubro.objects.create(nombre="Vacío")

    primera = api_client.delete(f"{URL}{rubro.id}/")
    segunda = api_client.delete(f"{URL}{rubro.id}/")

    assert primera.status_code == 204
    assert segunda.status_code == 204
    rubro.refresh_from_db()
    assert rubro.activo is False


def test_listado_de_rubros_excluye_inactivos_por_defecto(api_client):
    Rubro.objects.create(nombre="Activo")
    inactivo = Rubro.objects.create(nombre="Inactivo")
    api_client.delete(f"{URL}{inactivo.id}/")

    response = api_client.get(URL)

    assert [r["nombre"] for r in response.data["results"]] == ["Activo"]


def test_listado_de_rubros_incluir_inactivos(api_client):
    Rubro.objects.create(nombre="Activo")
    inactivo = Rubro.objects.create(nombre="Inactivo")
    api_client.delete(f"{URL}{inactivo.id}/")

    response = api_client.get(f"{URL}?incluir_inactivos=true")

    nombres = sorted(r["nombre"] for r in response.data["results"])
    assert nombres == ["Activo", "Inactivo"]


@pytest.mark.parametrize("metodo", ["get", "post"])
def test_rubros_sin_token_da_401(metodo):
    response = getattr(APIClient(), metodo)(URL, {"nombre": "X"}, format="json")

    assert response.status_code == 401
