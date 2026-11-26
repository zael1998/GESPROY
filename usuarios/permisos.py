from functools import wraps
from django.core.exceptions import PermissionDenied


def rol_activo_codigo(request) -> str | None:
    """Devuelve el código del rol activo en la sesión (ej. 'ADMIN', 'INVESTIGADOR')."""
    rol = getattr(request, "rol_activo", None)
    if rol is not None:
        return getattr(rol, "code", None)
    return request.session.get("rol_activo")


def es_rol_activo(request, *codigos: str) -> bool:
    """Comprueba si el rol activo de la sesión está entre los permitidos."""
    if not request.user.is_authenticated or not request.user.is_active:
        return False
    codigo = rol_activo_codigo(request)
    if not codigo or codigo not in codigos:
        return False
    # Verifica además que el usuario realmente posea ese rol en BD
    return request.user.roles.filter(code=codigo).exists()


def rol_activo_requerido(*codigos: str):
    """Bloquea acceso (GET y POST) si el rol activo no está en `codigos`."""
    def decorador(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not es_rol_activo(request, *codigos):
                raise PermissionDenied("Tu rol activo no tiene permiso para acceder a esta sección.")
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorador


def denegar_rol_activo(*codigos: str):
    """Bloquea acceso si el rol activo está en `codigos` (útil para bloquear 'VISOR')."""
    def decorador(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated or not request.user.is_active:
                raise PermissionDenied()
            if rol_activo_codigo(request) in codigos:
                raise PermissionDenied("Esta acción no está permitida para tu rol activo.")
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorador