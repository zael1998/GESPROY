"""Gestión de cuentas de Gesproy.

Niveles efectivos:
- superadministrador técnico: usuario.is_superuser
- administrador funcional: usuario.is_staff, sin is_superuser
- investigador: no es staff ni superuser

El campo Rol de Gesproy se sincroniza siempre en las acciones
administrativas de este módulo. Jamás se toma el rol enviado por POST
como autorización para modificar usuarios privilegiados.
"""

import logging

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm, UserCreationForm
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from proyectos.models import Dedicacion
from .models import Usuario, Rol

logger = logging.getLogger(__name__)

ROLES_FILTRABLES = {"ADMIN", "GERENTE", "ADMINISTRATIVO", "INVESTIGADOR", "VISOR"}


def _exigir_administrador(usuario):
    if not (usuario.is_authenticated and usuario.is_active and
            (usuario.is_staff or usuario.is_superuser)):
        raise PermissionDenied("Solo los administradores pueden gestionar usuarios.")


def _puede_gestionar_objetivo(actor, objetivo):
    """Solo un superadmin modifica administradores; ninguna cuenta técnica aquí."""
    if objetivo.is_superuser:
        return False  # Las cuentas técnicas se gestionan desde /admin/ o consola.
    if actor.is_superuser:
        return True
    return not (objetivo.is_staff or objetivo.es_admin)


def _exigir_gestion_objetivo(actor, objetivo):
    if not _puede_gestionar_objetivo(actor, objetivo):
        raise PermissionDenied("No tienes permiso para administrar esta cuenta.")


def _estilizar_formulario(formulario):
    for campo in formulario.fields.values():
        clases = campo.widget.attrs.get("class", "")
        if isinstance(campo.widget, forms.CheckboxInput):
            campo.widget.attrs["class"] = f"{clases} gu-check".strip()
        else:
            campo.widget.attrs["class"] = f"{clases} gu-input".strip()


class CrearUsuarioForm(UserCreationForm):
    roles = forms.ModelMultipleChoiceField(
        queryset=Rol.objects.all(),
        widget=forms.CheckboxSelectMultiple,
        label="Roles de la cuenta",
        required=True,
    )

    class Meta(UserCreationForm.Meta):
        model = Usuario
        fields = ("username", "dni", "first_name", "last_name", "email")
        labels = {
            "username": "Nombre de usuario",
            "dni" : "DNI/NIE",
            "first_name": "Nombre",
            "last_name": "Apellidos",
            "email": "Correo electrónico",
        }

    def __init__(self, *args, es_superadmin=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = True
        self.fields["last_name"].required = True
        self.fields["roles"].queryset = (
            Rol.objects.all()
            if es_superadmin
            else Rol.objects.exclude(code="ADMIN")
        )
        self.fields["roles"].initial = Rol.objects.filter(code="INVESTIGADOR")
        _estilizar_formulario(self)

    def clean_dni(self):
        dni = self.cleaned_data.get("dni")
        if not dni:
            return None
        return dni.strip().upper().replace("-","").replace(" ","")


class EditarUsuarioForm(forms.ModelForm):
    roles = forms.ModelMultipleChoiceField(
        queryset=Rol.objects.all(),
        widget=forms.CheckboxSelectMultiple,
        label="Roles de la cuenta",
        required=True,
    )

    class Meta:
        model = Usuario
        fields = ( "dni", "first_name", "last_name", "email", "is_active")
        labels = {
            "dni" : "DNI/NIE",
            "first_name": "Nombre",
            "last_name": "Apellidos",
            "email": "Correo electrónico",
            "is_active": "Cuenta activa (puede iniciar sesión)",
        }

    def __init__(self, *args, es_superadmin=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = True
        self.fields["last_name"].required = True
        self.fields["roles"].queryset = (
            Rol.objects.all()
            if es_superadmin
            else Rol.objects.exclude(code="ADMIN")
        )
        if self.instance and self.instance.pk:
            self.fields["roles"].initial = self.instance.roles.all()
        _estilizar_formulario(self)

    def clean_dni(self):
        dni = self.cleaned_data.get("dni")
        if not dni:
            return None
        return dni.strip().upper().replace("-","").replace(" ","")


@login_required
@require_http_methods(["GET"])
def gestion_usuarios(request):
    _exigir_administrador(request.user)

    busqueda = request.GET.get("q", "").strip()[:100]
    tipo = request.GET.get("tipo", "").strip()
    estado = request.GET.get("estado", "").strip()
    orden = request.GET.get("orden", "nombre_asc").strip()

    # Número de registros por página
    opciones_por_pagina = [10, 20, 50, 100]

    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except (TypeError, ValueError):
        por_pagina = 20

    if por_pagina not in opciones_por_pagina:
        por_pagina = 20

    cuentas = Usuario.objects.prefetch_related("roles")

    # Búsqueda
    if busqueda:
        cuentas = cuentas.filter(
            Q(username__icontains=busqueda)
            | Q(first_name__icontains=busqueda)
            | Q(last_name__icontains=busqueda)
            | Q(email__icontains=busqueda)
        )

    # Filtro por tipo de cuenta (superadministrador técnico o rol funcional)
    if tipo == "superadmin":
        cuentas = cuentas.filter(is_superuser=True)
    elif tipo.upper() in ROLES_FILTRABLES:
        cuentas = cuentas.filter(roles__code=tipo.upper()).distinct()

    # Filtro por estado
    if estado == "activa":
        cuentas = cuentas.filter(is_active=True)
    elif estado == "inactiva":
        cuentas = cuentas.filter(is_active=False)

    # Ordenación
    ordenaciones = {
        "nombre_asc": ("last_name", "first_name", "username", "pk"),
        "nombre_desc": ("-last_name", "-first_name", "-username", "-pk"),
        "usuario_asc": ("username", "pk"),
        "usuario_desc": ("-username", "-pk"),
        "tipo_asc": ("-is_superuser", "-is_staff", "username"),
        "tipo_desc": ("is_superuser", "is_staff", "username"),
        "estado_asc": ("is_active", "username"),
        "estado_desc": ("-is_active", "username"),
    }

    if orden not in ordenaciones:
        orden = "nombre_asc"

    cuentas = cuentas.order_by(*ordenaciones[orden])

    # Paginación
    paginador = Paginator(cuentas, por_pagina)
    pagina = paginador.get_page(request.GET.get("page", 1))

    for cuenta in pagina:
        cuenta.puede_administrarse = _puede_gestionar_objetivo(
            request.user, cuenta
        )

    # Parámetros que deben conservarse al cambiar de página
    parametros_paginacion = request.GET.copy()
    parametros_paginacion.pop("page", None)
    parametros_paginacion = parametros_paginacion.urlencode()

    return render(request, "usuarios/gestion_usuarios.html", {
        "pagina": pagina,
        "busqueda": busqueda,
        "tipo": tipo,
        "estado": estado,
        "orden": orden,
        "por_pagina": por_pagina,
        "opciones_por_pagina": opciones_por_pagina,
        "total_resultados": paginador.count,
        "parametros_paginacion": parametros_paginacion,
    })


@login_required
@require_http_methods(["GET", "POST"])
def crear_usuario(request):
    _exigir_administrador(request.user)
    formulario = CrearUsuarioForm(
        request.POST or None,
        es_superadmin=request.user.is_superuser,
    )

    if request.method == "POST" and formulario.is_valid():
        with transaction.atomic():
            usuario = formulario.save(commit=False)
            roles_seleccionados = formulario.cleaned_data["roles"]
            es_admin = roles_seleccionados.filter(code="ADMIN").exists()

            # Seguridad: un admin normal nunca crea otros administradores.
            if es_admin and not request.user.is_superuser:
                raise PermissionDenied("Solo el superadministrador puede nombrar administradores.")

            usuario.is_staff = es_admin
            usuario.is_superuser = False  # Solo se crea una cuenta técnica por consola.
            usuario.is_active = True
            usuario.save()

            # Debe ir después de usuario.save() para que ya tenga pk.
            # Si "INVESTIGADOR" está en roles_seleccionados, la señal crea su perfil solo.
            usuario.roles.set(roles_seleccionados)

        codigos = list(roles_seleccionados.values_list("code", flat=True))
        logger.warning("GESPROY: %s creó la cuenta %s con roles %s", request.user.pk, usuario.pk, codigos)
        messages.success(request, "Cuenta creada correctamente.")
        return redirect("gestion_usuarios")

    return render(request, "usuarios/formulario_usuario.html", {
        "formulario": formulario,
        "es_creacion": True,
        "titulo": "Crear usuario",
    })


@login_required
@require_http_methods(["GET", "POST"])
def editar_usuario(request, usuario_id):
    _exigir_administrador(request.user)
    objetivo = get_object_or_404(Usuario, pk=usuario_id)
    _exigir_gestion_objetivo(request.user, objetivo)

    formulario = EditarUsuarioForm(
        request.POST or None,
        instance=objetivo,
        es_superadmin=request.user.is_superuser,
    )

    if request.method == "POST" and formulario.is_valid():
        roles_seleccionados = formulario.cleaned_data["roles"]
        codigos_nuevos = set(roles_seleccionados.values_list("code", flat=True))
        es_admin = "ADMIN" in codigos_nuevos
        es_investigador = "INVESTIGADOR" in codigos_nuevos

        # Volver a validar la autorización antes de guardar.
        _exigir_gestion_objetivo(request.user, objetivo)
        if es_admin and not request.user.is_superuser:
            raise PermissionDenied("No puedes conceder el rol de administrador.")
        if objetivo.pk == request.user.pk and not formulario.cleaned_data["is_active"]:
            formulario.add_error("is_active", "No puedes desactivar tu propia cuenta.")

        # No dejar asignaciones a un validador que deja de poder validar
        # (por añadir ADMIN, quitar INVESTIGADOR o desactivar la cuenta).
        pierde_capacidad_validar = es_admin or not es_investigador
        desactiva = not formulario.cleaned_data["is_active"]
        if (pierde_capacidad_validar or desactiva) and Dedicacion.objects.filter(
            validador__usuario=objetivo
        ).exists():
            formulario.add_error(
                "roles" if pierde_capacidad_validar else "is_active",
                "Esta persona todavía tiene validaciones asignadas. "
                "Cambia primero el validador de esas dedicaciones.",
            )

        if not formulario.errors:
            with transaction.atomic():
                roles_anteriores = sorted(objetivo.roles.values_list("code", flat=True))
                objetivo = formulario.save(commit=False)
                objetivo.is_staff = es_admin
                objetivo.is_superuser = False
                objetivo.save()

                # La señal crea Investigador si se añade INVESTIGADOR,
                # o desactiva puede_validar_horas si se retira.
                objetivo.roles.set(roles_seleccionados)

                # Si conserva INVESTIGADOR pero añade ADMIN, también deja de poder validar.
                if es_admin and hasattr(objetivo, "investigador") and objetivo.investigador.puede_validar_horas:
                    objetivo.investigador.puede_validar_horas = False
                    objetivo.investigador.save(update_fields=["puede_validar_horas"])

            logger.warning(
                "GESPROY: %s modificó usuario %s, roles %s -> %s, activo=%s",
                request.user.pk, objetivo.pk, roles_anteriores, sorted(codigos_nuevos), objetivo.is_active,
            )
            messages.success(request, "Usuario actualizado correctamente.")
            return redirect("gestion_usuarios")

    return render(request, "usuarios/formulario_usuario.html", {
        "formulario": formulario,
        "es_creacion": False,
        "titulo": "Editar usuario",
        "objetivo": objetivo,
    })


@login_required
@require_http_methods(["GET", "POST"])
def cambiar_clave_usuario(request, usuario_id):
    """Restablece clave de otra cuenta, sin necesidad de conocer la anterior."""
    _exigir_administrador(request.user)
    objetivo = get_object_or_404(Usuario, pk=usuario_id)
    _exigir_gestion_objetivo(request.user, objetivo)

    formulario = SetPasswordForm(objetivo, request.POST or None)
    _estilizar_formulario(formulario)

    if request.method == "POST" and formulario.is_valid():
        _exigir_gestion_objetivo(request.user, objetivo)
        formulario.save()
        logger.warning(
            "GESPROY: %s restableció contraseña de usuario %s",
            request.user.pk, objetivo.pk,
        )
        messages.success(request, "Contraseña restablecida correctamente.")
        return redirect("gestion_usuarios")

    return render(request, "usuarios/cambiar_clave_usuario.html", {
        "formulario": formulario,
        "objetivo": objetivo,
    })