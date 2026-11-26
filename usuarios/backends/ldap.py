"""Shared helpers for querying the CESGA corporate LDAP directory.

``_search_uid_dn`` holds the "anonymous bind + search for a uid" logic that
used to live entirely inside ``CesgaLDAPBackend._ldap_bind_valid``
(usuarios/backends/backends.py). It is factored out here so that logic has a single
implementation, reused by:

- ``CesgaLDAPBackend._ldap_bind_valid``, which needs the matched entry's DN
  to rebind with the real password (the actual credential check).
- ``uid_exists_in_ldap`` below, used by the "Verificar en LDAP" button on the
  Personal admin screen (usuarios/views.py::PersonalLdapCheckView) — a purely
  informational, read-only check that never touches a password.
"""

import logging

import ldap3
from django.conf import settings
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import escape_rdn

logger = logging.getLogger(__name__)


class LDAPCheckFailed(ldap3.core.exceptions.LDAPException):
    """El directorio no pudo responder a la pregunta (distinto de responder "no").

    Hereda de ``LDAPException`` a propósito, para que los dos llamantes
    conserven el comportamiento que ya tenían ante un servidor inalcanzable:
    ``uid_exists_in_ldap`` informa de "no se ha podido comprobar" (``None``) y
    ``CesgaLDAPBackend`` deniega el acceso. Lo que cambia es que ahora un fallo
    de operación (permisos insuficientes, base DN inválido, límite de tamaño)
    deja de disfrazarse de "ese usuario no existe".
    """


def _search_uid_dn(username: str) -> str | None:
    """Bind (cuenta de servicio si hay una configurada, si no anónimo) + search
    for ``username``'s ``uid`` entry in LDAP.

    El bind se hace con ``settings.LDAP_BIND_DN``/``LDAP_BIND_PASSWORD`` cuando
    están definidas — es la única forma con la que el LDAP del CESGA concede
    lectura, ver ``mail_fallback_dn`` más abajo — y cae al bind anónimo cuando
    no lo están, que es como funcionaba este módulo antes de tener esas
    credenciales.

    Returns the matching entry's DN, or ``None`` when the directory answered
    normally and no entry matched — y solo en ese caso. Si el directorio no
    llega a responder a la pregunta (servidor inalcanzable, bind rechazado, o
    la propia búsqueda devuelve un error de operación) se propaga una
    ``LDAPException``, porque los dos llamantes necesitan distinguir "no está"
    de "no he podido mirar": uno de ellos le enseña el veredicto a un
    administrador, y decirle "este usuario no existe" cuando en realidad nos
    faltan permisos es peor que no decirle nada.

    The ``finally`` is the whole point of the shape below (revisión final, B3):
    ``unbind()`` used to run only on the happy path, so a failed anonymous bind
    or a search with no matches left the socket open until the garbage
    collector got to it. On a login screen with retries that is a slow but real
    leak, and it is the caller's *error* paths that leak, which are exactly the
    ones a bad afternoon repeats.

    ``try``/``finally`` and not ``with ldap3.Connection(...)``: the context
    manager binds on entry and raises ``LDAPBindError`` if that bind fails,
    which would turn "the directory answered and said no" into "could not
    reach the directory" for the two callers below. The difference matters —
    one of them shows it to an administrator as a verdict.
    """
    server = ldap3.Server(
        settings.LDAP_SERVER_URI, connect_timeout=settings.LDAP_CONNECT_TIMEOUT
    )
    escaped_username = escape_filter_chars(username)
    # settings.LDAP_BIND_DN vacío (o None) hace que ldap3.Connection haga un
    # bind anónimo, igual que antes de tener una cuenta de servicio.
    conn = ldap3.Connection(
        server,
        user=settings.LDAP_BIND_DN or None,
        password=settings.LDAP_BIND_PASSWORD or None,
    )
    try:
        if not conn.bind():
            logger.warning(
                "LDAP: el bind %s contra %s fue rechazado: %s",
                "de la cuenta de servicio" if settings.LDAP_BIND_DN else "anónimo",
                settings.LDAP_SERVER_URI,
                conn.result,
            )
            raise LDAPCheckFailed("bind rechazado")
        # attributes=["uid"] y no []: con la lista vacía ldap3 pide el OID
        # especial "sin atributos" (1.1), y entonces construir conn.entries
        # depende de que la librería sepa montar una entrada cuyo conjunto de
        # atributos es vacío. Pedir un atributo que sabemos que existe (es el
        # mismo por el que filtramos) evita apoyarse en ese detalle interno y
        # además hace legible el log de arriba.
        ok = conn.search(
            settings.LDAP_BASE_DN, f"(uid={escaped_username})", attributes=["uid"]
        )
        logger.warning("%s %s", ok, conn.result.get("result"))
        if not ok and conn.result.get("result") != 0:
            logger.warning(
                "LDAP: la búsqueda de uid=%s bajo %s falló: %s",
                escaped_username,
                settings.LDAP_BASE_DN,
                conn.result,
            )
            raise LDAPCheckFailed("la búsqueda falló")
        if not conn.entries:
            return None
        return conn.entries[0].entry_dn
    finally:
        conn.unbind()


def mail_fallback_dn(username: str) -> str:
    """DN de reserva ``mail=<usuario>@cesga.es,<base>``, copiado del legacy.

    En ``Legacy_gesproy/auth_ldap.php`` esta cadena se asigna a ``$dn`` *antes*
    del bind anónimo, y solo se sobrescribe si la búsqueda encuentra una
    entrada. Parecía código muerto, y no lo es: verificado contra el directorio
    real el 2026-08-20, la búsqueda anónima devuelve cero entradas (``success``,
    pero sin resultados: el LDAP no concede lectura a este cliente), así que el
    valor que sobrevive hasta el ``ldap_bind($ldap, $dn, $pass)`` del legacy es
    justamente este. Es decir, es la vía por la que el legacy autentica hoy.

    Con ``settings.LDAP_BIND_DN`` configurada, ``_search_uid_dn`` ya bindea con
    una cuenta de servicio en vez de anónima y normalmente sí encuentra la
    entrada real, así que este DN de reserva pasa a ser la red de seguridad
    para cuando esa configuración falte o el bind de servicio falle.

    No debilita nada: la contraseña la sigue comprobando el directorio contra
    ese DN. Si el DN no existe, el bind devuelve ``invalidCredentials`` igual
    que con una contraseña incorrecta — comprobado que el servidor no distingue
    entre ambos casos, que es también la razón por la que ``uid_exists_in_ldap``
    no puede apoyarse en este truco para responder sin contraseña.
    """
    return f"mail={escape_rdn(username)}@cesga.es,{settings.LDAP_BASE_DN}"


def uid_exists_in_ldap(username: str) -> bool | None:
    """Whether ``username`` exists as a ``uid`` in the CESGA LDAP directory.

    Returns True/False si el directorio contestó a la pregunta, o ``None`` si
    no llegó a contestarla — sea porque no se le pudo alcanzar (sin VPN, el
    caso más común al desarrollar) o porque respondió denegando la operación.
    Ese segundo caso es hoy el normal contra el LDAP del CESGA, que no concede
    lectura a este cliente: ver ``mail_fallback_dn`` arriba y la decisión de
    diseño "Verificación del usuario contra LDAP" en
    ``docs/superpowers/specs/2026-08-03-personal-tecnicos-gestores-design.md``.

    Nunca devuelve ``False`` por no haber podido mirar: para un administrador,
    "no existe" y "no lo sé" son respuestas distintas.
    """
    try:
        return _search_uid_dn(username) is not None
    except ldap3.core.exceptions.LDAPException:
        return None
