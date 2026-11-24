class RolActivoMiddleware:
    PRIORIDAD_DEFECTO = ["ADMIN", "GERENTE", "ADMINISTRATIVO", "INVESTIGADOR", "VISOR"]

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            roles = list(request.user.roles.all())
            request.roles_usuario = roles

            if roles:
                codigos_validos = {r.code for r in roles}
                codigo_sesion = request.session.get("rol_activo")

                if codigo_sesion in codigos_validos:
                    rol_activo = next(r for r in roles if r.code == codigo_sesion)
                else:
                    rol_activo = next(
                        (r for code in self.PRIORIDAD_DEFECTO for r in roles if r.code == code),
                        roles[0],
                    )
                    request.session["rol_activo"] = rol_activo.code

                request.rol_activo = rol_activo
            else:
                request.rol_activo = None
        else:
            request.roles_usuario = []
            request.rol_activo = None

        return self.get_response(request)