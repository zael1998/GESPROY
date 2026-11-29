"""API móvil de gestión de tareas; comparte permisos y formularios con la web."""

import json
from functools import wraps
from decimal import Decimal

from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.db.models.deletion import ProtectedError
from django.http import JsonResponse, Http404
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from horas.calendario import proyectos_del_investigador as proyectos_imputables
from horas.forms import TareaForm
from horas.models import RegistroHoras, Tarea
from horas.views import (
    obtener_descendientes,
    ordenar_tareas_en_arbol,
    puede_gestionar_tareas,
)
from proyectos.models import Proyecto
from .views import proyectos_del_investigador


def error_json(mensaje, estado=400):
    return JsonResponse({"error": mensaje}, status=estado)


def acceso_api(vista):
    @wraps(vista)
    def envolver(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.is_active:
            return error_json("Debes iniciar sesión.", 401)
        try:
            return vista(request, *args, **kwargs)
        except Http404:
            return error_json("Proyecto o tarea no disponible.", 404)
        except ValidationError as error:
            return error_json("; ".join(error.messages))
        except ProtectedError:
            return error_json(
                "No se puede eliminar la tarea porque tiene datos asociados.", 409
            )

    return envolver


def obtener_proyecto(request, proyecto_id, bloquear=False):
    proyectos, investigador = proyectos_del_investigador(request.user)
    if bloquear:
        # Bloquea el proyecto sin aplicar SELECT FOR UPDATE a un DISTINCT.
        if not proyectos.filter(pk=proyecto_id).exists():
            raise Http404
        proyecto = get_object_or_404(
            Proyecto.objects.select_for_update(), pk=proyecto_id
        )
        if not proyectos.filter(pk=proyecto_id).exists():
            raise Http404
    else:
        proyecto = get_object_or_404(proyectos, pk=proyecto_id)
    return proyecto, investigador


def datos_tarea(tarea, puede_imputar=False, horas_reales=None):
    responsable = tarea.responsable_investigador
    return {
        "id": tarea.pk,
        "nombre": tarea.nombre,
        "descripcion": tarea.descripcion,
        "fecha_inicio": tarea.fecha_inicio.isoformat(),
        "fecha_fin": tarea.fecha_fin.isoformat() if tarea.fecha_fin else None,
        "horas_estimadas": str(tarea.horas_estimadas),
        "horas_reales": str(
            horas_reales if horas_reales is not None else Decimal("0.00")
        ),
        "tarea_padre_id": tarea.tarea_padre_id,
        "responsable_investigador_id": tarea.responsable_investigador_id,
        "responsable": (str(responsable).strip() or responsable.usuario.username)
        if responsable
        else None,
        "finalizada": tarea.finalizada,
        "nivel": getattr(tarea, "nivel", 0),
        "puede_imputar": puede_imputar and not tarea.finalizada,
    }


def guardar_tarea(request, proyecto, tarea=None):
    try:
        datos = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return error_json("El JSON enviado no es válido.")
    if not isinstance(datos, dict):
        return error_json("Los datos enviados no son válidos.")
    campos = TareaForm.Meta.fields
    if any(isinstance(datos.get(campo), (list, dict, bool)) for campo in campos):
        return error_json("Los campos enviados no son válidos.")
    # PUT y POST reciben el formulario completo, no modifican el estado.
    formulario = TareaForm(datos, proyecto=proyecto, instance=tarea)
    if not formulario.is_valid():
        return JsonResponse(
            {
                "error": "Revisa los datos de la tarea.",
                "campos": formulario.errors.get_json_data(),
            },
            status=400,
        )
    guardada = formulario.save()
    return JsonResponse(
        {
            "mensaje": "Tarea actualizada correctamente."
            if tarea is not None
            else "Tarea creada correctamente.",
            "tarea_id": guardada.pk,
        },
        status=200 if tarea is not None else 201,
    )


@login_not_required
@never_cache
@require_http_methods(["GET", "POST"])
@csrf_protect
@acceso_api
def tareas_proyecto(request, proyecto_id):
    if request.method == "POST":
        with transaction.atomic():
            proyecto, _ = obtener_proyecto(request, proyecto_id, bloquear=True)
            if not puede_gestionar_tareas(request.user, proyecto):
                return error_json("No tienes permiso para gestionar las tareas.", 403)
            return guardar_tarea(request, proyecto)

    proyecto, investigador = obtener_proyecto(request, proyecto_id)
    puede_gestionar = puede_gestionar_tareas(request.user, proyecto)
    puede_imputar = (
        proyecto.estado == "PROCESO"
        and investigador is not None
        and proyectos_imputables(investigador).filter(pk=proyecto.pk).exists()
    )
    tareas = list(
        Tarea.objects.filter(proyecto=proyecto)
        .select_related("responsable_investigador__usuario", "tarea_padre")
        .order_by("fecha_inicio", "pk")
    )
    horas = dict(
        RegistroHoras.objects.filter(tarea__proyecto=proyecto)
        .values("tarea_id")
        .annotate(total=Sum("horas"))
        .values_list("tarea_id", "total")
    )
    investigadores = []
    if puede_gestionar:
        formulario = TareaForm(proyecto=proyecto)
        for inv in (
            formulario.fields["responsable_investigador"]
            .queryset.select_related("usuario")
            .order_by("usuario__last_name", "usuario__first_name", "pk")
        ):
            investigadores.append(
                {"id": inv.pk, "nombre": str(inv).strip() or inv.usuario.username}
            )
    return JsonResponse(
        {
            "proyecto": {
                "id": proyecto.pk,
                "nombre": proyecto.nombre,
                "acronimo": proyecto.acronimo,
                "estado": proyecto.estado,
            },
            "tareas": [
                datos_tarea(t, puede_imputar, horas.get(t.pk))
                for t in ordenar_tareas_en_arbol(tareas)
            ],
            "puede_gestionar": puede_gestionar,
            "investigadores": investigadores,
        }
    )


@login_not_required
@never_cache
@require_http_methods(["PUT", "DELETE"])
@csrf_protect
@acceso_api
def gestionar_tarea(request, proyecto_id, tarea_id):
    with transaction.atomic():
        proyecto, _ = obtener_proyecto(request, proyecto_id, bloquear=True)
        if not puede_gestionar_tareas(request.user, proyecto):
            return error_json("No tienes permiso para gestionar las tareas.", 403)
        tarea = get_object_or_404(
            Tarea.objects.select_for_update(), pk=tarea_id, proyecto=proyecto
        )
        if request.method == "PUT":
            return guardar_tarea(request, proyecto, tarea)
        if Tarea.objects.filter(tarea_padre=tarea).exists():
            return error_json("No puedes eliminar una tarea con subtareas.", 409)
        if RegistroHoras.objects.filter(tarea=tarea).exists():
            return error_json(
                "No puedes eliminar una tarea con horas registradas.", 409
            )
        tarea.delete()
        return JsonResponse({"mensaje": "Tarea eliminada correctamente."})


@login_not_required
@never_cache
@require_http_methods(["POST"])
@csrf_protect
@acceso_api
def cambiar_estado_tarea(request, proyecto_id, tarea_id, accion):
    if accion not in ("finalizar", "reabrir"):
        return error_json("Acción no disponible.", 404)
    with transaction.atomic():
        proyecto, _ = obtener_proyecto(request, proyecto_id, bloquear=True)
        if not puede_gestionar_tareas(request.user, proyecto):
            return error_json("No tienes permiso para gestionar las tareas.", 403)
        tarea = get_object_or_404(
            Tarea.objects.select_for_update(), pk=tarea_id, proyecto=proyecto
        )
        if accion == "finalizar":
            ids = [tarea.pk] + obtener_descendientes(tarea)
            Tarea.objects.filter(proyecto=proyecto, pk__in=ids).update(finalizada=True)
            mensaje = "Tarea y subtareas finalizadas correctamente."
        else:
            ids = {tarea.pk}
            padre = tarea.tarea_padre
            while (
                padre is not None
                and padre.pk not in ids
                and padre.proyecto_id == proyecto.pk
            ):
                ids.add(padre.pk)
                padre = padre.tarea_padre
            Tarea.objects.filter(proyecto=proyecto, pk__in=ids).update(finalizada=False)
            mensaje = "Tarea reabierta correctamente."
        return JsonResponse({"mensaje": mensaje})
