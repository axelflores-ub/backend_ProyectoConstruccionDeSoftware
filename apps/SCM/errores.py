"""Manejo de errores del módulo SCM.

Mantiene la forma estándar de DRF (errores por campo en un 400 y
{"detail": "..."} en el resto), así las pantallas que ya leen SCM siguen
funcionando, pero garantiza que todo error tenga un mensaje en español que
diga qué falló:

- 404 dice qué recurso no existe (producto, rubro o movimiento).
- Una página inexistente lo dice.
- 401, 403, 405, 415 y un JSON mal formado tienen textos propios.
- Un error no controlado responde JSON con el código 500 en lugar de la
  página HTML de Django, y queda registrado en el log.
"""

import logging

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import set_rollback

from apps.core.exceptions import custom_exception_handler
from apps.SCM.models import MovimientoInventario, Producto, Rubro

logger = logging.getLogger(__name__)

MENSAJE_ERROR_INTERNO = "Error interno del servidor (500). Avisá a sistemas."

NO_ENCONTRADO_POR_MODELO = {
    Producto: "El producto pedido no existe.",
    Rubro: "El rubro pedido no existe.",
    MovimientoInventario: "El movimiento de inventario pedido no existe.",
}


def _modelo_de_la_vista(context):
    queryset = getattr(context.get("view"), "queryset", None)
    return getattr(queryset, "model", None)


def _es_pagina_inexistente(exc):
    return str(exc.detail) == str(PageNumberPagination.invalid_page_message)


def _mensaje_para(exc, context):
    """Texto propio para los errores que no son de validación."""
    if isinstance(exc, exceptions.NotFound | Http404):
        if isinstance(exc, exceptions.NotFound) and _es_pagina_inexistente(exc):
            return "La página pedida no existe."
        return NO_ENCONTRADO_POR_MODELO.get(
            _modelo_de_la_vista(context), "El recurso pedido no existe."
        )
    if isinstance(exc, exceptions.NotAuthenticated):
        return "No iniciaste sesión. Ingresá con tu usuario para continuar."
    if isinstance(exc, exceptions.AuthenticationFailed):
        return "Tu sesión venció o no es válida. Volvé a iniciar sesión."
    if isinstance(exc, exceptions.PermissionDenied | DjangoPermissionDenied):
        return "No tenés permiso para realizar esta acción."
    if isinstance(exc, exceptions.MethodNotAllowed):
        return f"La operación {context['request'].method} no está permitida en este recurso."
    if isinstance(exc, exceptions.UnsupportedMediaType):
        return "El formato de los datos enviados no es compatible. Se espera JSON."
    if isinstance(exc, exceptions.ParseError):
        return "Los datos enviados no tienen un formato JSON válido."
    return None


def _como_listas(errores):
    """Deja cada campo como lista de textos: {"cantidad": "x"} -> {"cantidad": ["x"]}."""
    if isinstance(errores, dict):
        return {
            campo: (valor if isinstance(valor, list | dict) else [valor])
            for campo, valor in errores.items()
        }
    if isinstance(errores, list):
        return {"non_field_errors": errores}
    return {"non_field_errors": [errores]}


def manejador_errores_scm(exc, context):
    response = custom_exception_handler(exc, context)

    if response is None:
        # Error no controlado: se registra y se responde JSON (no HTML).
        logger.exception("Error no controlado en SCM", exc_info=exc)
        set_rollback()
        return Response(
            {"detail": MENSAJE_ERROR_INTERNO},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if isinstance(exc, exceptions.ValidationError):
        response.data = _como_listas(response.data)
        return response

    mensaje = _mensaje_para(exc, context)
    if mensaje is not None:
        response.data = {"detail": mensaje}
    return response


class ErroresScmMixin:
    """Hace que el ViewSet use el manejador de errores de SCM."""

    def get_exception_handler(self):
        return manejador_errores_scm
