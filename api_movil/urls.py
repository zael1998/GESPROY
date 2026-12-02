from django.urls import path

from . import views
from . import horas_views
from . import editar_horas_views
from . import tareas_views
from . import comentarios_views
from . import validacion_horas_views


urlpatterns = [
    # ======================================
    # AUTENTICACIÓN
    # ======================================
    path(
        "csrf/",
        views.obtener_csrf,
        name="api_csrf",
    ),
    path(
        "login/",
        views.iniciar_sesion,
        name="api_login",
    ),
    path(
        "logout/",
        views.cerrar_sesion,
        name="api_logout",
    ),
    path(
        "usuario/",
        views.usuario_actual,
        name="api_usuario_actual",
    ),
    # ======================================
    # PROYECTOS
    # ======================================
    path(
        "mis-proyectos/",
        views.mis_proyectos,
        name="api_mis_proyectos",
    ),
    path(
        "proyectos/<int:id>/",
        views.detalle_proyecto,
        name="api_detalle_proyecto",
    ),
    # ======================================
    # TAREAS
    # ======================================
    path(
        "proyectos/<int:proyecto_id>/tareas/",
        tareas_views.tareas_proyecto,
        name="api_tareas_proyecto",
    ),
    path(
        "proyectos/<int:proyecto_id>/tareas/<int:tarea_id>/",
        tareas_views.gestionar_tarea,
        name="api_gestionar_tarea",
    ),
    path(
        "proyectos/<int:proyecto_id>/tareas/<int:tarea_id>/comentarios/",
        comentarios_views.comentarios_tarea,
        name="api_comentarios_tarea",
    ),
    path(
        "proyectos/<int:proyecto_id>/tareas/<int:tarea_id>/comentarios/<int:comentario_id>/",
        comentarios_views.gestionar_comentario,
        name="api_gestionar_comentario",
    ),
    path(
        "proyectos/<int:proyecto_id>/tareas/<int:tarea_id>/<str:accion>/",
        tareas_views.cambiar_estado_tarea,
        name="api_estado_tarea",
    ),
    # ======================================
    # HORAS
    # ======================================
    path(
        "horas/",
        horas_views.mis_horas,
        name="api_mis_horas",
    ),
    # Horas individuales.
    path(
        "horas/registrar/",
        horas_views.registrar_horas,
        name="api_registrar_horas",
    ),
    # Horas por periodos.
    path(
        "horas/periodos/",
        horas_views.registrar_horas_periodo,
        name="api_registrar_horas_periodo",
    ),
    # ======================================
    # VALIDACIÓN DE HORAS (SOLO VALIDADORES AUTORIZADOS)
    # ======================================
    path(
        "horas/validacion/",
        validacion_horas_views.consultar_validacion,
        name="api_consultar_validacion",
    ),
    path(
        "horas/validacion/registros/<int:registro_id>/",
        validacion_horas_views.validar_registro,
        name="api_validar_registro",
    ),
    path(
        "horas/validacion/mes/",
        validacion_horas_views.validar_mes,
        name="api_validar_mes",
    ),
    # ======================================
    # EDICIÓN Y ELIMINACIÓN
    # ======================================
    path(
        "horas/<int:registro_id>/",
        editar_horas_views.gestionar_registro,
        name="api_gestionar_registro",
    ),
]
