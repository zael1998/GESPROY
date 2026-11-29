import json

from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from horas.models import (
    RegistroHoras,
    CierreMensualHoras,
    HistorialValidacionHoras,
)

from horas.registros import EditarRegistroForm
from usuarios.models import Investigador


# ==========================================
# FUNCIONES AUXILIARES
# ==========================================


def buscar_registro(usuario, registro_id, bloqueo=False):

    consulta = RegistroHoras.objects.filter(
        investigador__usuario=usuario
    ).select_related("tarea__proyecto")

    if bloqueo:
        consulta = consulta.select_for_update()

    return consulta.filter(pk=registro_id).first()


# ==========================================
# COMPROBAR PERMISOS
# ==========================================


def motivo_bloqueo(registro, eliminar=False):

    if registro.validado:
        return "Este registro ya está validado. Solicita su reapertura."

    proyecto = registro.tarea.proyecto

    if proyecto.estado != "PROCESO":
        return "Solo puedes modificar registros de proyectos en proceso."

    mes_cerrado = CierreMensualHoras.objects.filter(
        investigador_id=registro.investigador_id,
        proyecto_id=proyecto.pk,
        anio=registro.fecha.year,
        mes=registro.fecha.month,
    ).exists()

    if mes_cerrado:
        return "Este mes está cerrado. Solicita su reapertura."

    if eliminar:
        tiene_historial = HistorialValidacionHoras.objects.filter(
            registro=registro
        ).exists()

        if tiene_historial:
            return (
                "Este registro conserva historial de validación y no puede eliminarse."
            )

    return None


# ==========================================
# CONVERTIR REGISTRO A JSON
# ==========================================


def datos_registro(registro):

    return {
        "id": registro.pk,
        "fecha": registro.fecha.isoformat(),
        "fecha_fin": (registro.fecha_fin.isoformat() if registro.fecha_fin else None),
        "es_periodo": registro.fecha_fin is not None,
        "horas": str(registro.horas),
        "descripcion": registro.descripcion,
        "validado": registro.validado,
        "tarea": {
            "id": registro.tarea.pk,
            "nombre": registro.tarea.nombre,
        },
        "proyecto": {
            "id": registro.tarea.proyecto.pk,
            "acronimo": registro.tarea.proyecto.acronimo,
        },
    }


# ==========================================
# CONSULTAR, EDITAR O ELIMINAR
# ==========================================


@login_not_required
@require_http_methods(["GET", "PATCH", "DELETE"])
@csrf_protect
def gestionar_registro(request, registro_id):

    if not request.user.is_authenticated:
        return JsonResponse(
            {"error": "Debes iniciar sesión."},
            status=401,
        )

    # ======================================
    # CONSULTAR REGISTRO
    # ======================================

    if request.method == "GET":
        registro = buscar_registro(
            request.user,
            registro_id,
        )

        if registro is None:
            return JsonResponse(
                {"error": "Registro no encontrado."},
                status=404,
            )

        puede_editar = motivo_bloqueo(registro) is None

        puede_eliminar = motivo_bloqueo(registro, eliminar=True) is None

        return JsonResponse(
            {
                "registro": datos_registro(registro),
                "puede_editar": puede_editar,
                "puede_eliminar": puede_eliminar,
            }
        )

    # ======================================
    # EDITAR O ELIMINAR
    # ======================================

    with transaction.atomic():
        investigador = (
            Investigador.objects.select_for_update()
            .filter(usuario=request.user)
            .first()
        )

        if investigador is None:
            return JsonResponse(
                {"error": "No tienes perfil de investigador."},
                status=403,
            )

        registro = buscar_registro(
            request.user,
            registro_id,
            bloqueo=True,
        )

        if registro is None:
            return JsonResponse(
                {"error": "Registro no encontrado."},
                status=404,
            )

        eliminar = request.method == "DELETE"

        bloqueo = motivo_bloqueo(
            registro,
            eliminar=eliminar,
        )

        if bloqueo is not None:
            return JsonResponse(
                {"error": bloqueo},
                status=403,
            )

        # ==================================
        # ELIMINAR REGISTRO
        # ==================================

        if eliminar:
            try:
                registro.delete()

            except ValidationError as error:
                return JsonResponse(
                    {"error": "; ".join(error.messages)},
                    status=400,
                )

            return JsonResponse({"mensaje": "Registro eliminado correctamente."})

        # ==================================
        # RECIBIR LOS DATOS DE REACT
        # ==================================

        try:
            datos = json.loads(request.body.decode("utf-8"))

        except (ValueError, UnicodeDecodeError):
            return JsonResponse(
                {"error": "El JSON enviado no es válido."},
                status=400,
            )

        if not isinstance(datos, dict):
            return JsonResponse(
                {"error": "Los datos no son válidos."},
                status=400,
            )

        # ==================================
        # PREPARAR LOS DATOS DEL FORMULARIO
        # ==================================

        datos_formulario = {
            "fecha": datos.get("fecha", registro.fecha.isoformat()),
            "fecha_fin": datos.get(
                "fecha_fin",
                registro.fecha_fin.isoformat() if registro.fecha_fin else None,
            ),
            "horas": datos.get("horas", str(registro.horas)),
            "descripcion": datos.get("descripcion", registro.descripcion),
        }

        # ==================================
        # VALIDAR MEDIANTE EL FORMULARIO WEB
        # ==================================

        formulario = EditarRegistroForm(
            datos_formulario,
            registro=registro,
        )

        if not formulario.is_valid():
            return JsonResponse(
                {
                    "error": "Revisa los datos.",
                    "campos": formulario.errors.get_json_data(),
                },
                status=400,
            )

        datos_limpios = formulario.cleaned_data

        # ==================================
        # ACTUALIZAR REGISTRO
        # ==================================

        registro.fecha = datos_limpios["fecha"]

        if formulario.es_periodo:
            registro.fecha_fin = datos_limpios["fecha_fin"]

        else:
            registro.fecha_fin = None

        registro.horas = datos_limpios["horas"]

        registro.descripcion = datos_limpios["descripcion"]

        # ==================================
        # GUARDAR EN LA BASE DE DATOS
        # ==================================

        try:
            registro.save(
                update_fields=[
                    "fecha",
                    "fecha_fin",
                    "horas",
                    "descripcion",
                ]
            )

        except ValidationError as error:
            return JsonResponse(
                {"error": "; ".join(error.messages)},
                status=400,
            )

        return JsonResponse(
            {
                "mensaje": "Registro actualizado correctamente.",
                "registro": datos_registro(registro),
            }
        )
