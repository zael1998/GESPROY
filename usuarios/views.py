from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db.models import Q
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import render, get_object_or_404, redirect
from django.views.decorators.http import require_POST
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib import messages

from .forms import CrearInvestigadorForm
from .permisos import rol_activo_requerido

Usuario = get_user_model()


def es_admin(user):
    return user.is_authenticated and user.is_staff


@login_required
@require_POST
def cambiar_rol_activo(request):
    codigo = request.POST.get("rol_code", "").strip()
    rol = request.user.roles.filter(code=codigo).first()
    if rol:
        request.session["rol_activo"] = rol.code
        messages.info(request, f"Vista cambiada al rol: {rol}.")

    destino = request.POST.get("next", "")
    if destino and url_has_allowed_host_and_scheme(
        destino, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(destino)
    return redirect("mis_proyectos")

@login_required
@rol_activo_requerido("ADMIN")
def gestion_investigadores(request):

    investigadores = Usuario.objects.all()

    # FILTRO POR INVESTIGADOR
    nombre = request.GET.get("investigador", "").strip()

    if nombre:
        investigadores = investigadores.filter(
            Q(first_name__icontains=nombre) |
            Q(last_name__icontains=nombre) |
            Q(username__icontains=nombre)
        )

    # FILTRO POR CORREO
    correo = request.GET.get("correo", "").strip()

    if correo:
        investigadores = investigadores.filter(
            email__icontains=correo
        )

    # FILTRO POR ADMINISTRADOR
    administrador = request.GET.get("administrador", "")

    if administrador == "si":
        investigadores = investigadores.filter(is_staff=True)
    elif administrador == "no":
        investigadores = investigadores.filter(is_staff=False)

    # FILTRO POR ESTADO
    estado = request.GET.get("estado", "")

    if estado == "activo":
        investigadores = investigadores.filter(is_active=True)
    elif estado == "inactivo":
        investigadores = investigadores.filter(is_active=False)

    # ORDEN ALFABÉTICO
    orden = request.GET.get("orden", "asc")

    if orden == "desc":
        investigadores = investigadores.order_by(
            "-last_name", "-first_name", "-username"
        )
    else:
        orden = "asc"
        investigadores = investigadores.order_by(
            "last_name", "first_name", "username"
        )

    # TOTAL DE RESULTADOS
    total_resultados = investigadores.count()

    # RESULTADOS POR PÁGINA
    por_pagina_opciones = [10, 20, 50]

    try:
        por_pagina = int(request.GET.get("por_pagina", 10))
    except (TypeError, ValueError):
        por_pagina = 10

    if por_pagina not in por_pagina_opciones:
        por_pagina = 10

    # PAGINACIÓN
    paginador = Paginator(investigadores, por_pagina)
    pagina = paginador.get_page(request.GET.get("pagina"))

    return render(
        request,
        "usuarios/gestion_investigadores.html",
        {
            "investigadores": pagina.object_list,
            "pagina": pagina,
            "total_resultados": total_resultados,
            "por_pagina": por_pagina,
            "por_pagina_opciones": por_pagina_opciones,
            "orden": orden,
        }
    )


@login_required
@rol_activo_requerido("ADMIN")
def anadir_investigador(request):
    if request.method == "POST":
        formulario = CrearInvestigadorForm(request.POST)
        if formulario.is_valid():
            formulario.save()
            return redirect("gestion_investigadores")
    else:
        formulario = CrearInvestigadorForm()

    return render(
        request,
        "usuarios/anadir_investigador.html",
        {"formulario": formulario},
    )

@login_required
@rol_activo_requerido("ADMIN")
def cambiar_estado_investigador(request, id):
    investigador = get_object_or_404(Usuario, id=id)
    if request.method == "POST":
        investigador.is_active = not investigador.is_active
        investigador.save()

    return redirect("gestion_investigadores")