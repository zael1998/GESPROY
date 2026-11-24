from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from .models import Investigador, Rol, Usuario


@receiver(m2m_changed, sender=Usuario.roles.through)
def sincronizar_perfil_investigador(sender, instance, action, reverse, pk_set, **kwargs):
    if action == "post_add" and pk_set:
        if not reverse:
            if Rol.objects.filter(pk__in=pk_set, code="INVESTIGADOR").exists():
                Investigador.objects.get_or_create(usuario=instance)
        elif instance.code == "INVESTIGADOR":
            for usuario_id in pk_set:
                Investigador.objects.get_or_create(usuario_id=usuario_id)

    elif action == "post_remove" and pk_set:
        if not reverse:
            if Rol.objects.filter(pk__in=pk_set, code="INVESTIGADOR").exists():
                Investigador.objects.filter(usuario=instance).update(
                    puede_validar_horas=False
                )
        elif instance.code == "INVESTIGADOR":
            Investigador.objects.filter(usuario_id__in=pk_set).update(
                puede_validar_horas=False
            )

    elif action == "post_clear":
        if not reverse:
            Investigador.objects.filter(usuario=instance).update(
                puede_validar_horas=False
            )
        elif instance.code == "INVESTIGADOR":
            Investigador.objects.filter(puede_validar_horas=True).exclude(
                usuario__roles__code="INVESTIGADOR"
            ).update(puede_validar_horas=False)