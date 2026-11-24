from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Investigador, Rol, Usuario


@admin.register(Rol)
class RolAdmin(admin.ModelAdmin):
    list_display = ("code", "nombre")
    search_fields = ("code", "nombre")


class InvestigadorInline(admin.StackedInline):
    model = Investigador
    can_delete = False
    extra = 0


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    filter_horizontal = ("roles", "groups", "user_permissions")

    # Añade la sección de roles tanto al editar como al crear un usuario
    fieldsets = UserAdmin.fieldsets + (
        ("Roles", {"fields": ("roles",)}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("Roles", {"fields": ("roles",)}),
    )

    def get_inlines(self, request, obj=None):
        # Muestra la ficha de Investigador dentro del usuario solo cuando ya existe
        if obj and hasattr(obj, "investigador"):
            return [InvestigadorInline]
        return []


@admin.register(Investigador)
class InvestigadorAdmin(admin.ModelAdmin):
    list_display = ("usuario", "puede_validar_horas")
    list_filter = ("puede_validar_horas",)
    search_fields = ("usuario__username", "usuario__first_name", "usuario__last_name")

    def has_delete_permission(self, request, obj=None):
        # Evita borrados accidentales protegidos por RegistroHoras, Dedicacion, Proyecto, etc.
        return False