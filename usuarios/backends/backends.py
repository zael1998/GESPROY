"""LDAP authentication backend for the CESGA corporate directory.

Real credential validation always happens against the external LDAP shared
with other internal CESGA apps, never against a locally stored password —
see the "Autenticación" amendment (2026-07-31) in
``docs/superpowers/specs/2026-07-23-fase1-cimientos-design.md``. Connection
details (host, base DN, anonymous-bind-then-search-then-rebind pattern) come
from the legacy app's ``Legacy_gesproy/auth_ldap.php`` and ``config.php``.

Uses ``ldap3`` rather than ``django-auth-ldap``/``python-ldap``: the latter
requires compiling a C extension against OpenLDAP, which fails on Windows
without Visual C++ Build Tools; ``ldap3`` is pure Python and needs no
compiler on either Windows or the Linux production server.
"""

import logging
import ldap3
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

logger = logging.getLogger(__name__)

from .ldap import _search_uid_dn, mail_fallback_dn


class CesgaLDAPBackend(ModelBackend):
    """Authenticates against the CESGA LDAP; never creates local users.

    The CESGA LDAP directory covers every employee, but Gesproy's user base
    is only those who participate in projects, so a successful LDAP bind for
    a username with no matching local ``User`` must still fail — accounts
    are always provisioned locally by an administrator first.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None

        UserModel = get_user_model()
        try:
            user = UserModel._default_manager.get_by_natural_key(username)
        except UserModel.DoesNotExist:
            return None

        if not self.user_can_authenticate(user):
            return None

        if self._ldap_bind_valid(username, password):
            logger.warning("LOGIN LDAP OK: usuario '%s' autenticado con CESGA LDAP", username)
            return user
        return None

    def _ldap_bind_valid(self, username, password):
        if not settings.LDAP_SERVER_URI:
            return False
        
        server = ldap3.Server(
            settings.LDAP_SERVER_URI, connect_timeout=settings.LDAP_CONNECT_TIMEOUT
        )
        try:
            user_dn = _search_uid_dn(username)
            if user_dn is None:
                # El LDAP del CESGA no concede lectura anónima a este cliente,
                # así que la búsqueda no devuelve entrada ni para usuarios que
                # sí existen. El legacy tiene exactamente el mismo problema y
                # lo resuelve cayendo a un DN construido a mano; sin esto,
                # nadie podría entrar desde fuera de la red interna aunque su
                # contraseña fuese correcta. Ver mail_fallback_dn().
                user_dn = mail_fallback_dn(username)

            auth_conn = ldap3.Connection(server, user=user_dn, password=password)
            try:
                return auth_conn.bind()
            finally:
                # Se cierra pase lo que pase (revisión final, B3): esta
                # conexión no se cerraba nunca, ni siquiera al autenticar
                # bien, y cada intento de acceso dejaba un socket abierto
                # esperando al recolector de basura.
                auth_conn.unbind()
        except ldap3.core.exceptions.LDAPException:
            return False
