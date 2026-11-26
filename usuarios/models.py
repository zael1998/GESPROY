import re
from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import AbstractUser

LETRAS_CONTROL = "TRWAGMYFPDXBNJZSQVHLCKE"
PREFIJOS_NIE = {"X": "0", "Y": "1", "Z": "2"}

def validar_dni(valor:str) -> None:
    if not valor:
        return

    documento = valor.strip().upper().replace("-", "").replace(" ", "")

    if not re.fullmatch(r"([0-9]{8}|[XYZ][0-9]{7})[A-Z]", documento):
        raise ValidationError(
            "El formato no es válido. Debe tener 8 dígitos (o X/Y/Z y 7 dígitos) seguidos de una letra."
        )

    cuerpo, letra = documento[:-1], documento[-1]
    if cuerpo[0] in PREFIJOS_NIE:
        cuerpo = PREFIJOS_NIE[cuerpo[0]] + cuerpo[1:]

    if letra != LETRAS_CONTROL[int(cuerpo) % 23]:
        raise ValidationError("La letra de control del DNI/NIE no es correcta.")

class Rol(models.Model):
    INVESTIGADOR = "INVESTIGADOR"
    ADMINISTRATIVO = "ADMINISTRATIVO"
    ADMIN = "ADMIN"
    GERENTE = "GERENTE"
    VISOR = "VISOR"

    code = models.CharField(max_length=30, unique=True)
    nombre = models.CharField(max_length=60)

    class Meta:
        verbose_name = "Rol"
        verbose_name_plural = "Roles"
    
    def __str__(self):
        return self.nombre

class Usuario(AbstractUser):
    """rol = models.CharField(
        max_length=20,
        choices=[
            ("INVESTIGADOR","Investigador"),
            ("ADMIN","Admin")
        ],
        blank=True,
        default="",
    )"""

    dni = models.CharField(
        max_length=9,
        unique=True,
        null=True,
        blank=True,
        validators=[
            validar_dni
        ],
        verbose_name="DNI/NIE"
    )
    
    roles = models.ManyToManyField(Rol, related_name="usuarios", blank=True)

    """is_ldap = models.BooleanField(
        default=False,
        null=True,
        blank=True,
    )"""

    def tiene_rol(self, codigo: str) -> bool:
        return self.roles.filter(code=codigo).exists()

    def tiene_algun_rol(self, codes: list[str] | tuple[str, ...]) -> bool:
        return self.roles.filter(code__in=codes).exists()

    @property
    def perfil_investigador(self):
        return getattr(self, "investigador", None)

    @property
    def es_admin(self) -> bool:
        return self.tiene_rol("ADMIN")

    @property
    def es_investigador(self) -> bool:
        return self.tiene_rol("INVESTIGADOR")

    @property
    def es_administrativo(self) -> bool:
        return self.tiene_rol("ADMINISTRATIVO")

    @property
    def es_gerente(self) -> bool:
        return self.tiene_rol("GERENTE")

    @property
    def es_visor(self) -> bool:
        return self.tiene_rol("VISOR")



class Investigador(models.Model):
    usuario = models.OneToOneField(
        Usuario,
        on_delete=models.CASCADE,
    )

    # Solo un administrador puede activar este permiso desde Gesproy.
    # Ser validador no otorga acceso global: las asignaciones concretas
    # se almacenan en proyectos.Dedicacion.validador.
    puede_validar_horas = models.BooleanField(
        default=False,
        verbose_name="Puede validar horas",
    )

    class Meta:
        verbose_name = "Investigador"
        verbose_name_plural = "Investigadores"

    def __str__(self):
        return f"{self.usuario.first_name} {self.usuario.last_name}"
