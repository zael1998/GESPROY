from django.db import migrations


def crear_roles_nuevos(apps, schema_editor):
    Rol = apps.get_model("usuarios", "Rol")
    nuevos = {
        "GERENTE": "Gerente",
        "VISOR": "Visor",
    }
    for code, nombre in nuevos.items():
        Rol.objects.get_or_create(
            code=code,
            defaults={"nombre": nombre},
        )


def eliminar_roles_nuevos(apps, schema_editor):
    Rol = apps.get_model("usuarios", "Rol")
    Rol.objects.filter(code__in=["GERENTE", "VISOR"]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('usuarios', '0006_remove_usuario_rol_usuario_dni'),
    ]

    operations = [
        migrations.RunPython(crear_roles_nuevos, eliminar_roles_nuevos),
    ]
