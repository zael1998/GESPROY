"""API móvil de validación de horas.

Reutiliza exactamente los permisos y las asignaciones de la web. Un administrador
puede reabrir horas desde el módulo web, pero nunca validarlas aquí.
"""

import json
from datetime import date

from django.contrib.auth.decorators import login_not_required
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST

from horas.models import CierreMensualHoras, HistorialValidacionHoras, RegistroHoras
from horas.validacion_informes import _es_validador, _registros_para_validar, _nombre
from proyectos.models import Proyecto

REGISTROS_POR_PAGINA = 100


def _autenticado(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Debes iniciar sesión."}, status=401)
    return None


def _permitido(request):
    if not _es_validador(request):
        return JsonResponse({"error": "No tienes permiso para validar horas."}, status=403)
    return None


def _leer_json(request):
    try:
        datos = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, JsonResponse({"error": "JSON no válido."}, status=400)
    if not isinstance(datos, dict):
        return None, JsonResponse({"error": "Se esperaba un objeto JSON."}, status=400)
    return datos, None


def _numero_entero(valor, minimo, maximo):
    # No aceptar booleanos como enteros y evitar valores truncados (ej. 1.5).
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        numero = valor
    elif isinstance(valor, str) and valor.isdecimal():
        numero = int(valor)
    else:
        return None
    return numero if minimo <= numero <= maximo else None


def _datos_registro(registro):
    proyecto = registro.tarea.proyecto
    return {
        "id": registro.pk,
        "investigador": {
            "id": registro.investigador_id,
            "nombre": _nombre(registro.investigador),
        },
        "proyecto": {
            "id": proyecto.pk,
            "acronimo": proyecto.acronimo,
            "nombre": proyecto.nombre,
        },
        "tarea": {
            "id": registro.tarea_id,
            "nombre": registro.tarea.nombre,
        },
        "fecha": registro.fecha.isoformat(),
        "fecha_fin": registro.fecha_fin.isoformat() if registro.fecha_fin else None,
        "horas": str(registro.horas),
        "descripcion": registro.descripcion,
    }


@login_not_required
@never_cache
@require_GET
def consultar_validacion(request):
    error = _autenticado(request)
    if error is not None:
        return error

    # MisHoras consulta este permiso sin descargar registros ni revelar horas.
    if request.GET.get("solo_permiso") == "1":
        return JsonResponse({"puede_validar": _es_validador(request)})

    error = _permitido(request)
    if error is not None:
        return error

    permitido = _registros_para_validar(request)
    filtro_proyecto = request.GET.get("proyecto", "")
    if filtro_proyecto:
        proyecto_id = _numero_entero(filtro_proyecto, 1, 2147483647)
        if proyecto_id is None:
            return JsonResponse({"error": "Proyecto inválido."}, status=400)
    else:
        proyecto_id = None

    offset = _numero_entero(request.GET.get("offset", "0"), 0, 100000000)
    if offset is None:
        return JsonResponse({"error": "Desplazamiento inválido."}, status=400)

    proyectos = list(
        Proyecto.objects.filter(
            pk__in=permitido.values("tarea__proyecto_id")
        ).order_by("acronimo", "pk").values("id", "acronimo", "nombre")
    )

    pendientes = permitido.filter(validado=False)
    if proyecto_id is not None:
        pendientes = pendientes.filter(tarea__proyecto_id=proyecto_id)

    total = pendientes.count()
    pagina = list(
        pendientes.select_related("investigador__usuario", "tarea__proyecto")
        .order_by(
            "investigador__usuario__last_name",
            "investigador__usuario__first_name",
            "-fecha",
            "pk",
        )[offset:offset + REGISTROS_POR_PAGINA]
    )

    return JsonResponse({
        "puede_validar": True,
        "numero_total": total,
        "registros": [_datos_registro(registro) for registro in pagina],
        "proyectos": proyectos,
        "siguiente_offset": (
            offset + len(pagina) if offset + len(pagina) < total else None
        ),
    })


@login_not_required
@never_cache
@require_POST
@csrf_protect
def validar_registro(request, registro_id):
    error = _autenticado(request) or _permitido(request)
    if error is not None:
        return error

    # Las asignaciones se comprueban de nuevo al guardar, nunca en React.
    with transaction.atomic():
        registro = (
            _registros_para_validar(request)
            .filter(pk=registro_id, validado=False)
            .select_for_update()
            .first()
        )
        if registro is None:
            return JsonResponse({"error": "Registro no disponible para validar."}, status=404)

        afectados = RegistroHoras.objects.filter(
            pk=registro.pk, validado=False
        ).update(
            validado=True,
            validado_por=request.user,
            fecha_validacion=timezone.now(),
        )
        if afectados:
            HistorialValidacionHoras.objects.create(
                registro=registro, accion="VALIDAR", usuario=request.user,
            )

    return JsonResponse({"mensaje": "Horas validadas correctamente."})


@login_not_required
@never_cache
@require_POST
@csrf_protect
def validar_mes(request):
    error = _autenticado(request) or _permitido(request)
    if error is not None:
        return error

    datos, error = _leer_json(request)
    if error is not None:
        return error

    investigador_id = _numero_entero(datos.get("investigador_id"), 1, 2147483647)
    anio = _numero_entero(datos.get("anio"), 2000, 2200)
    mes = _numero_entero(datos.get("mes"), 1, 12)
    proyecto_raw = datos.get("proyecto_id")
    proyecto_id = (
        None if proyecto_raw in (None, "")
        else _numero_entero(proyecto_raw, 1, 2147483647)
    )
    if investigador_id is None or anio is None or mes is None or (
        proyecto_raw not in (None, "") and proyecto_id is None
    ):
        return JsonResponse({"error": "Investigador, mes o proyecto no válidos."}, status=400)

    consulta = _registros_para_validar(request).filter(
        investigador_id=investigador_id,
        fecha__year=anio,
        fecha__month=mes,
        validado=False,
    )
    if proyecto_id is not None:
        consulta = consulta.filter(tarea__proyecto_id=proyecto_id)

    with transaction.atomic():
        registros = list(
            consulta.select_for_update().select_related("tarea").order_by("pk")
        )
        if not registros:
            return JsonResponse({"error": "No hay horas pendientes para ese mes."}, status=409)

        ids = [registro.pk for registro in registros]
        ahora = timezone.now()
        actualizados = RegistroHoras.objects.filter(
            pk__in=ids, validado=False
        ).update(
            validado=True,
            validado_por=request.user,
            fecha_validacion=ahora,
        )
        HistorialValidacionHoras.objects.bulk_create([
            HistorialValidacionHoras(
                registro=registro,
                accion="VALIDAR",
                usuario=request.user,
            )
            for registro in registros
        ])

        # Igual que la web: cerrar cada mes/proyecto afectado.
        proyectos_afectados = {r.tarea.proyecto_id for r in registros}
        for pid in proyectos_afectados:
            CierreMensualHoras.objects.get_or_create(
                proyecto_id=pid,
                investigador_id=investigador_id,
                anio=anio,
                mes=mes,
                defaults={"validado_por": request.user},
            )

    return JsonResponse({
        "mensaje": f"Se han validado {actualizados} registros y cerrado el mes en sus proyectos.",
        "registros_validados": actualizados,
    })
