import json
from django.contrib.auth.decorators import login_not_required
from django.db import transaction
from django.http import JsonResponse, Http404
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from horas.forms import ComentarioTareaForm
from horas.models import ComentarioTarea, Tarea
from horas.views import puede_comentar_tarea
from .tareas_views import acceso_api, error_json, obtener_proyecto


def contexto(request, proyecto_id, tarea_id, bloquear=False):
    proyecto, _ = obtener_proyecto(request, proyecto_id, bloquear=bloquear)
    if proyecto.estado not in ("PROCESO", "FINALIZADO"):
        raise Http404
    tareas = Tarea.objects.filter(proyecto=proyecto)
    if bloquear:
        tareas = tareas.select_for_update()
    tarea = get_object_or_404(tareas, pk=tarea_id)
    return proyecto, tarea


def datos_comentario(comentario, usuario, permitido):
    propio = permitido and comentario.autor_id == usuario.pk
    return {
        "id": comentario.pk,
        "autor": comentario.autor.get_full_name() or comentario.autor.username,
        "contenido": comentario.contenido,
        "fecha_creacion": comentario.fecha_creacion.isoformat(),
        "puede_editar": propio,
        "puede_eliminar": propio,
    }


def validar_comentario(request):
    try:
        datos = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, error_json("JSON no válido.")
    if not isinstance(datos, dict) or not isinstance(datos.get("contenido"), str):
        return None, error_json("Introduce un comentario válido.")
    contenido = datos["contenido"].strip()
    if len(contenido) > 2000:
        return None, error_json("El comentario no puede superar los 2000 caracteres.")
    formulario = ComentarioTareaForm({"contenido": contenido})
    if not formulario.is_valid():
        return None, JsonResponse(
            {
                "error": "Revisa el comentario.",
                "campos": formulario.errors.get_json_data(),
            },
            status=400,
        )
    return formulario.cleaned_data["contenido"], None


@login_not_required
@never_cache
@require_http_methods(["GET", "POST"])
@csrf_protect
@acceso_api
def comentarios_tarea(request, proyecto_id, tarea_id):
    if request.method == "GET":
        proyecto, tarea = contexto(request, proyecto_id, tarea_id)
        permitido = puede_comentar_tarea(request.user, proyecto, tarea)
        comentarios = (
            ComentarioTarea.objects.filter(tarea=tarea)
            .select_related("autor")
            .order_by("fecha_creacion", "pk")
        )
        return JsonResponse(
            {
                "puede_comentar": permitido,
                "comentarios": [
                    datos_comentario(c, request.user, permitido) for c in comentarios
                ],
            }
        )

    with transaction.atomic():
        proyecto, tarea = contexto(request, proyecto_id, tarea_id, bloquear=True)
        if not puede_comentar_tarea(request.user, proyecto, tarea):
            return error_json("No tienes permiso para comentar.", 403)
        contenido, error = validar_comentario(request)
        if error is not None:
            return error
        comentario = ComentarioTarea.objects.create(
            tarea=tarea, autor=request.user, contenido=contenido
        )
        return JsonResponse(
            {
                "mensaje": "Comentario publicado.",
                "comentario": datos_comentario(comentario, request.user, True),
            },
            status=201,
        )


@login_not_required
@never_cache
@require_http_methods(["PATCH", "DELETE"])
@csrf_protect
@acceso_api
def gestionar_comentario(request, proyecto_id, tarea_id, comentario_id):
    with transaction.atomic():
        proyecto, tarea = contexto(request, proyecto_id, tarea_id, bloquear=True)
        comentario = get_object_or_404(
            ComentarioTarea.objects.select_for_update(), pk=comentario_id, tarea=tarea
        )
        if (
            not puede_comentar_tarea(request.user, proyecto, tarea)
            or comentario.autor_id != request.user.pk
        ):
            return error_json(
                "Solo puedes modificar tus propios comentarios cuando tienes permiso para comentar.",
                403,
            )
        if request.method == "DELETE":
            comentario.delete()
            return JsonResponse({"mensaje": "Comentario eliminado."})
        contenido, error = validar_comentario(request)
        if error is not None:
            return error
        comentario.contenido = contenido
        comentario.save(update_fields=["contenido"])
        return JsonResponse(
            {
                "mensaje": "Comentario actualizado.",
                "comentario": datos_comentario(comentario, request.user, True),
            }
        )
