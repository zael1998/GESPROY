from django.urls import reverse
from django import forms
from django.shortcuts import render, get_object_or_404, redirect
from django.conf import settings
from django.utils import timezone
from django.db.models import Sum, Prefetch, Q, Count
from django.db.models.deletion import ProtectedError
from django.db.models.functions import Lower
from django.views.decorators.http import require_POST
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from datetime import date
from horas.models import Tarea, RegistroHoras
from django.db import transaction
from django.contrib import messages
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.core.paginator import Paginator
from decimal import Decimal
import json
from urllib.request import Request, urlopen
from urllib.error import URLError
from urllib.parse import urlparse
from usuarios.models import Investigador
from .models import (
    Proyecto,
    Socio,
    ContactoSocio,
    TipoProyecto,
    Organismo,
    TipoParticipacion,
    Area,
    Dedicacion,
    HistorialDedicacion,
    ParticipacionSocio,
    LineaInvestigacion,
    Asignacion,
    DenegacionProyecto,
    Festivo,
    NivelConfidencialidad,
    puede_ver_nivel
    )
from .forms import (
    ProyectoForm,
    EditarProyectoDefinicionForm,
    SolicitarProyectoForm,
    FinalizarProyectoDefinicionForm,
    EditarProyectoSolicitadoForm,
    NegociarProyectoForm,
    PasarProyectoAProcesoForm,
    PasarProyectoADenegadoForm,
    EditarProyectoNegociacionForm,
    EditarProyectoProcesoForm,
    VolverEstadoAnteriorProcesoForm,
    CopiarProyectoDenegadoForm,
    CrearSocioForm,
    CrearTipoProyectoForm,
    CrearOrganismoForm,
    CrearTipoParticipacionForm,
    CrearAreaForm,
    BuscarProyectosForm,
    CrearLineaInvestigacionForm,
    AsignacionLineaForm,
    EditarPorcentajeAsignacionForm,
    AsignacionProyectoForm,
    FestivoForm
)

from usuarios.permisos import(
    rol_activo_requerido,
    rol_activo_codigo,
    es_rol_activo,
    denegar_rol_activo
)



# LISTA DE TODOS LOS PROYECTOS


# ==========================================
# PÁGINA INICIAL DE GESPROY
# ==========================================

def inicio(request):

    # Si el usuario ya ha iniciado sesión
    if request.user.is_authenticated:
        return redirect("mis_proyectos")

    # Si no ha iniciado sesión, ir al login
    return redirect(settings.LOGIN_URL)


# ==========================================
# PERMISOS Y VISIBILIDAD DE PROYECTOS
# ==========================================

def proyectos_visibles_para(request, consulta):
    """Filtra proyectos según el rol activo y el nivel de confidencialidad."""
    usuario = request.user
    codigo = rol_activo_codigo(request)

    if codigo in ("ADMIN", "GERENTE"):
        return consulta

    if codigo == "ADMINISTRATIVO":
        return consulta.exclude(confidencialidad=NivelConfidencialidad.RESTRINGIDO)

    investigador_id = Investigador.objects.filter(
        usuario=usuario
    ).values_list("pk", flat=True).first()

    # VISOR ve proyectos públicos y solo CESGA en modo lectura
    if codigo == "VISOR":
        return consulta.filter(
            confidencialidad__in=(NivelConfidencialidad.PUBLICO, NivelConfidencialidad.CESGA)
        )

    # INVESTIGADOR (rol por defecto):
    # - Públicos / Solo CESGA en PROCESO o FINALIZADO
    # - Cualquier proyecto en el que participe o sea IP (salvo RESTRINGIDO)
    filtro = Q(
        estado__in=("PROCESO", "FINALIZADO"),
        confidencialidad__in=(NivelConfidencialidad.PUBLICO, NivelConfidencialidad.CESGA),
    )
    if investigador_id is not None:
        proyectos_asociados = Dedicacion.objects.filter(
            investigador_id=investigador_id
        ).values("proyecto_id")
        filtro |= Q(investigador_principal_id=investigador_id)
        filtro |= Q(pk__in=proyectos_asociados)

    return (
        consulta.filter(filtro)
        .exclude(confidencialidad=NivelConfidencialidad.RESTRINGIDO)
        .distinct()
    )


def comprobar_permiso_edicion(request, proyecto):
    """Comprueba permisos de modificación según el rol activo."""
    codigo = rol_activo_codigo(request)

    if codigo in ("VISOR", "ADMINISTRATIVO"):
        raise PermissionDenied("Tu rol activo no permite modificar datos del proyecto.")

    if codigo in ("ADMIN", "GERENTE"):
        return

    investigador_id = Investigador.objects.filter(
        usuario=request.user
    ).values_list("pk", flat=True).first()
    if investigador_id is None:
        raise PermissionDenied("No tienes permisos de edición sobre este proyecto.")

    if proyecto.estado in ("DEFINICION", "SOLICITADO", "NEGOCIACION"):
        asociado = (
            proyecto.investigador_principal_id == investigador_id
            or Dedicacion.objects.filter(
                proyecto=proyecto, investigador_id=investigador_id
            ).exists()
        )
        if asociado:
            return
    elif proyecto.estado in ("PROCESO", "FINALIZADO"):
        if es_ip_proyecto(request.user, proyecto):
            return

    raise PermissionDenied("No tienes permisos de edición sobre este proyecto.")


def puede_editar_comentario_proyecto(request, proyecto):
    usuario = request.user
    if not usuario.is_authenticated:
        return False

    codigo = rol_activo_codigo(request)
    if codigo in ("VISOR", "ADMINISTRATIVO"):
        return False

    estados_editables = ("DEFINICION", "SOLICITADO", "NEGOCIACION", "PROCESO")
    if proyecto.estado not in estados_editables:
        return False

    if codigo in ("ADMIN", "GERENTE"):
        return True

    investigador = Investigador.objects.filter(usuario=usuario).first()
    if investigador is None:
        return False

    if es_ip_proyecto(usuario, proyecto):
        return True

    if proyecto.estado in ("DEFINICION", "SOLICITADO", "NEGOCIACION"):
        return Dedicacion.objects.filter(
            proyecto=proyecto,
            investigador=investigador,
        ).exists()

    return False

def es_ip_titular(usuario, proyecto) -> bool:
    inv = Investigador.objects.filter(usuario=usuario).first()
    return bool(inv and proyecto.investigador_principal_id == inv.pk)


def es_ip_proyecto(usuario, proyecto) -> bool:
    """True tanto para el IP titular como para un IP interino de ese proyecto."""
    inv = Investigador.objects.filter(usuario=usuario).first()
    if not inv:
        return False
    if proyecto.investigador_principal_id == inv.pk:
        return True
    return Dedicacion.objects.filter(
        proyecto=proyecto,
        investigador=inv,
        es_ip_interino=True,
    ).exists()


def puede_gestionar_ip_interino(request, proyecto) -> bool:
    """Solo ADMIN, GERENTE o el IP titular pueden dar o quitar permisos de IP interino."""
    if rol_activo_codigo(request) in ("ADMIN", "GERENTE"):
        return True
    return es_ip_titular(request.user, proyecto)



@login_required
def lista_proyectos(request):
    proyectos = Proyecto.objects.all()
    proyectos = proyectos_visibles_para(request, proyectos)

    return render(
        request,
        "proyectos/lista_proyectos.html",
        {"proyectos": proyectos}
    )


# PROYECTOS SOLICITADOS


@login_required
def proyectos_solicitados(request):

    proyectos = Proyecto.objects.filter(
        estado="SOLICITADO"
    ).select_related("organismo")

    proyectos = proyectos_visibles_para(request, proyectos)


    # BÚSQUEDA
    busqueda = request.GET.get("q", "").strip()
    if busqueda:
        proyectos = proyectos.filter(
            Q(acronimo__icontains=busqueda)
            | Q(nombre__icontains=busqueda)
        )

   # FILTRO POR ORGANISMO
    organismos = Organismo.objects.exclude(
        nombre__iexact="Sin definir"
    ).order_by("nombre")
    organismo_actual = request.GET.get("organismo", "").strip()

    if organismo_actual == "sin_definir":
        proyectos = proyectos.filter(organismo__isnull=True)

    elif organismo_actual.isdigit():
        if organismos.filter(pk=organismo_actual).exists():
            proyectos = proyectos.filter(
                organismo_id=organismo_actual
            )
        else:
            organismo_actual = ""

    else:
        organismo_actual = ""

    # ORDENACIÓN
    orden = request.GET.get("orden", "asc")

    ordenes_validos = (
        "asc",
        "desc",
        "fecha_solicitud_reciente",
        "fecha_solicitud_antigua",
        "fecha_resolucion_reciente",
        "fecha_resolucion_antigua",
    )

    if orden not in ordenes_validos:
        orden = "asc"

    if orden == "desc":
        proyectos = proyectos.order_by(
            Lower("acronimo").desc(), "pk"
        )
    elif orden == "fecha_solicitud_reciente":
        proyectos = proyectos.order_by(
            F("fecha_solicitud").desc(nulls_last=True), "pk"
        )
    elif orden == "fecha_solicitud_antigua":
        proyectos = proyectos.order_by(
            F("fecha_solicitud").asc(nulls_last=True), "pk"
        )
    elif orden == "fecha_resolucion_reciente":
        proyectos = proyectos.order_by(
            F("fecha_prevista_resolucion").desc(nulls_last=True), "pk"
        )
    elif orden == "fecha_resolucion_antigua":
        proyectos = proyectos.order_by(
            F("fecha_prevista_resolucion").asc(nulls_last=True), "pk"
        )
    else:
        proyectos = proyectos.order_by(
            Lower("acronimo").asc(), "pk"
        )

    # PAGINACIÓN
    por_pagina_opciones = [10, 20, 50, 100]

    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except (TypeError, ValueError):
        por_pagina = 20

    if por_pagina not in por_pagina_opciones:
        por_pagina = 20

    paginador = Paginator(proyectos, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/proyectos_solicitados.html",
        {
            "proyectos": pagina.object_list,
            "pagina": pagina,
            "total_resultados": paginador.count,
            "busqueda": busqueda,
            "organismos": organismos,
            "organismo_actual": organismo_actual,
            "orden": orden,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
        }
    )



@login_required
def proyectos_en_negociacion(request):

    proyectos = Proyecto.objects.filter(
        estado="NEGOCIACION"
    )

    proyectos = proyectos_visibles_para(request, proyectos)

    # ORGANISMOS DEL DESPLEGABLE
    organismos = Organismo.objects.exclude(
        nombre__iexact="Sin definir"
    ).order_by("nombre")

    organismos_ids = set(
        str(pk) for pk in organismos.values_list("pk", flat=True)
    )

    # FILTRO POR ORGANISMO
    organismo_actual = request.GET.get("organismo", "").strip()

    if organismo_actual == "sin_definir":
        proyectos = proyectos.filter(organismo__isnull=True)
    elif organismo_actual in organismos_ids:
        proyectos = proyectos.filter(organismo_id=organismo_actual)
    else:
        organismo_actual = ""

    # BÚSQUEDA
    busqueda = request.GET.get("q", "").strip()

    if busqueda:
        proyectos = proyectos.filter(
            Q(acronimo__icontains=busqueda)
            | Q(nombre__icontains=busqueda)
        )

    # ORDENACIÓN
    orden = request.GET.get("orden", "asc")

    ordenes_validos = (
        "asc",
        "desc",
        "fecha_solicitud_reciente",
        "fecha_solicitud_antigua",
        "fecha_resolucion_reciente",
        "fecha_resolucion_antigua",
    )

    if orden not in ordenes_validos:
        orden = "asc"

    if orden == "desc":
        proyectos = proyectos.order_by(
            Lower("acronimo").desc(), "pk"
        )
    elif orden == "fecha_solicitud_reciente":
        proyectos = proyectos.order_by(
            F("fecha_solicitud").desc(nulls_last=True), "pk"
        )
    elif orden == "fecha_solicitud_antigua":
        proyectos = proyectos.order_by(
            F("fecha_solicitud").asc(nulls_last=True), "pk"
        )
    elif orden == "fecha_resolucion_reciente":
        proyectos = proyectos.order_by(
            F("fecha_resolucion").desc(nulls_last=True), "pk"
        )
    elif orden == "fecha_resolucion_antigua":
        proyectos = proyectos.order_by(
            F("fecha_resolucion").asc(nulls_last=True), "pk"
        )
    else:
        proyectos = proyectos.order_by(
            Lower("acronimo").asc(), "pk"
        )

    # PAGINACIÓN
    por_pagina_opciones = [10, 20, 50, 100]

    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except (TypeError, ValueError):
        por_pagina = 20

    if por_pagina not in por_pagina_opciones:
        por_pagina = 20

    paginador = Paginator(proyectos, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/proyectos_en_negociacion.html",
        {
            "proyectos": pagina.object_list,
            "pagina": pagina,
            "total_resultados": paginador.count,
            "busqueda": busqueda,
            "orden": orden,
            "organismos": organismos,
            "organismo_actual": organismo_actual,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
        }
    )

# PROYECTOS EN PROCESO

@login_required
def proyectos_en_proceso(request):

    proyectos = proyectos_visibles_para(request, proyectos)

    # ORGANISMOS
    organismos = Organismo.objects.exclude(
        nombre__iexact="Sin definir"
    ).order_by("nombre")

    organismos_ids = set(
        str(pk) for pk in organismos.values_list("pk", flat=True)
    )

    # FILTRO POR ORGANISMO
    organismo_actual = request.GET.get("organismo", "").strip()

    if organismo_actual == "sin_definir":
        proyectos = proyectos.filter(organismo__isnull=True)
    elif organismo_actual in organismos_ids:
        proyectos = proyectos.filter(organismo_id=organismo_actual)
    else:
        organismo_actual = ""

    # BÚSQUEDA
    busqueda = request.GET.get("q", "").strip()

    if busqueda:
        proyectos = proyectos.filter(
            Q(acronimo__icontains=busqueda)
            | Q(nombre__icontains=busqueda)
        )

    # ORDENACIÓN
    orden = request.GET.get("orden", "asc")

    ordenes_validos = (
        "asc",
        "desc",
        "inicio_reciente",
        "inicio_antiguo",
        "fin_reciente",
        "fin_antiguo",
        "tiempo_mayor",
        "tiempo_menor",
        "horas_mayor",
        "horas_menor",
    )

    if orden not in ordenes_validos:
        orden = "asc"

    # Los órdenes alfabéticos y por fecha se resuelven en la base de datos.
    if orden == "desc":
        proyectos = proyectos.order_by(
            Lower("acronimo").desc(), "pk"
        )
    elif orden == "inicio_reciente":
        proyectos = proyectos.order_by(
            F("fecha_inicio").desc(nulls_last=True), "pk"
        )
    elif orden == "inicio_antiguo":
        proyectos = proyectos.order_by(
            F("fecha_inicio").asc(nulls_last=True), "pk"
        )
    elif orden == "fin_reciente":
        proyectos = proyectos.order_by(
            F("fecha_fin").desc(nulls_last=True), "pk"
        )
    elif orden == "fin_antiguo":
        proyectos = proyectos.order_by(
            F("fecha_fin").asc(nulls_last=True), "pk"
        )
    else:
        proyectos = proyectos.order_by(
            Lower("acronimo").asc(), "pk"
        )

    # MATERIALIZAR TODOS LOS PROYECTOS FILTRADOS
    proyectos_lista = list(proyectos)
    ids_proyectos = [p.pk for p in proyectos_lista]

    # CALCULAR HORAS PREVISTAS AGRUPADAS POR PROYECTO
    horas_previstas_por_proyecto = {
        fila["proyecto_id"]: fila["total"] or 0
        for fila in Tarea.objects.filter(
            proyecto_id__in=ids_proyectos
        ).values("proyecto_id").annotate(
            total=Sum("horas_estimadas")
        )
    }

    # CALCULAR HORAS REALIZADAS AGRUPADAS POR PROYECTO
    horas_realizadas_por_proyecto = {
        fila["tarea__proyecto_id"]: fila["total"] or 0
        for fila in RegistroHoras.objects.filter(
            tarea__proyecto_id__in=ids_proyectos
        ).values("tarea__proyecto_id").annotate(
            total=Sum("horas")
        )
    }

    # CALCULAR PORCENTAJES PARA TODOS LOS PROYECTOS FILTRADOS

    hoy = timezone.localdate()

    for proyecto in proyectos_lista:

        proyecto.porcentaje_tiempo = 0

        if proyecto.fecha_inicio and proyecto.fecha_fin:
            duracion_total = (
                proyecto.fecha_fin - proyecto.fecha_inicio
            ).days

            tiempo_transcurrido = (
                hoy - proyecto.fecha_inicio
            ).days

            if duracion_total > 0:
                porcentaje = (
                    tiempo_transcurrido / duracion_total
                ) * 100

                proyecto.porcentaje_tiempo = max(
                    0, min(100, porcentaje)
                )

        horas_previstas = horas_previstas_por_proyecto.get(
            proyecto.pk, 0
        )

        horas_realizadas = horas_realizadas_por_proyecto.get(
            proyecto.pk, 0
        )

        proyecto.porcentaje_trabajo = None

        if horas_previstas > 0:
            porcentaje = (
                horas_realizadas / horas_previstas
            ) * 100

            proyecto.porcentaje_trabajo = min(100, porcentaje)

    # ORDENAR POR PORCENTAJE
    if orden == "tiempo_mayor":
        proyectos_lista.sort(
            key=lambda p: p.porcentaje_tiempo,
            reverse=True
        )

    elif orden == "tiempo_menor":
        proyectos_lista.sort(
            key=lambda p: p.porcentaje_tiempo
        )

    elif orden == "horas_mayor":
        proyectos_lista.sort(
            key=lambda p: (
                p.porcentaje_trabajo is not None,
                p.porcentaje_trabajo or 0
            ),
            reverse=True
        )

    elif orden == "horas_menor":
        proyectos_lista.sort(
            key=lambda p: (
                p.porcentaje_trabajo is None,
                p.porcentaje_trabajo or 0
            )
        )

    # PAGINACIÓN
    por_pagina_opciones = [10, 20, 50, 100]

    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except (TypeError, ValueError):
        por_pagina = 20

    if por_pagina not in por_pagina_opciones:
        por_pagina = 20

    paginador = Paginator(proyectos_lista, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/proyectos_en_proceso.html",
        {
            "proyectos": pagina.object_list,
            "pagina": pagina,
            "total_resultados": paginador.count,
            "busqueda": busqueda,
            "organismos": organismos,
            "organismo_actual": organismo_actual,
            "orden": orden,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
        }
    )

# PROYECTOS FINALIZADOS

@login_required
def proyectos_finalizados(request):

    proyectos = Proyecto.objects.filter(
        estado="FINALIZADO"
    ).select_related("organismo")

    proyectos = proyectos_visibles_para(request, proyectos)


    # ORGANISMOS: excluir el registro antiguo "Sin definir"
    organismos = Organismo.objects.exclude(
        nombre__iexact="Sin definir"
    ).order_by("nombre")

    organismos_ids = set(
        str(pk) for pk in organismos.values_list("pk", flat=True)
    )

    organismo_actual = request.GET.get("organismo", "").strip()

    if organismo_actual == "sin_definir":
        proyectos = proyectos.filter(organismo__isnull=True)
    elif organismo_actual:
        if organismo_actual in organismos_ids:
            proyectos = proyectos.filter(organismo_id=organismo_actual)
        else:
            organismo_actual = ""
    else:
        organismo_actual = ""

    # BÚSQUEDA
    busqueda = request.GET.get("q", "").strip()

    if busqueda:
        proyectos = proyectos.filter(
            Q(acronimo__icontains=busqueda)
            | Q(nombre__icontains=busqueda)
        )

    # ORDENACIÓN
    ordenes_validos = (
        "asc",
        "desc",
        "inicio_reciente",
        "inicio_antiguo",
        "fin_reciente",
        "fin_antiguo",
    )

    orden = request.GET.get("orden", "asc")

    if orden not in ordenes_validos:
        orden = "asc"

    if orden == "desc":
        proyectos = proyectos.order_by(
            Lower("acronimo").desc(), "pk"
        )
    elif orden == "inicio_reciente":
        proyectos = proyectos.order_by(
            F("fecha_inicio").desc(nulls_last=True), "pk"
        )
    elif orden == "inicio_antiguo":
        proyectos = proyectos.order_by(
            F("fecha_inicio").asc(nulls_last=True), "pk"
        )
    elif orden == "fin_reciente":
        proyectos = proyectos.order_by(
            F("fecha_fin").desc(nulls_last=True), "pk"
        )
    elif orden == "fin_antiguo":
        proyectos = proyectos.order_by(
            F("fecha_fin").asc(nulls_last=True), "pk"
        )
    else:
        proyectos = proyectos.order_by(
            Lower("acronimo").asc(), "pk"
        )

    # PAGINACIÓN
    por_pagina_opciones = [10, 20, 50, 100]

    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except (TypeError, ValueError):
        por_pagina = 20

    if por_pagina not in por_pagina_opciones:
        por_pagina = 20

    paginador = Paginator(proyectos, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/proyectos_finalizados.html",
        {
            "proyectos": pagina.object_list,
            "pagina": pagina,
            "total_resultados": paginador.count,
            "busqueda": busqueda,
            "organismos": organismos,
            "organismo_actual": organismo_actual,
            "orden": orden,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
        }
    )

# PROYECTOS DENEGADOS

@login_required
def proyectos_denegados(request):

    proyectos = Proyecto.objects.filter(
        estado="DENEGADO"
    ).select_related("organismo")

    proyectos = proyectos_visibles_para(request, proyectos)

    # Organismos disponibles (excluyendo el registro antiguo "Sin definir")
    organismos = Organismo.objects.exclude(
        nombre__iexact="Sin definir"
    ).order_by("nombre")

    # Búsqueda por acrónimo o nombre
    busqueda = request.GET.get("q", "").strip()

    if busqueda:
        proyectos = proyectos.filter(
            Q(acronimo__icontains=busqueda) |
            Q(nombre__icontains=busqueda)
        )

    # Filtro por organismo
    organismo_actual = request.GET.get("organismo", "").strip()

    if organismo_actual == "sin_definir":
        proyectos = proyectos.filter(organismo__isnull=True)
    elif organismo_actual:
        if organismo_actual.isdigit():
            proyectos = proyectos.filter(
                organismo_id=int(organismo_actual)
            )
        else:
            organismo_actual = ""

    # Ordenación
    orden = request.GET.get("orden", "asc")

    if orden == "desc":
        proyectos = proyectos.order_by(
            Lower("acronimo").desc()
        )
    elif orden == "fecha_solicitud_reciente":
        proyectos = proyectos.order_by(
            F("fecha_solicitud").desc(nulls_last=True)
        )
    elif orden == "fecha_solicitud_antigua":
        proyectos = proyectos.order_by(
            F("fecha_solicitud").asc(nulls_last=True)
        )
    elif orden == "fecha_resolucion_reciente":
        proyectos = proyectos.order_by(
            F("fecha_resolucion").desc(nulls_last=True)
        )
    elif orden == "fecha_resolucion_antigua":
        proyectos = proyectos.order_by(
            F("fecha_resolucion").asc(nulls_last=True)
        )
    else:
        orden = "asc"
        proyectos = proyectos.order_by(
            Lower("acronimo").asc()
        )

    # Total antes de paginar
    total_resultados = proyectos.count()

    # Paginación
    por_pagina_opciones = [10, 20, 50, 100]
    por_pagina = request.GET.get("por_pagina", "10")

    if por_pagina.isdigit() and int(por_pagina) in por_pagina_opciones:
        por_pagina = int(por_pagina)
    else:
        por_pagina = 10

    paginator = Paginator(proyectos, por_pagina)
    pagina_numero = request.GET.get("page")
    pagina = paginator.get_page(pagina_numero)

    return render(
        request,
        "proyectos/proyectos_denegados.html",
        {
            "proyectos": pagina,
            "pagina": pagina,
            "total_resultados": total_resultados,
            "busqueda": busqueda,
            "organismos": organismos,
            "organismo_actual": organismo_actual,
            "orden": orden,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
        }
    )


# PROYECTOS EN DEFINICIÓN

@login_required
def proyectos_en_definicion(request):

    proyectos = Proyecto.objects.filter(
        estado="DEFINICION"
    )

    proyectos = proyectos_visibles_para(request, proyectos)

    # BÚSQUEDA
    busqueda = request.GET.get("q", "").strip()

    if busqueda:
        proyectos = proyectos.filter(
            Q(acronimo__icontains=busqueda)
            | Q(nombre__icontains=busqueda)
        )

    # ORDENACIÓN
    orden = request.GET.get("orden", "asc")

    ordenes_validos = (
        "asc",
        "desc",
        "nombre_asc",
        "nombre_desc",
    )

    if orden not in ordenes_validos:
        orden = "asc"

    if orden == "desc":
        proyectos = proyectos.order_by(
            Lower("acronimo").desc(), "pk"
        )
    elif orden == "nombre_asc":
        proyectos = proyectos.order_by(
            Lower("nombre").asc(), "pk"
        )
    elif orden == "nombre_desc":
        proyectos = proyectos.order_by(
            Lower("nombre").desc(), "pk"
        )
    else:
        proyectos = proyectos.order_by(
            Lower("acronimo").asc(), "pk"
        )

    # PAGINACIÓN
    por_pagina_opciones = [10, 20, 50, 100]

    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except (TypeError, ValueError):
        por_pagina = 20

    if por_pagina not in por_pagina_opciones:
        por_pagina = 20

    paginador = Paginator(proyectos, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/proyectos_en_definicion.html",
        {
            "proyectos": pagina.object_list,
            "pagina": pagina,
            "total_resultados": paginador.count,
            "busqueda": busqueda,
            "orden": orden,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
        }
    )


# DETALLE DE UN PROYECTO


# ==========================================
# FICHA DE DETALLES DE UN PROYECTO
# ==========================================

@login_required
def detalle_proyecto(request, id):

    proyecto = get_object_or_404(
        Proyecto.objects.select_related(
            "organismo",
            "tipo_proyecto",
            "tipo_participacion",
            "investigador_principal__usuario"
        ).prefetch_related(
            "areas",
            "denegaciones"
        ),
        pk=id
    )



    # --------------------------------------
    # PERMISOS DE CONSULTA
    # --------------------------------------

    codigo_rol = rol_activo_codigo(request)
    es_admin_o_gerente = codigo_rol in ("ADMIN", "GERENTE")
    es_administrativo = codigo_rol == "ADMINISTRATIVO"
    es_visor = codigo_rol == "VISOR"

    investigador_actual = Investigador.objects.filter(
        usuario=request.user
    ).first()

    es_ip = es_ip_proyecto(request.user, proyecto)

    asociado = es_ip or bool(
        investigador_actual is not None
        and Dedicacion.objects.filter(
            proyecto=proyecto,
            investigador=investigador_actual
        ).exists()
    )

    if not puede_ver_nivel(
        request.user,
        proyecto.confidencialidad,
        es_participante_proyecto=asociado,
        rol_activo=getattr(request, "rol_activo", None),
        es_ip_proyecto=es_ip,
    ):
        raise PermissionDenied(
            "No tienes permiso para consultar este proyecto."
        )

    es_publico_interno = proyecto.estado in (
        "PROCESO",
        "FINALIZADO"
    )

    if not (
        es_admin_o_gerente
        or es_administrativo
        or es_visor
        or asociado
        or es_publico_interno
    ):
        raise PermissionDenied(
            "No tienes permiso para consultar este proyecto."
        )

    # --------------------------------------
    # PESTAÑA SELECCIONADA
    # --------------------------------------

    pestana = request.GET.get("pestana", "datos")

    pestanas_validas = {
        "datos",
        "investigadores",
        "socios",
        "tareas",
        "horas",
        "denegaciones",
    }

    if pestana not in pestanas_validas:
        pestana = "datos"

    # --------------------------------------
    # TAREAS DEL PROYECTO
    # --------------------------------------

    mostrar_tareas = proyecto.estado in (
        "PROCESO",
        "FINALIZADO"
    )

    if pestana == "tareas" and not mostrar_tareas:
        pestana = "datos"

    # Las horas solo se pueden consultar en proyectos
    # en proceso o finalizados.
    if pestana == "horas" and not mostrar_tareas:
        pestana = "datos"

    puede_gestionar_tareas = (
        proyecto.estado == "PROCESO"
        and not es_visor
        and not es_administrativo
        and (es_admin_o_gerente or es_ip)
    )

    # --------------------------------------
    # PERMISOS PARA IMPUTAR HORAS
    # --------------------------------------

    puede_imputar_horas = (
        proyecto.estado == "PROCESO"
        and not es_visor
        and not es_administrativo
        and investigador_actual is not None
        and asociado
    )

    total_tareas = 0
    tareas_ficha = []

    if mostrar_tareas:
        total_tareas = Tarea.objects.filter(
            proyecto=proyecto
        ).count()

    if pestana == "tareas" and mostrar_tareas:
        tareas_ficha = list(
            Tarea.objects.filter(
                proyecto=proyecto
            ).select_related(
                "tarea_padre",
                "responsable_investigador__usuario"
            ).order_by(
                "fecha_inicio",
                "pk"
            )
        )

        horas_por_tarea = {
            registro["tarea_id"]: registro["total"]
            for registro in (
                RegistroHoras.objects.filter(
                    tarea__proyecto=proyecto
                ).values(
                    "tarea_id"
                ).annotate(
                    total=Sum("horas")
                )
            )
        }

        for tarea in tareas_ficha:
            tarea.horas_reales = horas_por_tarea.get(
                tarea.pk,
                Decimal("0.00")
            )

    # --------------------------------------
    # LÍNEA DE ESTADOS
    # --------------------------------------

    estados = [
        ("DEFINICION", "Definición"),
        ("SOLICITADO", "Solicitado"),
        ("NEGOCIACION", "Negociación"),
        ("PROCESO", "En proceso"),
        ("FINALIZADO", "Finalizado"),
        ("DENEGADO", "Denegado")
    ]

    orden_actual = next(
        (
            indice
            for indice, (codigo, nombre) in enumerate(estados)
            if codigo == proyecto.estado
        ),
        0
    )

    pasos_estado = []

    for indice, (codigo, nombre) in enumerate(estados):
        pasos_estado.append({
            "codigo": codigo,
            "nombre": nombre,
            "activo": codigo == proyecto.estado,
            "completado": (
                proyecto.estado != "DENEGADO"
                and indice < orden_actual
                and codigo != "DENEGADO"
            ),
            "denegado": codigo == "DENEGADO"
        })

    # --------------------------------------
    # NOMBRE COMPLETO DE INVESTIGADORES
    # --------------------------------------

    def nombre_investigador(investigador):
        if investigador is None:
            return "—"

        usuario = investigador.usuario
        return (
            usuario.get_full_name().strip()
            or usuario.username
        )

    # --------------------------------------
    # INVESTIGADORES DEL PROYECTO
    # --------------------------------------

    dedicaciones = Dedicacion.objects.filter(
        proyecto=proyecto
    ).select_related(
        "investigador__usuario",
        "validador__usuario"
    ).order_by(
        "investigador__usuario__last_name",
        "investigador__usuario__first_name"
    )

    investigadores = []
    investigadores_incluidos = set()

    for dedicacion in dedicaciones:
        investigador = dedicacion.investigador
        investigadores_incluidos.add(investigador.pk)
        investigadores.append({
            "id": investigador.pk,
            "dedicacion_id": dedicacion.pk,
            "nombre": nombre_investigador(investigador),
            "porcentaje": dedicacion.porcentaje,
            "es_firmante": dedicacion.es_firmante,
            "responsable": (
                proyecto.investigador_principal_id
                == investigador.pk
            ),
            "validador": nombre_investigador(
                dedicacion.validador
            ),
        })

    # El investigador principal debe aparecer aunque
    # todavía no tenga una dedicación registrada.
    if (
        proyecto.investigador_principal_id
        and proyecto.investigador_principal_id
        not in investigadores_incluidos
    ):
        investigadores.append({
            "id": proyecto.investigador_principal_id,
            "dedicacion_id": None,
            "nombre": nombre_investigador(
                proyecto.investigador_principal
            ),
            "porcentaje": None,
            "es_firmante": False,
            "responsable": True,
            "validador": "—",
        })

    historial_dedicaciones = (
        HistorialDedicacion.objects.filter(proyecto=proyecto)
        .select_related("investigador__usuario", "cambiado_por")
        .order_by("-registrado_en", "-pk")[:100]
        if pestana == "investigadores" else []
    )

    # --------------------------------------
    # COMPARACIÓN MENSUAL DE DEDICACIONES
    # --------------------------------------
    mes_dedicaciones = timezone.localdate().strftime("%Y-%m")
    resumen_dedicaciones = []
    capacidad_dedicaciones = None

    if pestana == "investigadores":
        from calendar import monthrange
        from datetime import datetime
        from .dedicaciones_reales import dedicacion_real_mensual
        from horas.control_mensual import capacidad_mensual

        parametro_mes = request.GET.get("mes_dedicaciones", "")
        try:
            fecha_mes = datetime.strptime(parametro_mes, "%Y-%m").date()
            if not 2000 <= fecha_mes.year <= 2099:
                raise ValueError("Mes fuera de rango")
        except (ValueError, TypeError):
            fecha_mes = timezone.localdate().replace(day=1)

        mes_dedicaciones = fecha_mes.strftime("%Y-%m")
        inicio_mes = fecha_mes.replace(day=1)
        fin_mes = fecha_mes.replace(day=monthrange(fecha_mes.year, fecha_mes.month)[1])
        capacidad_dedicaciones = capacidad_mensual(fecha_mes.year, fecha_mes.month)

        # Incluye a investigadores que tuvieron horas en ese mes, aunque ya no
        # figuren asociados al proyecto, además de los asociados actuales.
        ids_con_horas = RegistroHoras.objects.filter(
            tarea__proyecto=proyecto,
            fecha__year=fecha_mes.year,
            fecha__month=fecha_mes.month,
        ).values_list("investigador_id", flat=True).distinct()
        personas = {
            persona.pk: persona
            for persona in Investigador.objects.filter(
                pk__in=set(ids_con_horas) | {fila["id"] for fila in investigadores}
            ).select_related("usuario")
        }
        dedicaciones_por_persona = {
            d.investigador_id: d for d in dedicaciones
        }

        for persona in sorted(personas.values(), key=lambda p: nombre_investigador(p).lower()):
            calculo = dedicacion_real_mensual(
                investigador_id=persona.pk,
                proyecto_id=proyecto.pk,
                anio=fecha_mes.year,
                mes=fecha_mes.month,
                capacidad=capacidad_dedicaciones,
            )
            asignacion = dedicaciones_por_persona.get(persona.pk)
            teorica = None
            mensaje_teorica = "Sin dedicación definida"
            diferencia = None

            if asignacion is not None:
                # La dedicación vigente actualmente no equivale necesariamente
                # a la que tenía en un mes histórico. Solo calculamos una
                # comparación orientativa si abarca el mes seleccionado entero.
                if (asignacion.fecha_inicio <= inicio_mes and
                        (asignacion.fecha_fin is None or asignacion.fecha_fin >= fin_mes)):
                    teorica = asignacion.porcentaje
                    mensaje_teorica = "Asignación actual (orientativa para meses pasados)"
                    if calculo["porcentaje_real_orientativo"] is not None:
                        diferencia = calculo["porcentaje_real_orientativo"] - teorica
                else:
                    mensaje_teorica = "Sin asignación para el mes completo"

            resumen_dedicaciones.append({
                "investigador": nombre_investigador(persona),
                "horas": calculo["horas_proyecto"],
                "teorica": teorica,
                "real": calculo["porcentaje_real_orientativo"],
                "diferencia": diferencia,
                "nota_teorica": mensaje_teorica,
            })

    # --------------------------------------
    # SOCIOS DEL PROYECTO
    # --------------------------------------

    participaciones = list(
        ParticipacionSocio.objects.filter(
            proyecto=proyecto
        ).select_related(
            "socio",
            "investigador_responsable__usuario"
        ).order_by(
            "socio__nombre_empresa"
        )
    )

    socios_ids = {
        participacion.socio_id
        for participacion in participaciones
    }

    contactos_por_socio = {}

    if socios_ids:
        contactos = ContactoSocio.objects.filter(
            socio_id__in=socios_ids
        ).order_by(
            "apellido",
            "nombre"
        )

        for contacto in contactos:
            if contacto.socio_id not in contactos_por_socio:
                contactos_por_socio[contacto.socio_id] = (
                    f"{contacto.nombre} {contacto.apellido}"
                ).strip()

    socios = []

    for participacion in participaciones:
        socios.append({
            "id": participacion.pk,
            "empresa": participacion.socio.nombre_empresa,
            "contacto": contactos_por_socio.get(
                participacion.socio_id,
                "—"
            ),
            "porcentaje": participacion.porcentaje_participacion,
            "importe": participacion.importe,
            "responsable": nombre_investigador(
                participacion.investigador_responsable
            )
        })

    # --------------------------------------
    # LÍNEAS DE INVESTIGACIÓN DEL PROYECTO
    # --------------------------------------

    asignaciones = Asignacion.objects.filter(
        proyecto=proyecto
    ).select_related(
        "linea_investigacion"
    )

    resumen_financiacion = calcular_cobertura_financiacion(proyecto, asignaciones)

    # --------------------------------------
    # HISTORIAL DE DENEGACIONES
    # --------------------------------------

    denegaciones = [
        {
            "fecha": denegacion.fecha,
            "causa": denegacion.causa,
            "solo_fecha": False
        }
        for denegacion in proyecto.denegaciones.all()
    ]

    # Compatibilidad con datos anteriores a la
    # creación del modelo DenegacionProyecto.
    if (
        not denegaciones
        and (
            proyecto.fecha_denegacion
            or proyecto.causa_denegacion
        )
    ):
        denegaciones.append({
            "fecha": proyecto.fecha_denegacion,
            "causa": proyecto.causa_denegacion or "Sin causa registrada",
            "solo_fecha": True
        })

    # --------------------------------------
    # HORAS DEDICADAS AL PROYECTO
    # --------------------------------------

    grupos_horas = []
    total_horas_proyecto = Decimal("0.00")

    fecha_desde = request.GET.get("desde", "")
    fecha_hasta = request.GET.get("hasta", "")

    if pestana == "horas" and mostrar_tareas:

        registros = RegistroHoras.objects.filter(
            tarea__proyecto=proyecto
        ).select_related(
            "tarea",
            "investigador__usuario"
        ).order_by(
            "tarea__nombre",
            "tarea_id",
            "investigador__usuario__last_name",
            "investigador__usuario__first_name",
            "investigador_id",
            "-fecha",
            "-pk"
        )

        # Filtro de fechas: se ignoran los valores inválidos.
        if fecha_desde:
            try:
                desde = date.fromisoformat(fecha_desde)
                registros = registros.filter(fecha__gte=desde)
                fecha_desde = desde.isoformat()
            except ValueError:
                fecha_desde = ""

        if fecha_hasta:
            try:
                hasta = date.fromisoformat(fecha_hasta)
                registros = registros.filter(fecha__lte=hasta)
                fecha_hasta = hasta.isoformat()
            except ValueError:
                fecha_hasta = ""

        # Estructura: tarea -> investigadores -> registros.
        # Se usan los ID como claves para evitar mezclar
        # tareas o investigadores con nombres coincidentes.
        grupos_por_tarea = {}

        for registro in registros:
            tarea_id = registro.tarea_id

            if tarea_id not in grupos_por_tarea:
                grupos_por_tarea[tarea_id] = {
                    "tarea": registro.tarea,
                    "total": Decimal("0.00"),
                    "investigadores": {}
                }

            grupo = grupos_por_tarea[tarea_id]
            grupo["total"] += registro.horas
            total_horas_proyecto += registro.horas

            investigador_id = registro.investigador_id

            if investigador_id not in grupo["investigadores"]:
                grupo["investigadores"][investigador_id] = {
                    "investigador": registro.investigador,
                    "total": Decimal("0.00"),
                    "registros": []
                }

            subgrupo = grupo["investigadores"][investigador_id]
            subgrupo["total"] += registro.horas
            subgrupo["registros"].append(registro)

        # Facilita el uso de los grupos en el template.
        for grupo in grupos_por_tarea.values():
            grupo["investigadores"] = list(
                grupo["investigadores"].values()
            )
            grupos_horas.append(grupo)

    # --------------------------------------
    # PERMISOS DE EDICIÓN
    # --------------------------------------

    puede_editar = es_admin_o_gerente

    puede_editar_comentario = puede_editar_comentario_proyecto(
        request, proyecto
    )

    puede_gestionar_investigadores = (
        proyecto.estado == "PROCESO"
        and not es_visor
        and not es_administrativo
        and (es_admin_o_gerente or es_ip) 
        
    )

    # --------------------------------------
    # MOSTRAR FICHA
    # --------------------------------------

    return render(
        request,
        "proyectos/detalle_proyecto.html",
        {
            "proyecto": proyecto,
            "pestana": pestana,
            "pasos_estado": pasos_estado,
            "investigadores": investigadores,
            "historial_dedicaciones": historial_dedicaciones,
            "mes_dedicaciones": mes_dedicaciones,
            "capacidad_dedicaciones": capacidad_dedicaciones,
            "resumen_dedicaciones": resumen_dedicaciones,
            "socios": socios,
            "denegaciones": denegaciones,
            **resumen_financiacion,
            "puede_editar": puede_editar,
            "puede_editar_comentario": puede_editar_comentario,
            "total_investigadores": len(investigadores),
            "total_socios": len(socios),
            "total_denegaciones": len(denegaciones),
            "total_tareas": total_tareas,
            "tareas_ficha": tareas_ficha,
            "puede_gestionar_tareas": puede_gestionar_tareas,
            "grupos_horas": grupos_horas,
            "total_horas_proyecto": total_horas_proyecto,
            "fecha_desde": fecha_desde,
            "fecha_hasta": fecha_hasta,
            "puede_imputar_horas": puede_imputar_horas,
            "puede_gestionar_investigadores": puede_gestionar_investigadores,
            # Facturación: dirección, administración, técnicos e IP en proceso/finalizado.
            "puede_ver_facturas": (
                request.user.is_authenticated
                and request.user.is_active
                and proyecto.estado in ("PROCESO", "FINALIZADO")
                and (
                    es_admin_o_gerente
                    or es_administrativo
                    or es_ip
                )
            ),
            # Archivos: dirección, administración, visor, participantes o investigadores en proceso/finalizado.
            "puede_ver_archivos": (
                request.user.is_authenticated
                and request.user.is_active
                and (
                    es_admin_o_gerente
                    or es_administrativo
                    or es_visor
                    or asociado
                    or (
                        investigador_actual is not None
                        and proyecto.estado in ("PROCESO", "FINALIZADO")
                    )
                )
            ),
        }
    )

# ==========================================
# EDITAR COMENTARIO DEL PROYECTO
# ==========================================

@login_required
@require_POST
def editar_comentario_proyecto(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        pk=id
    )

    if not puede_editar_comentario_proyecto(
        request,
        proyecto,
    ):
        raise PermissionDenied(
            "No tienes permiso para editar "
            "el comentario de este proyecto."
        )

    nuevo_comentario = request.POST.get(
        "comentario",
        ""
    ).strip()

    if len(nuevo_comentario) > 5000:

        messages.error(
            request,
            "El comentario no puede superar "
            "los 5000 caracteres."
        )

        return redirect(
            "detalle_proyecto",
            id=proyecto.pk,
        )

    # Modificamos únicamente el comentario.
    proyecto.comentario = nuevo_comentario

    proyecto.save(
        update_fields=["comentario"]
    )

    messages.success(
        request,
        "Comentario actualizado correctamente."
    )

    return redirect(
        "detalle_proyecto",
        id=proyecto.pk,
    )

# ==========================================
# GESTION DE INVESTIGADORES EN PROYECTOS
# ==========================================

class DedicacionProyectoForm(forms.ModelForm):
    """Gestiona la dedicación y la asignación de su validador."""

    class Meta:
        model = Dedicacion
        fields = ["investigador", "porcentaje", "fecha_inicio", "fecha_fin", "validador", "es_firmante", "es_ip_interino"]
        widgets = {
            "investigador": forms.Select(attrs={"class": "ficha-input"}),
            "porcentaje": forms.NumberInput(attrs={
                "class": "ficha-input", "min": "0.01", "max": "100", "step": "0.01"
            }),
            "fecha_inicio": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"class": "ficha-input", "type": "date"}
            ),
            "fecha_fin": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"class": "ficha-input", "type": "date"}
            ),
            "validador": forms.Select(attrs={"class": "ficha-input"}),
        }

    def __init__(self, *args, proyecto,puede_asignar_ip=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.proyecto = proyecto
        self.instance.proyecto = proyecto
        self.fields["fecha_inicio"].input_formats = ["%Y-%m-%d"]
        self.fields["fecha_fin"].input_formats = ["%Y-%m-%d"]

        if self.instance.pk:
            # Un investigador asociado no se sustituye por otro: se edita
            # su dedicación. Para cambiar de persona, añade una asociación nueva.
            self.fields["investigador"].queryset = Investigador.objects.filter(
                pk=self.instance.investigador_id
            )
            self.fields["investigador"].disabled = True
        else:
            ya_asociados = Dedicacion.objects.filter(
                proyecto=proyecto
            ).values_list("investigador_id", flat=True)
            self.fields["investigador"].queryset = (
                Investigador.objects.exclude(pk__in=ya_asociados)
                .select_related("usuario")
                .order_by("usuario__last_name", "usuario__first_name", "pk")
            )
            if proyecto.fecha_inicio:
                self.fields["fecha_inicio"].initial = proyecto.fecha_inicio

        # Solo se puede asignar como validador a quien haya sido
        # autorizado desde Administración y tenga la cuenta activa.
        self.fields["validador"].queryset = (
            Investigador.objects.filter(
                puede_validar_horas=True,
                usuario__is_active=True,
                usuario__is_staff=False,
            ).exclude(
                usuario__roles__code="ADMIN",
            )
            .select_related("usuario")
            .order_by("usuario__last_name", "usuario__first_name", "pk")
        )
        self.fields["validador"].required = False
        self.fields["validador"].empty_label = "Sin validador asignado"

        self.fields["fecha_fin"].required = False
        self.fields["investigador"].label = "Investigador"
        self.fields["porcentaje"].label = "Dedicación (%)"
        self.fields["fecha_inicio"].label = "Fecha de inicio"
        self.fields["fecha_fin"].label = "Fecha de fin (opcional)"
        self.fields["validador"].label = "Validador (opcional)"
        self.fields["es_firmante"].label = "Firmante de la propuesta"
        self.fields["es_ip_interino"].label = "IP interino del proyecto"
        if not puede_asignar_ip:
            self.fields["es_ip_interino"].disabled = True

    def clean_investigador(self):
        investigador = self.cleaned_data["investigador"]
        duplicado = Dedicacion.objects.filter(
            proyecto=self.proyecto,
            investigador=investigador,
        ).exclude(pk=self.instance.pk).exists()
        if duplicado:
            raise forms.ValidationError(
                "Este investigador ya está asociado al proyecto."
            )
        return investigador

    def clean_porcentaje(self):
        porcentaje = self.cleaned_data["porcentaje"]
        if not (Decimal("0") < porcentaje <= Decimal("100")):
            raise forms.ValidationError(
                "La dedicación debe ser mayor que 0 y no superar el 100 %."
            )
        return porcentaje

    def clean(self):
        datos = super().clean()
        inicio = datos.get("fecha_inicio")
        fin = datos.get("fecha_fin")
        investigador = datos.get("investigador")
        validador = datos.get("validador")

        if validador is not None and investigador is not None:
            if validador.pk == investigador.pk:
                self.add_error(
                    "validador",
                    "Una persona no puede validar sus propias horas.",
                )

        if inicio and fin and fin < inicio:
            self.add_error(
                "fecha_fin", "La fecha final no puede ser anterior a la inicial."
            )

        if inicio and self.proyecto.fecha_inicio and inicio < self.proyecto.fecha_inicio:
            self.add_error(
                "fecha_inicio", "La dedicación no puede comenzar antes del proyecto."
            )
        if inicio and self.proyecto.fecha_fin and inicio > self.proyecto.fecha_fin:
            self.add_error(
                "fecha_inicio", "La dedicación no puede comenzar después del fin del proyecto."
            )
        if fin and self.proyecto.fecha_inicio and fin < self.proyecto.fecha_inicio:
            self.add_error(
                "fecha_fin", "La dedicación no puede finalizar antes del inicio del proyecto."
            )
        if fin and self.proyecto.fecha_fin and fin > self.proyecto.fecha_fin:
            self.add_error(
                "fecha_fin", "La dedicación no puede finalizar después del proyecto."
            )

        return datos


def _volver_a_investigadores(proyecto_id):
    return redirect(
        f"{reverse('detalle_proyecto', args=[proyecto_id])}?pestana=investigadores"
    )

def comprobar_permiso_investigadores(request, proyecto):

    investigador = Investigador.objects.filter(
        usuario=request.user
    ).first()

    codigo = rol_activo_codigo(request)
    if codigo in ("VISOR", "ADMINISTRATIVO"):
        raise PermissionDenied("Tu rol activo no puede gestionar el equipo de proyecto")
    es_administrador = codigo in ("ADMIN", "GERENTE")

    es_investigador_principal = es_ip_proyecto(request.user, proyecto)

    if not (es_administrador or es_investigador_principal):
        raise PermissionDenied(
            "No tienes permiso para gestionar los investigadores "
            "de este proyecto."
        )




def _registrar_historial_dedicacion(*, anterior, actual, accion, usuario):
    """Registrar una fotografía de la operación dentro de su transacción."""
    referencia = actual if actual is not None else anterior
    HistorialDedicacion.objects.create(
        dedicacion_original_id=referencia.pk,
        proyecto_id=referencia.proyecto_id,
        investigador_id=referencia.investigador_id,
        accion=accion,
        cambiado_por=usuario,
        porcentaje_anterior=anterior.porcentaje if anterior else None,
        porcentaje_nuevo=actual.porcentaje if actual else None,
        inicio_anterior=anterior.fecha_inicio if anterior else None,
        fin_anterior=anterior.fecha_fin if anterior else None,
        inicio_nuevo=actual.fecha_inicio if actual else None,
        fin_nuevo=actual.fecha_fin if actual else None,
        validador_anterior_id=anterior.validador_id if anterior else None,
        validador_nuevo_id=actual.validador_id if actual else None,
    )


@login_required
def anadir_investigador_proyecto(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        pk=id,
        estado="PROCESO"
    )

    comprobar_permiso_investigadores(request, proyecto)
    formulario = DedicacionProyectoForm(
        request.POST or None,
        proyecto=proyecto,
        puede_asignar_ip = puede_gestionar_ip_interino(request, proyecto),
    )
    
    if request.method == "POST" and formulario.is_valid():
        try:
            with transaction.atomic():
                dedicacion = formulario.save(commit=False)
                dedicacion.proyecto = proyecto
                dedicacion.save()
                _registrar_historial_dedicacion(
                    anterior=None, actual=dedicacion,
                    accion="ALTA", usuario=request.user,
                )
        except ValidationError as error:
            formulario.add_error(None, error)
        else:
            messages.success(request, "Investigador añadido al proyecto.")
            return _volver_a_investigadores(proyecto.pk)

    return render(request, "proyectos/formulario_dedicacion.html", {
        "proyecto": proyecto,
        "formulario": formulario,
        "titulo": "Añadir investigador",
        "modo_edicion": False,
    })


@login_required
def editar_investigador_proyecto(request, id, dedicacion_id):
    proyecto = get_object_or_404(Proyecto, pk=id, estado="PROCESO")
    comprobar_permiso_investigadores(request, proyecto)
    dedicacion = get_object_or_404(
        Dedicacion, pk=dedicacion_id, proyecto=proyecto
    )
    puede_asignar_ip = puede_gestionar_ip_interino(request, proyecto)
    if dedicacion.es_ip_interino and not puede_asignar_ip:
        raise PermissionDenied("Solo el IP titular puede editar la dedicación de un IP interino")

    formulario = DedicacionProyectoForm(
        request.POST or None,
        instance=dedicacion,
        proyecto=proyecto,
        puede_asignar_ip=puede_asignar_ip,
    )
    if request.method == "POST" and formulario.is_valid():
        # Leer el estado anterior antes de guardar el formulario.
        # La auditoría se crea en la MISMA transacción que el cambio.
        try:
            with transaction.atomic():
                Investigador.objects.select_for_update().get(pk=dedicacion.investigador_id)
                anterior = Dedicacion.objects.select_for_update().get(pk=dedicacion.pk)
                from copy import copy
                anterior = copy(anterior)
                actual = formulario.save(commit=False)
                actual.save()
                _registrar_historial_dedicacion(
                    anterior=anterior, actual=actual,
                    accion="MODIFICACION", usuario=request.user,
                )
        except ValidationError as error:
            formulario.add_error(None, error)
        else:
            messages.success(request, "Dedicación actualizada y cambio registrado en el histórico.")
            return _volver_a_investigadores(proyecto.pk)

    return render(request, "proyectos/formulario_dedicacion.html", {
        "proyecto": proyecto,
        "formulario": formulario,
        "titulo": "Editar dedicación",
        "modo_edicion": True,
    })


@login_required
@require_POST
def eliminar_investigador_proyecto(request, id, dedicacion_id):
    proyecto = get_object_or_404(Proyecto, pk=id, estado="PROCESO")
    comprobar_permiso_investigadores(request, proyecto)
    dedicacion = get_object_or_404(
        Dedicacion, pk=dedicacion_id, proyecto=proyecto
    )

    if dedicacion.es_ip_interino and not puede_gestionar_ip_interino(request, proyecto):
        messages.error(
            request,
            "Solo el IP principal puede desvincular un IP interino"
        )
        return _volver_a_investigadores(proyecto.pk)

    if Tarea.objects.filter(
        proyecto=proyecto,
        responsable_investigador=dedicacion.investigador,
        finalizada=False,
    ).exists():
        messages.error(
            request,
            "Este investigador tiene tareas abiertas. Asígnalas a otra persona "
            "o finalízalas antes de desvincularlo."
        )
        return _volver_a_investigadores(proyecto.pk)

    with transaction.atomic():
        dedicacion = Dedicacion.objects.select_for_update().get(pk=dedicacion.pk)
        _registrar_historial_dedicacion(
            anterior=dedicacion, actual=None,
            accion="BAJA", usuario=request.user,
        )
        dedicacion.delete()
    messages.success(
        request,
        "Investigador desvinculado. Sus registros de horas anteriores se conservan."
    )
    return _volver_a_investigadores(proyecto.pk)


# CREAR PROYECTO

@login_required
@denegar_rol_activo("VISOR")
def crear_proyecto(request):

    if request.method == "POST":
        formulario = ProyectoForm(request.POST, request=request)

        if formulario.is_valid():
            formulario.save()

            return redirect("proyectos_en_definicion")

    else:
        formulario = ProyectoForm(request=request)

    return render(
        request,
        "proyectos/crear_proyecto.html",
        {"formulario": formulario}
    )


# EDITAR PROYECTO EN DEFINICIÓN

@login_required
def editar_proyecto_definicion(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="DEFINICION"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = EditarProyectoDefinicionForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():
        formulario.save()

        return redirect("proyectos_en_definicion")

    return render(
        request,
        "proyectos/editar_proyecto_definicion.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# PASAR PROYECTO A SOLICITADO

@login_required
def solicitar_proyecto(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="DEFINICION"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = SolicitarProyectoForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():
        proyecto = formulario.save(commit=False)

        proyecto.estado = "SOLICITADO"
        proyecto.save()
        formulario.save_m2m()

        return redirect("proyectos_solicitados")

    return render(
        request,
        "proyectos/solicitar_proyecto.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# FINALIZAR PROYECTO EN DEFINICIÓN

@login_required
def finalizar_proyecto_definicion(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="DEFINICION"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = FinalizarProyectoDefinicionForm(
        request.POST or None,
        instance=proyecto
    )

    if request.method == "POST" and formulario.is_valid():
        proyecto = formulario.save(commit=False)

        proyecto.estado = "FINALIZADO"
        proyecto.save()
        formulario.save_m2m()

        return redirect("proyectos_finalizados")

    return render(
        request,
        "proyectos/finalizar_proyecto_definicion.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# BORRAR PROYECTO EN DEFINICIÓN

@login_required
@rol_activo_requerido("GERENTE", "ADMIN")
def borrar_proyecto_definicion(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="DEFINICION"
    )

    error = None

    if request.method == "POST":
        try:
            proyecto.delete()

            return redirect("proyectos_en_definicion")

        except ProtectedError:
            error = (
                "No se puede borrar este proyecto porque "
                "tiene información relacionada protegida."
            )

    return render(
        request,
        "proyectos/borrar_proyecto_definicion.html",
        {
            "proyecto": proyecto,
            "error": error,
        }
    )


# EDITAR PROYECTO SOLICITADO

@login_required
def editar_proyecto_solicitado(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="SOLICITADO"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = EditarProyectoSolicitadoForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():
        formulario.save()

        return redirect("proyectos_solicitados")

    return render(
        request,
        "proyectos/editar_proyecto_solicitado.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# CAMBIAR PROYECTO A NEGOCIACIÓN

@login_required
def negociar_proyecto(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="SOLICITADO"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = NegociarProyectoForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():
        proyecto = formulario.save(commit=False)

        proyecto.estado = "NEGOCIACION"
        proyecto.save()
        formulario.save_m2m()

        return redirect("proyectos_en_negociacion")

    return render(
        request,
        "proyectos/negociar_proyecto.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# CAMBIAR PROYECTO A PROCESO

@login_required
def pasar_proyecto_a_proceso(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="SOLICITADO"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = PasarProyectoAProcesoForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():
        proyecto = formulario.save(commit=False)

        proyecto.estado = "PROCESO"
        proyecto.save()
        formulario.save_m2m()

        return redirect("proyectos_en_proceso")

    return render(
        request,
        "proyectos/pasar_proyecto_a_proceso.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# CAMBIAR PROYECTO A DENEGADO

@login_required
def denegar_proyecto(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="SOLICITADO"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = PasarProyectoADenegadoForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():
        proyecto = formulario.save(commit=False)

        proyecto.estado = "DENEGADO"
        proyecto.save()
        formulario.save_m2m()

        return redirect("proyectos_denegados")

    return render(
        request,
        "proyectos/denegar_proyecto.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# BORRAR PROYECTO SOLICITADO

@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def borrar_proyecto_solicitado(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="SOLICITADO"
    )

    error = None

    if request.method == "POST":
        try:
            proyecto.delete()

            return redirect("proyectos_solicitados")

        except ProtectedError:
            error = (
                "No se puede borrar este proyecto porque "
                "tiene información relacionada protegida."
            )

    return render(
        request,
        "proyectos/borrar_proyecto_solicitado.html",
        {
            "proyecto": proyecto,
            "error": error,
        }
    )


# DEVOLVER PROYECTO SOLICITADO A DEFINICIÓN

@login_required
@require_POST
def volver_proyecto_a_definicion(request, id):
    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="SOLICITADO"
    )

    comprobar_permiso_edicion(request, proyecto)

    proyecto.estado = "DEFINICION"
    proyecto.save(update_fields=["estado"])

    return redirect("proyectos_en_definicion")


# ==========================================
# EDITAR PROYECTO EN NEGOCIACIÓN
# ==========================================

@login_required
def editar_proyecto_negociacion(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="NEGOCIACION"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = EditarProyectoNegociacionForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():

        formulario.save()

        return redirect("proyectos_en_negociacion")

    return render(
        request,
        "proyectos/editar_proyecto_negociacion.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )
    


# ==========================================
# PASAR DE NEGOCIACIÓN A PROCESO
# ==========================================

@login_required
def pasar_negociacion_a_proceso(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="NEGOCIACION"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = PasarProyectoAProcesoForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():

        proyecto = formulario.save(commit=False)

        proyecto.estado = "PROCESO"
        proyecto.save()
        formulario.save_m2m()

        return redirect("proyectos_en_proceso")

    return render(
        request,
        "proyectos/pasar_negociacion_a_proceso.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )
    

# ==========================================
# PASAR DE NEGOCIACIÓN A DENEGADO
# ==========================================

@login_required
def denegar_proyecto_negociacion(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="NEGOCIACION"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = PasarProyectoADenegadoForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():

        proyecto = formulario.save(commit=False)

        proyecto.estado = "DENEGADO"
        proyecto.save()
        formulario.save_m2m()

        return redirect("proyectos_denegados")

    return render(
        request,
        "proyectos/denegar_proyecto_negociacion.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# ==========================================
# BORRAR PROYECTO EN NEGOCIACIÓN
# ==========================================

@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def borrar_proyecto_negociacion(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="NEGOCIACION"
    )

    error = None

    if request.method == "POST":

        try:
            proyecto.delete()

            return redirect("proyectos_en_negociacion")

        except ProtectedError:
            error = (
                "No se puede borrar este proyecto porque "
                "tiene información relacionada protegida."
            )

    return render(
        request,
        "proyectos/borrar_proyecto_negociacion.html",
        {
            "proyecto": proyecto,
            "error": error,
        }
    )


# ==========================================
# VOLVER DE NEGOCIACIÓN A SOLICITADO
# ==========================================

@login_required
@require_POST
def volver_negociacion_a_solicitado(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="NEGOCIACION"
    )

    comprobar_permiso_edicion(request, proyecto)

    proyecto.estado = "SOLICITADO"

    proyecto.save(update_fields=["estado"])

    return redirect("proyectos_solicitados")


# ==========================================
# EDITAR PROYECTO EN PROCESO
# ==========================================

@login_required
def editar_proyecto_proceso(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="PROCESO"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = EditarProyectoProcesoForm(
        request.POST or None,
        instance=proyecto,
        request=request
    )

    if request.method == "POST" and formulario.is_valid():

        formulario.save()

        return redirect("proyectos_en_proceso")

    return render(
        request,
        "proyectos/editar_proyecto_proceso.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )
    

# ==========================================
# FINALIZAR PROYECTO EN PROCESO
# ==========================================

@login_required
def finalizar_proyecto_proceso(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="PROCESO"
    )

    comprobar_permiso_edicion(request, proyecto)

    formulario = FinalizarProyectoDefinicionForm(
        request.POST or None,
        instance=proyecto
    )

    if request.method == "POST" and formulario.is_valid():


        if Tarea.objects.filter(proyecto=proyecto, finalizada=False).exists():
            messages.error(request, "No puedes finalizar el proyecto mientras tenga tareas pendientes.")
            return redirect("detalle_proyecto", id=proyecto.pk)
        proyecto = formulario.save(commit=False)

        proyecto.estado = "FINALIZADO"
        proyecto.save()
        formulario.save_m2m()

        return redirect("proyectos_finalizados")

    return render(
        request,
        "proyectos/finalizar_proyecto_proceso.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )
    

# ==========================================
# BORRAR PROYECTO EN PROCESO
# ==========================================

@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def borrar_proyecto_proceso(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="PROCESO"
    )

    error = None

    if request.method == "POST":
        try:
            proyecto.delete()
            return redirect("proyectos_en_proceso")

        except ProtectedError:
            error = (
                "No se puede borrar este proyecto porque "
                "tiene información relacionada protegida."
            )

    return render(
        request,
        "proyectos/borrar_proyecto_proceso.html",
        {
            "proyecto": proyecto,
            "error": error,
        }
    )
    

# ==========================================
# VOLVER AL ESTADO ANTERIOR DESDE PROCESO
# ==========================================

@login_required
def volver_estado_anterior_proceso(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="PROCESO"
    )

    comprobar_permiso_edicion(request, proyecto)

    if request.method == "POST":

        formulario = VolverEstadoAnteriorProcesoForm(
            request.POST
        )

        if formulario.is_valid():

            nuevo_estado = formulario.cleaned_data["estado"]

            proyecto.estado = nuevo_estado
            proyecto.save(update_fields=["estado"])

            if nuevo_estado == "DEFINICION":
                return redirect("proyectos_en_definicion")

            elif nuevo_estado == "SOLICITADO":
                return redirect("proyectos_solicitados")

            elif nuevo_estado == "NEGOCIACION":
                return redirect("proyectos_en_negociacion")

    else:
        formulario = VolverEstadoAnteriorProcesoForm()

    return render(
        request,
        "proyectos/volver_estado_anterior_proceso.html",
        {
            "proyecto": proyecto,
            "formulario": formulario,
        }
    )


# ==========================================
# REACTIVAR PROYECTO FINALIZADO
# ==========================================

@login_required
def reactivar_proyecto_finalizado(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="FINALIZADO"
    )

    comprobar_permiso_edicion(request, proyecto)

    if request.method == "POST":

        proyecto.estado = "PROCESO"
        proyecto.save(update_fields=["estado"])

        return redirect("proyectos_en_proceso")

    return render(
        request,
        "proyectos/reactivar_proyecto_finalizado.html",
        {
            "proyecto": proyecto,
        }
    )


# ==========================================
# BORRAR PROYECTO FINALIZADO
# ==========================================

@login_required
@rol_activo_requerido("ADMIN")
def borrar_proyecto_finalizado(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="FINALIZADO"
    )

    error = None

    if request.method == "POST":

        try:
            proyecto.delete()

            return redirect("proyectos_finalizados")

        except ProtectedError:
            error = (
                "No se puede borrar este proyecto porque "
                "tiene información relacionada protegida."
            )

    return render(
        request,
        "proyectos/borrar_proyecto_finalizado.html",
        {
            "proyecto": proyecto,
            "error": error,
        }
    )

# ==========================================
# COPIAR PROYECTO DENEGADO A DEFINICIÓN
# ==========================================


@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def copiar_proyecto_denegado(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="DENEGADO"
    )

    if request.method == "POST":

        formulario = CopiarProyectoDenegadoForm(
            request.POST,
            request=request
        )

        if formulario.is_valid():

            nuevo_proyecto = formulario.save(commit=False)

            nuevo_proyecto.estado = "DEFINICION"

            nuevo_proyecto.save()
            formulario.save_m2m()

            return redirect("proyectos_en_definicion")

    else:

        datos_iniciales = {
            campo: getattr(proyecto, campo)
            for campo in CopiarProyectoDenegadoForm.Meta.fields
        }

        formulario = CopiarProyectoDenegadoForm(
            initial=datos_iniciales
        )

    return render(
        request,
        "proyectos/copiar_proyecto_denegado.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# ==========================================
# BORRAR PROYECTO DENEGADO
# ==========================================

@login_required
@rol_activo_requerido("ADMIN")
def borrar_proyecto_denegado(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="DENEGADO"
    )

    error = None

    if request.method == "POST":

        try:
            proyecto.delete()

            return redirect("proyectos_denegados")

        except ProtectedError:
            error = (
                "No se puede borrar este proyecto porque "
                "tiene información relacionada protegida."
            )

    return render(
        request,
        "proyectos/borrar_proyecto_denegado.html",
        {
            "proyecto": proyecto,
            "error": error,
        }
    )
    

# ==========================================
# VOLVER DE DENEGADO A UN ESTADO ANTERIOR
# ==========================================

@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def volver_estado_anterior_denegado(request, id):

    proyecto = get_object_or_404(
        Proyecto,
        id=id,
        estado="DENEGADO"
    )

    formulario = VolverEstadoAnteriorProcesoForm(
        request.POST or None
    )

    if request.method == "POST" and formulario.is_valid():

        nuevo_estado = formulario.cleaned_data["estado"]

        proyecto.estado = nuevo_estado
        proyecto.save(update_fields=["estado"])

        if nuevo_estado == "DEFINICION":
            return redirect("proyectos_en_definicion")

        elif nuevo_estado == "SOLICITADO":
            return redirect("proyectos_solicitados")

        elif nuevo_estado == "NEGOCIACION":
            return redirect("proyectos_en_negociacion")

    return render(
        request,
        "proyectos/volver_estado_anterior_denegado.html",
        {
            "formulario": formulario,
            "proyecto": proyecto,
        }
    )


# ==========================================
# PANEL DE ADMINISTRACIÓN DE GESPROY
# ==========================================

# ==========================================
# ADMINISTRACIÓN DE VALIDADORES
# ==========================================

@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def gestion_validadores(request):
    """Solo los administradores habilitan o deshabilitan validadores."""

    if request.method == "POST":
        investigador = get_object_or_404(
            Investigador.objects.select_related("usuario"),
            pk=request.POST.get("investigador_id"),
        )
        accion = request.POST.get("accion")

        if accion == "activar":
            if investigador.usuario.is_staff or investigador.tiene_rol("ADMIN"):
                messages.error(
                    request,
                    "Los administradores no pueden ser validadores de horas.",
                )
            elif not investigador.usuario.is_active:
                messages.error(
                    request,
                    "No puedes activar un validador con la cuenta deshabilitada.",
                )
            else:
                investigador.puede_validar_horas = True
                investigador.save(update_fields=["puede_validar_horas"])
                messages.success(
                    request,
                    "Investigador autorizado para validar horas.",
                )

        elif accion == "desactivar":
            if Dedicacion.objects.filter(validador=investigador).exists():
                messages.error(
                    request,
                    "Primero debes reasignar o retirar este validador "
                    "de las dedicaciones de los proyectos.",
                )
            else:
                investigador.puede_validar_horas = False
                investigador.save(update_fields=["puede_validar_horas"])
                messages.success(
                    request,
                    "Permiso de validador desactivado.",
                )
        else:
            messages.error(request, "Acción no válida.")

        return redirect("gestion_validadores")

    # CONSULTA INICIAL
    investigadores = (
        Investigador.objects
        .select_related("usuario")
        .annotate(
            asignaciones_como_validador=Count(
                "dedicaciones_como_validador"
            )
        )
    )

    # BÚSQUEDA
    busqueda = request.GET.get("q", "").strip()[:100]

    if busqueda:
        investigadores = investigadores.filter(
            Q(usuario__username__icontains=busqueda)
            | Q(usuario__first_name__icontains=busqueda)
            | Q(usuario__last_name__icontains=busqueda)
            | Q(usuario__email__icontains=busqueda)
        )

    # FILTRO DE AUTORIZACIÓN
    estado = request.GET.get("estado", "")

    if estado == "autorizado":
        investigadores = investigadores.filter(
            puede_validar_horas=True
        )
    elif estado == "no_autorizado":
        investigadores = investigadores.filter(
            puede_validar_horas=False
        )

    # FILTRO DE ESTADO DE CUENTA
    cuenta = request.GET.get("cuenta", "")

    if cuenta == "activa":
        investigadores = investigadores.filter(
            usuario__is_active=True
        )
    elif cuenta == "inactiva":
        investigadores = investigadores.filter(
            usuario__is_active=False
        )

    # FILTRO DE ASIGNACIONES
    asignaciones = request.GET.get("asignaciones", "")

    if asignaciones == "con_asignaciones":
        investigadores = investigadores.filter(
            asignaciones_como_validador__gt=0
        )
    elif asignaciones == "sin_asignaciones":
        investigadores = investigadores.filter(
            asignaciones_como_validador=0
        )

    # ORDENACIÓN
    orden = request.GET.get("orden", "nombre_asc")

    ordenaciones = {
        "nombre_asc": (
            "usuario__last_name",
            "usuario__first_name",
            "usuario__username",
        ),
        "nombre_desc": (
            "-usuario__last_name",
            "-usuario__first_name",
            "usuario__username",
        ),
        "usuario_asc": (
            "usuario__username",
        ),
        "usuario_desc": (
            "-usuario__username",
        ),
        "asignaciones_asc": (
            "asignaciones_como_validador",
        ),
        "asignaciones_desc": (
            "-asignaciones_como_validador",
        ),
        "estado_asc": (
            "puede_validar_horas",
        ),
        "estado_desc": (
            "-puede_validar_horas",
        ),
    }

    if orden not in ordenaciones:
        orden = "nombre_asc"

    investigadores = investigadores.order_by(
        *ordenaciones[orden]
    )

    # TOTAL DE RESULTADOS
    total_resultados = investigadores.count()

    # RESULTADOS POR PÁGINA
    opciones_por_pagina = [10, 20, 50, 100]

    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except (TypeError, ValueError):
        por_pagina = 20

    if por_pagina not in opciones_por_pagina:
        por_pagina = 20

    # PAGINACIÓN
    paginador = Paginator(
        investigadores,
        por_pagina,
    )

    pagina = paginador.get_page(
        request.GET.get("page", 1)
    )

    # CONSERVAR FILTROS Y ORDENACIÓN AL CAMBIAR DE PÁGINA
    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "proyectos/gestion_validadores.html",
        {
            "pagina": pagina,
            "busqueda": busqueda,
            "estado": estado,
            "cuenta": cuenta,
            "asignaciones": asignaciones,
            "orden": orden,
            "por_pagina": por_pagina,
            "opciones_por_pagina": opciones_por_pagina,
            "total_resultados": total_resultados,
            "parametros_paginacion": parametros.urlencode(),
        },
    )



@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def panel_administracion(request):
    return render(
        request,
        "proyectos/panel_administracion.html",
    )


# ==========================================
# ADMINISTRACIÓN DE SOCIOS
# ==========================================

@login_required
@rol_activo_requerido("ADMIN")
def gestion_socios(request):

    # TOTAL GENERAL DE SOCIOS
    total_socios = Socio.objects.count()

    # CONSULTA DE SOCIOS Y CONTACTOS
    socios = Socio.objects.prefetch_related(
        Prefetch(
            "contactosocio_set",
            queryset=ContactoSocio.objects.order_by("id"),
            to_attr="contactos"
        )
    )

    # FILTRO POR NOMBRE DE EMPRESA
    nombre = request.GET.get("socio", "").strip()

    if nombre:
        socios = socios.filter(
            nombre_empresa__icontains=nombre
        )

    # FILTRO POR RESPONSABLE
    responsable = request.GET.get("responsable", "").strip()

    if responsable:
        socios = socios.filter(
            Q(contactosocio__nombre__icontains=responsable) |
            Q(contactosocio__apellido__icontains=responsable)
        )

    # FILTRO POR CORREO ELECTRÓNICO
    correo = request.GET.get("correo", "").strip()

    if correo:
        socios = socios.filter(
            contactosocio__email__icontains=correo
        )

    # EVITAR SOCIOS DUPLICADOS
    socios = socios.distinct()

    # ORDEN ALFABÉTICO
    orden = request.GET.get("orden", "asc")

    if orden == "desc":
        socios = socios.order_by("-nombre_empresa")
    else:
        orden = "asc"
        socios = socios.order_by("nombre_empresa")

    # TOTAL DE RESULTADOS FILTRADOS
    total_resultados = socios.count()

    # RESULTADOS POR PÁGINA
    por_pagina_opciones = [10, 20, 50]

    try:
        por_pagina = int(request.GET.get("por_pagina", 10))
    except (TypeError, ValueError):
        por_pagina = 10

    if por_pagina not in por_pagina_opciones:
        por_pagina = 10

    # PAGINACIÓN
    paginador = Paginator(socios, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/gestion_socios.html",
        {
            "socios": pagina.object_list,
            "total_socios": total_socios,
            "total_resultados": total_resultados,
            "pagina": pagina,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
            "orden": orden,
        }
    )

# ==========================================
# AÑADIR SOCIO
# ==========================================

@login_required
@rol_activo_requerido("ADMIN")
def anadir_socio(request):

    if request.method == "POST":

        formulario = CrearSocioForm(request.POST)

        if formulario.is_valid():

            formulario.save()

            return redirect("gestion_socios")

    else:

        formulario = CrearSocioForm()

    return render(
        request,
        "proyectos/anadir_socio.html",
        {
            "formulario": formulario,
        }
    )


# ==========================================
# ADMINISTRACIÓN DE TIPOS DE PROYECTO
# ==========================================


@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def gestion_tipos_proyecto(request):

    # CONSULTA INICIAL
    tipos = TipoProyecto.objects.all()

    # ALTA DE UN NUEVO TIPO
    if request.method == "POST":

        formulario = CrearTipoProyectoForm(request.POST)

        if formulario.is_valid():
            formulario.save()
            return redirect("gestion_tipos_proyecto")

    else:
        formulario = CrearTipoProyectoForm()

    # FILTRO POR NOMBRE
    nombre = request.GET.get("tipo", "").strip()

    if nombre:
        tipos = tipos.filter(nombre__icontains=nombre)

    # ORDEN ALFABÉTICO
    orden = request.GET.get("orden", "asc")

    if orden == "desc":
        tipos = tipos.order_by("-nombre")
    else:
        orden = "asc"
        tipos = tipos.order_by("nombre")

    # TOTAL DE RESULTADOS
    total_resultados = tipos.count()

    # RESULTADOS POR PÁGINA
    por_pagina_opciones = [10, 20, 50]

    try:
        por_pagina = int(request.GET.get("por_pagina", 10))
    except (TypeError, ValueError):
        por_pagina = 10

    if por_pagina not in por_pagina_opciones:
        por_pagina = 10

    # PAGINACIÓN
    paginador = Paginator(tipos, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/gestion_tipos_proyecto.html",
        {
            "tipos": pagina.object_list,
            "formulario": formulario,
            "pagina": pagina,
            "total_resultados": total_resultados,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
            "orden": orden,
        }
    )

# ==========================================
# ADMINISTRACIÓN DE ORGANISMOS
# ==========================================

@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def gestion_organismos(request):

    # CONSULTA INICIAL
    organismos = Organismo.objects.all()

    # ALTA DE UN NUEVO ORGANISMO
    if request.method == "POST":

        formulario = CrearOrganismoForm(request.POST)

        if formulario.is_valid():
            formulario.save()
            return redirect("gestion_organismos")

    else:
        formulario = CrearOrganismoForm()

    # FILTRO POR NOMBRE
    nombre = request.GET.get("organismo", "").strip()

    if nombre:
        organismos = organismos.filter(nombre__icontains=nombre)

    # ORDEN ALFABÉTICO
    orden = request.GET.get("orden", "asc")

    if orden == "desc":
        organismos = organismos.order_by("-nombre")
    else:
        orden = "asc"
        organismos = organismos.order_by("nombre")

    # TOTAL DE RESULTADOS
    total_resultados = organismos.count()

    # RESULTADOS POR PÁGINA
    por_pagina_opciones = [10, 20, 50]

    try:
        por_pagina = int(request.GET.get("por_pagina", 10))
    except (TypeError, ValueError):
        por_pagina = 10

    if por_pagina not in por_pagina_opciones:
        por_pagina = 10

    # PAGINACIÓN
    paginador = Paginator(organismos, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/gestion_organismos.html",
        {
            "organismos": pagina.object_list,
            "formulario": formulario,
            "pagina": pagina,
            "total_resultados": total_resultados,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
            "orden": orden,
        }
    )

# ==========================================
# ADMINISTRACIÓN DE TIPOS DE PARTICIPACIÓN
# ==========================================


@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def gestion_tipos_participacion(request):

    # CONSULTA INICIAL
    tipos = TipoParticipacion.objects.all()

    # ALTA DE UN NUEVO TIPO DE PARTICIPACIÓN
    if request.method == "POST":

        formulario = CrearTipoParticipacionForm(request.POST)

        if formulario.is_valid():
            formulario.save()
            return redirect("gestion_tipos_participacion")

    else:
        formulario = CrearTipoParticipacionForm()

    # FILTRO POR NOMBRE
    nombre = request.GET.get("tipo", "").strip()

    if nombre:
        tipos = tipos.filter(nombre__icontains=nombre)

    # ORDEN ALFABÉTICO
    orden = request.GET.get("orden", "asc")

    if orden == "desc":
        tipos = tipos.order_by("-nombre")
    else:
        orden = "asc"
        tipos = tipos.order_by("nombre")

    # TOTAL DE RESULTADOS
    total_resultados = tipos.count()

    # RESULTADOS POR PÁGINA
    por_pagina_opciones = [10, 20, 50]

    try:
        por_pagina = int(request.GET.get("por_pagina", 10))
    except (TypeError, ValueError):
        por_pagina = 10

    if por_pagina not in por_pagina_opciones:
        por_pagina = 10

    # PAGINACIÓN
    paginador = Paginator(tipos, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/gestion_tipos_participacion.html",
        {
            "tipos": pagina.object_list,
            "formulario": formulario,
            "pagina": pagina,
            "total_resultados": total_resultados,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
            "orden": orden,
        }
    )


# ==========================================
# ADMINISTRACIÓN DE ÁREAS
# ==========================================

@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def gestion_areas(request):

    # CONSULTA INICIAL
    areas = Area.objects.all()

    # ALTA DE UNA NUEVA ÁREA
    if request.method == "POST":

        formulario = CrearAreaForm(request.POST)

        if formulario.is_valid():
            formulario.save()
            return redirect("gestion_areas")

    else:
        formulario = CrearAreaForm()

    # FILTRO POR NOMBRE
    nombre = request.GET.get("area", "").strip()

    if nombre:
        areas = areas.filter(nombre__icontains=nombre)

    # ORDEN ALFABÉTICO
    orden = request.GET.get("orden", "asc")

    if orden == "desc":
        areas = areas.order_by("-nombre")
    else:
        orden = "asc"
        areas = areas.order_by("nombre")

    # TOTAL DE RESULTADOS
    total_resultados = areas.count()

    # RESULTADOS POR PÁGINA
    por_pagina_opciones = [10, 20, 50]

    try:
        por_pagina = int(request.GET.get("por_pagina", 10))
    except (TypeError, ValueError):
        por_pagina = 10

    if por_pagina not in por_pagina_opciones:
        por_pagina = 10

    # PAGINACIÓN
    paginador = Paginator(areas, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/gestion_areas.html",
        {
            "areas": pagina.object_list,
            "formulario": formulario,
            "pagina": pagina,
            "total_resultados": total_resultados,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
            "orden": orden,
        }
    )


# ==========================================
# BÚSQUEDA AVANZADA DE PROYECTOS
# ==========================================

@login_required
def buscar_proyectos(request):

    formulario = BuscarProyectosForm(request.GET or None)

    proyectos = None

    # Solo buscamos al pulsar el botón Buscar
    if "buscar" in request.GET and formulario.is_valid():

        datos = formulario.cleaned_data

        proyectos = Proyecto.objects.select_related(
            "organismo",
            "tipo_proyecto",
            "tipo_participacion",
            "investigador_principal__usuario"
        ).all()

        proyectos = proyectos_visibles_para(request, proyectos)

        # ACRÓNIMO
        if datos.get("usar_acronimo"):
            proyectos = proyectos.filter(
                acronimo__icontains=datos["acronimo"]
            )

        # NOMBRE
        if datos.get("usar_nombre"):
            proyectos = proyectos.filter(
                nombre__icontains=datos["nombre"]
            )

        # ESTADO
        if datos.get("usar_estado"):
            proyectos = proyectos.filter(
                estado__in=datos["estado"]
            )

        # ORGANISMO
        if datos.get("usar_organismo"):
            proyectos = proyectos.filter(
                organismo=datos["organismo"]
            )

        # TIPO DE PROYECTO
        if datos.get("usar_tipo_proyecto"):
            proyectos = proyectos.filter(
                tipo_proyecto=datos["tipo_proyecto"]
            )

        # PARTICIPACIÓN
        if datos.get("usar_participacion"):
            proyectos = proyectos.filter(
                tipo_participacion=datos["participacion"]
            )

        # INVESTIGADOR
        if datos.get("usar_investigador"):

            investigador = datos["investigador"]

            proyectos_asociados = Dedicacion.objects.filter(
                investigador=investigador
            ).values("proyecto_id")

            proyectos = proyectos.filter(
                Q(investigador_principal=investigador)
                | Q(id__in=proyectos_asociados)
            )

        # SOCIO
        if datos.get("usar_socio"):

            proyectos_del_socio = (
                ParticipacionSocio.objects.filter(
                    socio=datos["socio"]
                ).values("proyecto_id")
            )

            proyectos = proyectos.filter(
                id__in=proyectos_del_socio
            )

        # ÁREAS
        if datos.get("usar_areas"):
            proyectos = proyectos.filter(
                areas=datos["areas"]
            )

        proyectos = proyectos.distinct().order_by(
            "acronimo"
        )

    return render(
        request,
        "proyectos/buscar_proyectos.html",
        {
            "formulario": formulario,
            "proyectos": proyectos,
        }
    )
    

# ==========================================
# MIS PROYECTOS
# ==========================================

@login_required
def mis_proyectos(request):
    investigador = Investigador.objects.filter(
        usuario=request.user
    ).first()

    solo_responsable = request.GET.get("solo_responsable") == "1"
    busqueda = request.GET.get("q", "").strip()[:200]
    estado = request.GET.get("estado", "").strip()

    opciones_orden = {
        "acronimo_asc": ("acronimo", "pk"),
        "acronimo_desc": ("-acronimo", "pk"),
        "nombre_asc": ("nombre", "pk"),
        "nombre_desc": ("-nombre", "pk"),
        "estado_asc": ("estado", "acronimo", "pk"),
        "estado_desc": ("-estado", "acronimo", "pk"),
    }

    orden = request.GET.get("orden", "acronimo_asc")
    if orden not in opciones_orden:
        orden = "acronimo_asc"

    opciones_por_pagina = [10, 20, 50, 100]

    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except (TypeError, ValueError):
        por_pagina = 20

    if por_pagina not in opciones_por_pagina:
        por_pagina = 20

    if investigador is None:
        consulta = Proyecto.objects.none()
    else:
        proyectos_asociados = Dedicacion.objects.filter(
            investigador=investigador
        ).values("proyecto_id")

        consulta = Proyecto.objects.filter(
            Q(investigador_principal=investigador)
            | Q(id__in=proyectos_asociados)
        )

        if solo_responsable:
            consulta = consulta.filter(
                investigador_principal=investigador
            )

    if busqueda:
        consulta = consulta.filter(
            Q(acronimo__icontains=busqueda)
            | Q(nombre__icontains=busqueda)
        )

    if estado:
        consulta = consulta.filter(estado=estado)

    consulta = (
        consulta
        .select_related("investigador_principal", "organismo")
        .distinct()
        .order_by(*opciones_orden[orden])
    )

    valores_estado = (
        Proyecto.objects.order_by()
        .values_list("estado", flat=True)
        .distinct()
    )

    estados_disponibles = [
        {
            "valor": valor,
            "nombre": Proyecto(estado=valor).get_estado_display()
        }
        for valor in valores_estado
        if valor
    ]

    total_resultados = consulta.count()

    paginador = Paginator(consulta, por_pagina)
    pagina = paginador.get_page(request.GET.get("page", 1))

    for proyecto in pagina:
        proyecto.es_responsable = (
            investigador is not None
            and proyecto.investigador_principal_id == investigador.id
        )

    parametros_paginacion = request.GET.copy()
    parametros_paginacion.pop("page", None)

    return render(
        request,
        "proyectos/mis_proyectos.html",
        {
            "proyectos": pagina,
            "pagina": pagina,
            "investigador": investigador,
            "solo_responsable": solo_responsable,
            "busqueda": busqueda,
            "estado": estado,
            "estados_disponibles": estados_disponibles,
            "orden": orden,
            "por_pagina": por_pagina,
            "opciones_por_pagina": opciones_por_pagina,
            "total_resultados": total_resultados,
            "parametros_paginacion": parametros_paginacion,
        }
    )

# ==========================================
# ADMINISTRACIÓN DE LÍNEAS DE INVESTIGACIÓN
# ==========================================

@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
def gestion_lineas_investigacion(request):
    if request.method == "POST":
        formulario = CrearLineaInvestigacionForm(request.POST)
        if formulario.is_valid():
            formulario.save()
            return redirect("gestion_lineas_investigacion")
    else:
        formulario = CrearLineaInvestigacionForm()

    lineas = LineaInvestigacion.objects.prefetch_related(
        "asignacion_set"
    )

    # Filtro por nombre
    nombre = request.GET.get("linea", "").strip()
    if nombre:
        lineas = lineas.filter(nombre__icontains=nombre)

    # Obtener todas las líneas filtradas
    lineas = list(lineas)

    # Calcular importes y porcentajes
    for linea in lineas:
        porcentaje_asignado = sum(
            (
                asignacion.porcentaje
                for asignacion in linea.asignacion_set.all()
            ),
            Decimal("0")
        )

        importe_asignado = (
            linea.presupuesto
            * porcentaje_asignado
            / Decimal("100")
        ).quantize(Decimal("0.01"))

        linea.porcentaje_asignado = porcentaje_asignado
        linea.importe_asignado = importe_asignado
        linea.importe_disponible = (
            linea.presupuesto - importe_asignado
        )

    # Filtro por disponibilidad
    disponibilidad = request.GET.get("disponibilidad", "")

    if disponibilidad == "disponible":
        lineas = [
            linea for linea in lineas
            if linea.importe_disponible > 0
        ]
    elif disponibilidad == "no_disponible":
        lineas = [
            linea for linea in lineas
            if linea.importe_disponible <= 0
        ]

    # Ordenación
    orden = request.GET.get("orden", "nombre_asc")

    if orden == "nombre_desc":
        lineas.sort(key=lambda x: x.nombre.lower(), reverse=True)

    elif orden == "presupuesto_asc":
        lineas.sort(key=lambda x: x.presupuesto)

    elif orden == "presupuesto_desc":
        lineas.sort(
            key=lambda x: x.presupuesto,
            reverse=True
        )

    elif orden == "porcentaje_asc":
        lineas.sort(key=lambda x: x.porcentaje_asignado)

    elif orden == "porcentaje_desc":
        lineas.sort(
            key=lambda x: x.porcentaje_asignado,
            reverse=True
        )

    else:
        orden = "nombre_asc"
        lineas.sort(key=lambda x: x.nombre.lower())

    total_resultados = len(lineas)

    # Paginación
    por_pagina_opciones = [10, 20, 50]

    try:
        por_pagina = int(request.GET.get("por_pagina", 10))
    except (TypeError, ValueError):
        por_pagina = 10

    if por_pagina not in por_pagina_opciones:
        por_pagina = 10

    paginador = Paginator(lineas, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "proyectos/gestion_lineas_investigacion.html",
        {
            "lineas": pagina.object_list,
            "formulario": formulario,
            "pagina": pagina,
            "total_resultados": total_resultados,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
            "orden": orden,
            "disponibilidad": disponibilidad,
        }
    )

# ==========================================
# VALIDAR PRESUPUESTO DISPONIBLE
# ==========================================

def comprobar_presupuesto_linea(
    linea,
    porcentaje,
    excluir_asignacion_id=None
):
    asignaciones = Asignacion.objects.filter(
        linea_investigacion=linea
    )

    # Al editar, descontar la asignación actual
    if excluir_asignacion_id is not None:
        asignaciones = asignaciones.exclude(
            pk=excluir_asignacion_id
        )

    porcentaje_utilizado = (
        asignaciones.aggregate(
            total=Sum("porcentaje")
        )["total"] or Decimal("0")
    )

    porcentaje_disponible = (
        Decimal("100") - porcentaje_utilizado
    )

    return porcentaje <= porcentaje_disponible, porcentaje_disponible


# ==========================================
# FINANCIACIÓN DE UN PROYECTO
# ==========================================

def calcular_cobertura_financiacion(proyecto, asignaciones):
    asignaciones = list(asignaciones)
    referencia = proyecto.importe_concedido_cesga
    total = Decimal("0.00")
    for asignacion in asignaciones:
        asignacion.importe_calculado = (
            asignacion.linea_investigacion.presupuesto
            * asignacion.porcentaje / Decimal("100")
        ).quantize(Decimal("0.01"))
        asignacion.porcentaje_cobertura = (
            (asignacion.importe_calculado / referencia * Decimal("100")).quantize(Decimal("0.01"))
            if referencia is not None and referencia > 0 else None
        )
        total += asignacion.importe_calculado
    porcentaje_total = None
    pendiente = None
    exceso = None
    if referencia is not None and referencia > 0:
        porcentaje_total = (total / referencia * Decimal("100")).quantize(Decimal("0.01"))
        pendiente = max(Decimal("0.00"), referencia - total)
        exceso = max(Decimal("0.00"), total - referencia)
    return {
        "asignaciones": asignaciones,
        "total_financiacion": total,
        "importe_referencia": referencia,
        "porcentaje_total_cobertura": porcentaje_total,
        "importe_pendiente": pendiente,
        "importe_exceso": exceso,
    }


@login_required
@rol_activo_requerido("ADMIN", "GERENTE", "ADMINISTRATIVO")
def financiacion_proyecto(request, proyecto_id):

    proyecto = get_object_or_404(
        Proyecto,
        pk=proyecto_id
    )

    formulario = AsignacionLineaForm()

    if request.method == "POST":

        accion = request.POST.get("accion")

        # ----------------------------------
        # AÑADIR ASIGNACIÓN
        # ----------------------------------
        if accion == "crear":

            formulario = AsignacionLineaForm(request.POST)

            if formulario.is_valid():

                linea = formulario.cleaned_data[
                    "linea_investigacion"
                ]

                porcentaje = formulario.cleaned_data[
                    "porcentaje"
                ]

                with transaction.atomic():

                    # Bloquea la línea mientras se comprueba
                    # su presupuesto (PostgreSQL).
                    linea = LineaInvestigacion.objects.select_for_update().get(
                        pk=linea.pk
                    )

                    asignacion_existente = Asignacion.objects.filter(
                        proyecto=proyecto,
                        linea_investigacion=linea
                    ).exists()

                    if asignacion_existente:

                        formulario.add_error(
                            "linea_investigacion",
                            "Esta línea ya está asignada al proyecto. "
                            "Puedes modificar su porcentaje en la tabla."
                        )

                    else:

                        permitido, disponible = comprobar_presupuesto_linea(
                            linea,
                            porcentaje
                        )

                        if not permitido:

                            formulario.add_error(
                                "porcentaje",
                                f"Esta línea solo tiene un "
                                f"{disponible}% disponible."
                            )

                        else:

                            Asignacion.objects.create(
                                proyecto=proyecto,
                                linea_investigacion=linea,
                                porcentaje=porcentaje
                            )

                            messages.success(
                                request,
                                "Línea de investigación asignada correctamente."
                            )

                            return redirect(
                                "financiacion_proyecto",
                                proyecto_id=proyecto.id
                            )

        # ----------------------------------
        # MODIFICAR PORCENTAJE
        # ----------------------------------
        elif accion == "editar":

            asignacion = get_object_or_404(
                Asignacion,
                pk=request.POST.get("asignacion_id"),
                proyecto=proyecto
            )

            formulario_edicion = EditarPorcentajeAsignacionForm(
                request.POST
            )

            if formulario_edicion.is_valid():

                nuevo_porcentaje = formulario_edicion.cleaned_data[
                    "porcentaje"
                ]

                with transaction.atomic():

                    linea = LineaInvestigacion.objects.select_for_update().get(
                        pk=asignacion.linea_investigacion_id
                    )

                    asignacion = get_object_or_404(
                        Asignacion,
                        pk=asignacion.pk,
                        proyecto=proyecto
                    )

                    permitido, disponible = comprobar_presupuesto_linea(
                        linea,
                        nuevo_porcentaje,
                        excluir_asignacion_id=asignacion.id
                    )

                    if permitido:

                        asignacion.porcentaje = nuevo_porcentaje
                        asignacion.save(
                            update_fields=["porcentaje"]
                        )

                        messages.success(
                            request,
                            "Asignación actualizada correctamente."
                        )

                    else:

                        messages.error(
                            request,
                            f"No se puede asignar ese porcentaje. "
                            f"El máximo disponible para esta asignación "
                            f"es {disponible}%."
                        )

            else:

                messages.error(
                    request,
                    "Introduce un porcentaje válido entre 0.01 y 100."
                )

            return redirect(
                "financiacion_proyecto",
                proyecto_id=proyecto.id
            )

        # ----------------------------------
        # ELIMINAR ASIGNACIÓN
        # ----------------------------------
        elif accion == "eliminar":

            asignacion = get_object_or_404(
                Asignacion,
                pk=request.POST.get("asignacion_id"),
                proyecto=proyecto
            )

            with transaction.atomic():

                LineaInvestigacion.objects.select_for_update().get(
                    pk=asignacion.linea_investigacion_id
                )

                asignacion.delete()

            messages.success(
                request,
                "Asignación eliminada correctamente."
            )

            return redirect(
                "financiacion_proyecto",
                proyecto_id=proyecto.id
            )

        else:

            messages.error(
                request,
                "Operación no reconocida."
            )

            return redirect(
                "financiacion_proyecto",
                proyecto_id=proyecto.id
            )

    # ----------------------------------
    # LISTADO Y CÁLCULOS
    # ----------------------------------
    asignaciones = list(
        Asignacion.objects.filter(
            proyecto=proyecto
        ).select_related(
            "linea_investigacion"
        ).order_by(
            "linea_investigacion__nombre"
        )
    )

    resumen_financiacion = calcular_cobertura_financiacion(proyecto, asignaciones)

    return render(
        request,
        "proyectos/financiacion_proyecto.html",
        {
            "proyecto": proyecto,
            **resumen_financiacion,
            "formulario": formulario,
        }
    )
    

# ==========================================
# ADMINISTRACIÓN - ASIGNACIONES DE UNA LÍNEA
# ==========================================

@login_required
@rol_activo_requerido("ADMIN")
def gestionar_asignaciones_linea(request, linea_id):

    linea = get_object_or_404(
        LineaInvestigacion,
        pk=linea_id
    )

    formulario = AsignacionProyectoForm()

    if request.method == "POST":

        accion = request.POST.get("accion")

        # ----------------------------------
        # CREAR ASIGNACIÓN
        # ----------------------------------
        if accion == "crear":

            formulario = AsignacionProyectoForm(
                request.POST
            )

            if formulario.is_valid():

                proyecto = formulario.cleaned_data["proyecto"]
                porcentaje = formulario.cleaned_data["porcentaje"]

                with transaction.atomic():

                    linea = LineaInvestigacion.objects.select_for_update().get(
                        pk=linea_id
                    )

                    existe = Asignacion.objects.filter(
                        linea_investigacion=linea,
                        proyecto=proyecto
                    ).exists()

                    if existe:

                        formulario.add_error(
                            "proyecto",
                            "Este proyecto ya tiene una asignación "
                            "de esta línea. Modifica la existente."
                        )

                    else:

                        permitido, disponible = comprobar_presupuesto_linea(
                            linea,
                            porcentaje
                        )

                        if not permitido:

                            formulario.add_error(
                                "porcentaje",
                                f"Solo queda disponible el {disponible}% "
                                "del presupuesto de esta línea."
                            )

                        else:

                            Asignacion.objects.create(
                                linea_investigacion=linea,
                                proyecto=proyecto,
                                porcentaje=porcentaje
                            )

                            messages.success(
                                request,
                                "Asignación creada correctamente."
                            )

                            return redirect(
                                "gestionar_asignaciones_linea",
                                linea_id=linea.id
                            )

        # ----------------------------------
        # EDITAR PORCENTAJE
        # ----------------------------------
        elif accion == "editar":

            formulario_edicion = EditarPorcentajeAsignacionForm(
                request.POST
            )

            if formulario_edicion.is_valid():

                porcentaje = formulario_edicion.cleaned_data[
                    "porcentaje"
                ]

                with transaction.atomic():

                    linea = LineaInvestigacion.objects.select_for_update().get(
                        pk=linea_id
                    )

                    asignacion = get_object_or_404(
                        Asignacion,
                        pk=request.POST.get("asignacion_id"),
                        linea_investigacion=linea
                    )

                    permitido, disponible = comprobar_presupuesto_linea(
                        linea,
                        porcentaje,
                        excluir_asignacion_id=asignacion.id
                    )

                    if permitido:

                        asignacion.porcentaje = porcentaje
                        asignacion.save(
                            update_fields=["porcentaje"]
                        )

                        messages.success(
                            request,
                            "Porcentaje actualizado correctamente."
                        )

                    else:

                        messages.error(
                            request,
                            f"No se puede asignar ese porcentaje. "
                            f"El máximo disponible para este proyecto "
                            f"es {disponible}%."
                        )

            else:

                messages.error(
                    request,
                    "Introduce un porcentaje válido entre 0.01 y 100."
                )

            return redirect(
                "gestionar_asignaciones_linea",
                linea_id=linea.id
            )

        # ----------------------------------
        # ELIMINAR ASIGNACIÓN
        # ----------------------------------
        elif accion == "eliminar":

            with transaction.atomic():

                linea = LineaInvestigacion.objects.select_for_update().get(
                    pk=linea_id
                )

                asignacion = get_object_or_404(
                    Asignacion,
                    pk=request.POST.get("asignacion_id"),
                    linea_investigacion=linea
                )

                asignacion.delete()

            messages.success(
                request,
                "Asignación eliminada correctamente."
            )

            return redirect(
                "gestionar_asignaciones_linea",
                linea_id=linea.id
            )

        else:

            messages.error(
                request,
                "Operación no reconocida."
            )

            return redirect(
                "gestionar_asignaciones_linea",
                linea_id=linea.id
            )

    # ----------------------------------
    # CONSULTAR ASIGNACIONES
    # ----------------------------------
    asignaciones = list(
        Asignacion.objects.filter(
            linea_investigacion=linea
        ).select_related(
            "proyecto"
        ).order_by(
            "proyecto__acronimo"
        )
    )

    porcentaje_asignado = Decimal("0")
    importe_asignado = Decimal("0")

    for asignacion in asignaciones:

        asignacion.importe_calculado = (
            linea.presupuesto
            * asignacion.porcentaje
            / Decimal("100")
        ).quantize(Decimal("0.01"))

        porcentaje_asignado += asignacion.porcentaje
        importe_asignado += asignacion.importe_calculado

    porcentaje_disponible = (
        Decimal("100") - porcentaje_asignado
    )

    importe_disponible = (
        linea.presupuesto - importe_asignado
    )

    return render(
        request,
        "proyectos/gestionar_asignaciones_linea.html",
        {
            "linea": linea,
            "formulario": formulario,
            "asignaciones": asignaciones,
            "porcentaje_asignado": porcentaje_asignado,
            "porcentaje_disponible": porcentaje_disponible,
            "importe_asignado": importe_asignado,
            "importe_disponible": importe_disponible,
        }
    )
    


# ==========================================
# LISTADO GENERAL DE PROYECTOS
# ==========================================


@login_required
def listado_proyectos(request):

    proyectos = Proyecto.objects.select_related(
        "organismo",
        "tipo_proyecto"
    )

    # VISIBILIDAD SEGÚN EL USUARIO
    proyectos = proyectos_visibles_para(request, proyectos)

    # BÚSQUEDA
    busqueda = request.GET.get("q", "").strip()

    if busqueda:
        proyectos = proyectos.filter(
            Q(acronimo__icontains=busqueda)
            | Q(nombre__icontains=busqueda)
            | Q(organismo__nombre__icontains=busqueda)
            | Q(tipo_proyecto__nombre__icontains=busqueda)
        )

    # FILTRAR POR ESTADO
    estados = list(Proyecto._meta.get_field("estado").choices)
    estados_validos = {valor for valor, etiqueta in estados}

    estado_actual = request.GET.get("estado", "")

    if estado_actual not in estados_validos:
        estado_actual = ""

    if estado_actual:
        proyectos = proyectos.filter(estado=estado_actual)

    # OPCIONES DE ORGANISMO
    organismos = (
        proyectos
        .exclude(organismo__isnull=True)
        .values_list("organismo_id", "organismo__nombre")
        .distinct()
        .order_by("organismo__nombre")
    )

    # FILTRO POR ORGANISMO
    organismo_actual = request.GET.get("organismo", "").strip()

    if organismo_actual == "sin_organismo":
        proyectos = proyectos.filter(organismo__isnull=True)
    elif organismo_actual:
        if organismo_actual.isdigit():
            proyectos = proyectos.filter(
                organismo_id=int(organismo_actual)
            )
        else:
            organismo_actual = ""

    # OPCIONES DE TIPO DE PROYECTO
    tipos_proyecto = (
        proyectos
        .exclude(tipo_proyecto__isnull=True)
        .values_list("tipo_proyecto_id", "tipo_proyecto__nombre")
        .distinct()
        .order_by("tipo_proyecto__nombre")
    )

    # FILTRO POR TIPO DE PROYECTO
    tipo_actual = request.GET.get("tipo", "").strip()

    if tipo_actual == "sin_tipo":
        proyectos = proyectos.filter(tipo_proyecto__isnull=True)
    elif tipo_actual:
        if tipo_actual.isdigit():
            proyectos = proyectos.filter(
                tipo_proyecto_id=int(tipo_actual)
            )
        else:
            tipo_actual = ""


    # ORDENACIÓN
    orden = request.GET.get("orden", "asc")

    ordenes_validos = [
        "asc",
        "desc",
        "tiempo_mayor",
        "tiempo_menor",
        "trabajo_mayor",
        "trabajo_menor",
    ]

    if orden not in ordenes_validos:
        orden = "asc"

    if orden == "asc":
        proyectos = proyectos.order_by(
            Lower("acronimo").asc(), "pk"
        )
    elif orden == "desc":
        proyectos = proyectos.order_by(
            Lower("acronimo").desc(), "pk"
        )

    # MATERIALIZAR LOS PROYECTOS FILTRADOS
    proyectos_lista = list(proyectos)

    # IDENTIFICADORES DE LOS PROYECTOS
    ids_proyectos = [p.pk for p in proyectos_lista]

    # AGRUPAR HORAS PREVISTAS POR PROYECTO
    horas_previstas_por_proyecto = {
        item["proyecto_id"]: item["total"] or 0
        for item in Tarea.objects.filter(
            proyecto_id__in=ids_proyectos
        ).values("proyecto_id").annotate(
            total=Sum("horas_estimadas")
        )
    }

    # AGRUPAR HORAS REALIZADAS POR PROYECTO
    horas_realizadas_por_proyecto = {
        item["tarea__proyecto_id"]: item["total"] or 0
        for item in RegistroHoras.objects.filter(
            tarea__proyecto_id__in=ids_proyectos
        ).values("tarea__proyecto_id").annotate(
            total=Sum("horas")
        )
    }

    hoy = timezone.localdate()

    # CALCULAR LOS DOS INDICADORES
    for proyecto in proyectos_lista:

        proyecto.porcentaje_tiempo = None
        proyecto.porcentaje_trabajo = None

        if proyecto.estado != "PROCESO":
            continue

        # PORCENTAJE DE TIEMPO
        porcentaje_tiempo = 0

        if proyecto.fecha_inicio and proyecto.fecha_fin:
            inicio = proyecto.fecha_inicio
            fin = proyecto.fecha_fin

            dias_totales = (fin - inicio).days
            dias_transcurridos = (hoy - inicio).days

            if dias_totales > 0:
                porcentaje_tiempo = (
                    dias_transcurridos / dias_totales
                ) * 100
            elif hoy >= fin:
                porcentaje_tiempo = 100

        proyecto.porcentaje_tiempo = max(
            0,
            min(100, round(porcentaje_tiempo))
        )

        # PORCENTAJE DE TRABAJO
        horas_previstas = horas_previstas_por_proyecto.get(
            proyecto.pk, 0
        )

        horas_realizadas = horas_realizadas_por_proyecto.get(
            proyecto.pk, 0
        )

        if horas_previstas > 0:
            porcentaje_trabajo = (
                horas_realizadas / horas_previstas
            ) * 100

            proyecto.porcentaje_trabajo = max(
                0,
                min(100, round(porcentaje_trabajo))
            )

    # ORDENAR POR SEGUIMIENTO TEMPORAL
    if orden in ("tiempo_mayor", "tiempo_menor"):

        proyectos_lista.sort(
            key=lambda p: (
                p.porcentaje_tiempo is None,
                -(p.porcentaje_tiempo or 0)
                if orden == "tiempo_mayor"
                else (p.porcentaje_tiempo or 0),
            )
        )

    # ORDENAR POR SEGUIMIENTO DE TRABAJO
    elif orden in ("trabajo_mayor", "trabajo_menor"):

        proyectos_lista.sort(
            key=lambda p: (
                p.porcentaje_trabajo is None,
                -(p.porcentaje_trabajo or 0)
                if orden == "trabajo_mayor"
                else (p.porcentaje_trabajo or 0),
            )
        )

    # PAGINACIÓN
    por_pagina_opciones = [10, 20, 50, 100]

    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except (TypeError, ValueError):
        por_pagina = 20

    if por_pagina not in por_pagina_opciones:
        por_pagina = 20

    paginador = Paginator(proyectos_lista, por_pagina)

    pagina = paginador.get_page(
        request.GET.get("pagina")
    )


    hoy = timezone.localdate()

    # CALCULAR TIEMPO Y HORAS PARA LOS PROYECTOS DE ESTA PÁGINA
    for proyecto in pagina.object_list:

        proyecto.porcentaje_tiempo = None
        proyecto.porcentaje_trabajo = None

        if proyecto.estado != "PROCESO":
            continue

        # PORCENTAJE DE TIEMPO
        porcentaje_tiempo = 0

        if proyecto.fecha_inicio and proyecto.fecha_fin:
            inicio = proyecto.fecha_inicio
            fin = proyecto.fecha_fin

            dias_totales = (fin - inicio).days
            dias_transcurridos = (hoy - inicio).days

            if dias_totales > 0:
                porcentaje_tiempo = (
                    dias_transcurridos / dias_totales
                ) * 100
            elif hoy >= fin:
                porcentaje_tiempo = 100

        proyecto.porcentaje_tiempo = max(
            0,
            min(100, round(porcentaje_tiempo))
        )

        # PORCENTAJE DE HORAS TRABAJADAS
        horas_previstas = (
            Tarea.objects.filter(
                proyecto=proyecto
            ).aggregate(
                total=Sum("horas_estimadas")
            )["total"] or 0
        )

        horas_realizadas = (
            RegistroHoras.objects.filter(
                tarea__proyecto=proyecto
            ).aggregate(
                total=Sum("horas")
            )["total"] or 0
        )

        if horas_previstas > 0:
            porcentaje_trabajo = (
                horas_realizadas / horas_previstas
            ) * 100

            proyecto.porcentaje_trabajo = max(
                0,
                min(100, round(porcentaje_trabajo))
            )

    return render(
        request,
        "proyectos/listado_proyectos.html",
        {
            "proyectos": pagina.object_list,
            "pagina": pagina,
            "total_resultados": paginador.count,
            "busqueda": busqueda,
            "estado_actual": estado_actual,
            "estados": estados,
            "organismos": organismos,
            "organismo_actual": organismo_actual,
            "tipos_proyecto": tipos_proyecto,
            "tipo_actual": tipo_actual,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
            "orden": orden,
        }
    )

# ==========================================
# CALENDARIO LABORAL
# ==========================================

@login_required
def calendario_laboral(request):

    anio_actual = timezone.localdate().year

    try:
        anio = int(request.GET.get("anio", anio_actual))
    except (TypeError, ValueError):
        anio = anio_actual

    if not 2000 <= anio <= 2100:
        anio = anio_actual

    festivos = Festivo.objects.filter(
        fecha__year=anio
    ).order_by("-fecha")

    anios_disponibles = list(
        range(anio_actual - 1, anio_actual + 2)
    )

    if anio not in anios_disponibles:
        anios_disponibles.append(anio)
        anios_disponibles.sort()

    return render(
        request,
        "proyectos/calendario_laboral.html",
        {
            "festivos": festivos,
            "anio": anio,
            "anios_disponibles": anios_disponibles,
        }
    )


# ==========================================
# CREAR FESTIVO
# ==========================================

@login_required
@rol_activo_requerido("ADMIN")
def crear_festivo(request):

    formulario = FestivoForm(request.POST or None)

    if request.method == "POST" and formulario.is_valid():

        festivo = formulario.save(commit=False)

        festivo.importado = False
        festivo.editado_manualmente = True

        festivo.save()

        messages.success(
            request,
            "Festivo creado correctamente."
        )

        return redirect(
            f"{reverse('calendario_laboral')}?anio={festivo.fecha.year}"
        )

    return render(
        request,
        "proyectos/formulario_festivo.html",
        {
            "formulario": formulario,
            "titulo": "Añadir festivo",
        }
    )


# ==========================================
# EDITAR FESTIVO
# ==========================================

@login_required
@rol_activo_requerido("ADMIN")
def editar_festivo(request, pk):

    festivo = get_object_or_404(Festivo, pk=pk)

    formulario = FestivoForm(
        request.POST or None,
        instance=festivo
    )

    if request.method == "POST" and formulario.is_valid():

        festivo = formulario.save(commit=False)

        # Proteger los cambios manuales frente
        # a posteriores importaciones.

        festivo.editado_manualmente = True
        festivo.save()

        messages.success(
            request,
            "Festivo actualizado correctamente."
        )

        return redirect(
            f"{reverse('calendario_laboral')}?anio={festivo.fecha.year}"
        )

    return render(
        request,
        "proyectos/formulario_festivo.html",
        {
            "formulario": formulario,
            "titulo": "Editar festivo",
        }
    )


# ==========================================
# ELIMINAR FESTIVO
# ==========================================

@login_required
@rol_activo_requerido("ADMIN")
@require_POST
def eliminar_festivo(request, pk):

    festivo = get_object_or_404(Festivo, pk=pk)

    anio = festivo.fecha.year

    festivo.delete()

    messages.success(
        request,
        "Festivo eliminado correctamente."
    )

    return redirect(
        f"{reverse('calendario_laboral')}?anio={anio}"
    )


# ==========================================
# EXTRAER FESTIVOS DEL JSON
# ==========================================

def extraer_festivos_api(datos, anio):

    """
    Localiza los registros de festivos en la
    respuesta JSON y valida sus campos.
    """

    registros = []

    def recorrer(elemento, profundidad=0):

        if profundidad > 8:
            return

        if isinstance(elemento, list):

            for item in elemento[:2000]:
                recorrer(item, profundidad + 1)

        elif isinstance(elemento, dict):

            if "date" in elemento and "name" in elemento:
                registros.append(elemento)
                return

            for valor in elemento.values():

                if isinstance(valor, (list, dict)):
                    recorrer(valor, profundidad + 1)

    recorrer(datos)

    ambitos = {
        "nacional": "nacional",
        "autonomico": "autonomico",
        "autonómico": "autonomico",
        "provincial": "provincial",
        "local": "local",
    }

    festivos = {}

    for registro in registros:

        try:
            fecha = date.fromisoformat(
                str(registro["date"])
            )
        except (ValueError, TypeError):
            continue

        if fecha.year != anio:
            continue

        nombre = str(
            registro.get("name") or ""
        ).strip()

        ambito = ambitos.get(
            str(registro.get("scope") or "").lower().strip()
        )

        if not nombre or not ambito:
            continue

        fuente = str(
            registro.get("source") or "Calendarios Nacionales"
        )[:200]

        url_fuente = str(
            registro.get("sourceUrl") or ""
        ).strip()

        # Solo permitir enlaces HTTP/HTTPS válidos.

        url_analizada = urlparse(url_fuente)

        if (
            url_analizada.scheme not in ("http", "https")
            or not url_analizada.netloc
        ):
            url_fuente = ""

        festivos[fecha] = {
            "fecha": fecha,
            "nombre": nombre[:200],
            "ambito": ambito,
            "fuente": fuente,
            "url_fuente": url_fuente[:500],
        }

    return list(festivos.values())


# ==========================================
# IMPORTAR CALENDARIO OFICIAL
# ==========================================

@login_required
@rol_activo_requerido("ADMIN", "GERENTE")
@require_POST
def importar_calendario_laboral(request):

    try:
        anio = int(request.POST.get("anio", ""))
    except (TypeError, ValueError):
        messages.error(
            request,
            "El año seleccionado no es válido."
        )
        return redirect("calendario_laboral")

    if not 2025 <= anio <= 2100:
        messages.error(
            request,
            "El año seleccionado no es válido."
        )
        return redirect("calendario_laboral")

    # Endpoint documentado para Santiago de Compostela.
    # Si cambia la estructura de la API,
    # habrá que actualizar esta URL.

    url = (
        "https://calendariosnacionales.com"
        f"/es/v1/{anio}/localidades/"
        "gal/a-coruna/santiago-de-compostela.json"
    )

    try:

        peticion = Request(
            url,
            headers={
                "User-Agent": "Gesproy/1.0",
                "Accept": "application/json",
            }
        )

        with urlopen(peticion, timeout=12) as respuesta:

            contenido = respuesta.read(2_000_001)

            if len(contenido) > 2_000_000:
                raise ValueError(
                    "La respuesta supera el tamaño permitido."
                )

        datos = json.loads(contenido.decode("utf-8"))

        festivos = extraer_festivos_api(datos, anio)

        if not festivos:
            raise ValueError(
                "La API no ha devuelto festivos válidos "
                "para el año seleccionado."
            )

    except (URLError, TimeoutError, ValueError) as error:

        messages.error(
            request,
            f"No se pudo importar el calendario: {error}"
        )

        return redirect(
            f"{reverse('calendario_laboral')}?anio={anio}"
        )

    creados = 0
    actualizados = 0
    conservados = 0

    with transaction.atomic():

        for datos_festivo in festivos:

            festivo_existente = Festivo.objects.filter(
                fecha=datos_festivo["fecha"]
            ).first()

            if festivo_existente is None:

                Festivo.objects.create(
                    **datos_festivo,
                    importado=True,
                    editado_manualmente=False
                )

                creados += 1
                continue

            # No sobrescribir festivos propios del centro
            # ni registros modificados por un administrador.

            if (
                not festivo_existente.importado
                or festivo_existente.editado_manualmente
            ):
                conservados += 1
                continue

            festivo_existente.nombre = datos_festivo["nombre"]
            festivo_existente.ambito = datos_festivo["ambito"]
            festivo_existente.fuente = datos_festivo["fuente"]
            festivo_existente.url_fuente = datos_festivo["url_fuente"]

            festivo_existente.save(
                update_fields=[
                    "nombre",
                    "ambito",
                    "fuente",
                    "url_fuente"
                ]
            )

            actualizados += 1

    messages.success(
        request,
        (
            f"Importación completada: "
            f"{creados} nuevos, "
            f"{actualizados} actualizados "
            f"y {conservados} cambios manuales conservados."
        )
    )

    return redirect(
        f"{reverse('calendario_laboral')}?anio={anio}"
    )
    
@login_required
@rol_activo_requerido("ADMIN")
@require_POST
def eliminar_organismo(request, organismo_id):
    
    organismo = get_object_or_404(Organismo, pk=organismo_id)
        
    if Proyecto.objects.filter(organismo=organismo).exists():
        messages.error(
            request,
            "No se puede eliminar el organismo porque tiene proyectos asociados."
        )
        return redirect("gestion_organismos")
        
    organismo.delete()
    messages.success(
        request,
        "Organismo eliminado correctamente."
    )
    return redirect("gestion_organismos")


@login_required
@rol_activo_requerido("ADMIN")
@require_POST
def eliminar_tipo_proyecto(request, tipo_id):
    
    tipo = get_object_or_404(TipoProyecto, pk=tipo_id)
    if Proyecto.objects.filter(tipo_proyecto=tipo).exists():
        messages.error(
            request,
            "No se puede eliminar el tipo de proyecto porque tiene proyectos asociados."
        )
        return redirect("gestion_tipos_proyecto")
    tipo.delete()
    messages.success(
        request,
        "Tipo de proyecto eliminado correctamente."
    )
    return redirect("gestion_tipos_proyecto")

@login_required
@rol_activo_requerido("ADMIN")
@require_POST
def eliminar_linea_investigacion(request, linea_id):
    
    linea = get_object_or_404(LineaInvestigacion, pk=linea_id)
    
    if Asignacion.objects.filter(linea_investigacion=linea).exists():
        messages.error(
            request,
            "No se puede eliminar la línea de investigación porque tiene asignaciones asociadas."
        )
        return redirect("gestion_lineas_investigacion")
    
    linea.delete()
    messages.success(
        request,
        "Línea de investigación eliminada correctamente."
    )
    return redirect("gestion_lineas_investigacion")

@login_required
@rol_activo_requerido("ADMIN")
@require_POST
def eliminar_area(request, area_id):

    area = get_object_or_404(
        Area, pk=area_id
    )

    if Proyecto.objects.filter(areas=area).exists():
        messages.error(
            request,
            "No se puede eliminar el área porque tiene proyectos asociados."
        )
        return redirect("gestion_areas")

    area.delete()

    messages.success(
        request,
        "Área eliminada correctamente."
    )

    return redirect("gestion_areas")

@login_required
@rol_activo_requerido("ADMIN")
@require_POST
def eliminar_socio(request, socio_id):

    socio = get_object_or_404(
        Socio, pk=socio_id
    )

    if ParticipacionSocio.objects.filter(socio=socio).exists():
        messages.error(
            request,
            "No se puede eliminar el socio porque participa en proyectos."
        )
        return redirect("gestion_socios")

    if ContactoSocio.objects.filter(socio=socio).exists():
        messages.error(
            request,
            "No se puede eliminar el socio porque tiene contactos asociados."
        )
        return redirect("gestion_socios")

    socio.delete()

    messages.success(
        request,
        "Socio eliminado correctamente."
    )

    return redirect("gestion_socios")

@login_required
@rol_activo_requerido("ADMIN")
@require_POST
def eliminar_tipo_participacion(request, tipo_id):

    tipo = get_object_or_404(
        TipoParticipacion, pk=tipo_id
    )

    if Proyecto.objects.filter(tipo_participacion=tipo).exists():
        messages.error(
            request,
            "No se puede eliminar el tipo de participación porque tiene proyectos asociados."
        )
        return redirect("gestion_tipos_participacion")

    tipo.delete()

    messages.success(
        request,
        "Tipo de participación eliminado correctamente."
    )

    return redirect("gestion_tipos_participacion")



