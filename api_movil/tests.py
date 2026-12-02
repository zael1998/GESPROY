"""Pruebas de permisos y persistencia de la validación móvil."""

import json
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from horas.models import CierreMensualHoras, HistorialValidacionHoras, RegistroHoras, Tarea
from proyectos.models import Dedicacion, Proyecto
from usuarios.models import Rol, Usuario


class ApiValidacionHorasTests(TestCase):
    def setUp(self):
        rol_admin, _ = Rol.objects.get_or_create(
            code="ADMIN", defaults={"nombre": "Administrador"},
        )
        rol_inv, _ = Rol.objects.get_or_create(
            code="INVESTIGADOR", defaults={"nombre": "Investigador"},
        )
        self.admin = Usuario.objects.create_user(
            username="admin_api", password="clave", is_staff=True,
        )
        self.admin.roles.add(rol_admin)

        self.usuario_validador = Usuario.objects.create_user(
            username="validador_api", password="clave",
        )
        self.usuario_validador.roles.add(rol_inv)
        self.validador = self.usuario_validador.investigador
        self.validador.puede_validar_horas = True
        self.validador.save(update_fields=["puede_validar_horas"])

        self.usuario_trabajador = Usuario.objects.create_user(
            username="trabajador_api", password="clave",
        )
        self.usuario_trabajador.roles.add(rol_inv)
        self.trabajador = self.usuario_trabajador.investigador

        self.usuario_ajeno = Usuario.objects.create_user(
            username="ajeno_api", password="clave",
        )
        self.usuario_ajeno.roles.add(rol_inv)

        self.proyecto = Proyecto.objects.create(
            nombre="Proyecto API horas", acronimo="APIVAL", estado="PROCESO",
            fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 12, 31),
        )
        tarea = Tarea.objects.create(
            nombre="Investigación", proyecto=self.proyecto,
            fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 12, 31),
            horas_estimadas=Decimal("20.00"),
        )
        Dedicacion.objects.create(
            proyecto=self.proyecto,
            investigador=self.trabajador,
            porcentaje=Decimal("100.00"),
            fecha_inicio=date(2026, 1, 1),
            validador=self.validador,
        )
        self.registro = RegistroHoras.objects.create(
            investigador=self.trabajador,
            tarea=tarea,
            fecha=date(2026, 10, 13),
            horas=Decimal("2.00"),
            descripcion="Validación API",
        )
        self.url_lista = reverse("api_consultar_validacion")
        self.url_registro = reverse("api_validar_registro", args=[self.registro.pk])
        self.url_mes = reverse("api_validar_mes")

    def test_usuario_anonimo_no_consulta(self):
        respuesta = self.client.get(self.url_lista + "?solo_permiso=1")
        self.assertEqual(respuesta.status_code, 401)

    def test_validador_asignado_consulta_solo_sus_registros(self):
        self.client.force_login(self.usuario_validador)
        permiso = self.client.get(self.url_lista + "?solo_permiso=1")
        self.assertEqual(permiso.status_code, 200)
        self.assertTrue(permiso.json()["puede_validar"])
        consulta = self.client.get(self.url_lista)
        self.assertEqual(consulta.status_code, 200)
        self.assertEqual(consulta.json()["numero_total"], 1)
        self.assertEqual(consulta.json()["registros"][0]["id"], self.registro.pk)

    def test_admin_y_no_asignado_no_pueden_validar(self):
        for usuario in (self.admin, self.usuario_ajeno):
            self.client.force_login(usuario)
            permiso = self.client.get(self.url_lista + "?solo_permiso=1")
            self.assertFalse(permiso.json()["puede_validar"])
            self.assertEqual(self.client.get(self.url_lista).status_code, 403)
            self.assertEqual(self.client.post(self.url_registro).status_code, 403)
            self.assertEqual(self.client.post(
                self.url_mes,
                data=json.dumps({"investigador_id": self.trabajador.pk, "anio": 2026, "mes": 10}),
                content_type="application/json",
            ).status_code, 403)
        self.registro.refresh_from_db()
        self.assertFalse(self.registro.validado)

    def test_validador_individual_registra_historial(self):
        self.client.force_login(self.usuario_validador)
        respuesta = self.client.post(self.url_registro)
        self.assertEqual(respuesta.status_code, 200)
        self.registro.refresh_from_db()
        self.assertTrue(self.registro.validado)
        self.assertEqual(self.registro.validado_por, self.usuario_validador)
        self.assertTrue(HistorialValidacionHoras.objects.filter(
            registro=self.registro, accion="VALIDAR", usuario=self.usuario_validador,
        ).exists())
        self.assertEqual(self.client.post(self.url_registro).status_code, 404)

    def test_mes_cierra_y_registra_historial(self):
        self.client.force_login(self.usuario_validador)
        respuesta = self.client.post(
            self.url_mes,
            data=json.dumps({"investigador_id": self.trabajador.pk, "anio": 2026, "mes": 10}),
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 200)
        self.registro.refresh_from_db()
        self.assertTrue(self.registro.validado)
        self.assertTrue(CierreMensualHoras.objects.filter(
            proyecto=self.proyecto, investigador=self.trabajador, anio=2026, mes=10,
        ).exists())
        self.assertTrue(HistorialValidacionHoras.objects.filter(
            registro=self.registro, accion="VALIDAR",
        ).exists())

    def test_datos_invalidos_no_modifican_registros(self):
        self.client.force_login(self.usuario_validador)
        respuesta = self.client.post(
            self.url_mes,
            data=json.dumps({"investigador_id": self.trabajador.pk, "anio": 2026, "mes": 13}),
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 400)
        self.registro.refresh_from_db()
        self.assertFalse(self.registro.validado)
