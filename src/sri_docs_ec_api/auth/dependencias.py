"""Dependencias de FastAPI: sesión de BD, cliente autenticado, scopes y límite público.

Dos formas de autenticarse:

- ``Authorization: Bearer <jwt>`` obtenido en ``POST /oauth/token``.
- ``X-API-Key: <client_id>.<client_secret>`` (integraciones sencillas sin flujo OAuth).
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader, OAuth2
from fastapi.security.utils import get_authorization_scheme_param
from sqlalchemy import select
from sqlalchemy.orm import Session

from sri_docs_ec_api.db import Cliente

from .secretos import hash_secreto, verificar_secreto
from .tokens import SCOPES_VALIDOS, ErrorToken, verificar_token

# PBKDF2 con 390 000 iteraciones cuesta ~0,3 s de CPU: con X-API-Key en cada petición sería
# un freno (y un DoS barato). Los aciertos se recuerdan un rato por su huella; los fallos no.
VERIFICADOS_TTL = 300.0
VERIFICADOS_MAX = 2048
_verificados: dict[str, float] = {}
_verificados_lock = threading.Lock()
_hash_ficticio: str | None = None


def _huella(client_id: str, secreto: str, almacenado: str) -> str:
    return hashlib.sha256(f"{client_id}\0{secreto}\0{almacenado}".encode()).hexdigest()


def secreto_correcto(client_id: str, secreto: str, almacenado: str) -> bool:
    """``verificar_secreto`` con caché de aciertos (se invalida sola al rotar el secreto)."""
    huella = _huella(client_id, secreto, almacenado)
    ahora = time.monotonic()
    with _verificados_lock:
        vence = _verificados.get(huella)
        if vence is not None and vence > ahora:
            return True
    if not verificar_secreto(secreto, almacenado):
        return False
    with _verificados_lock:
        if len(_verificados) >= VERIFICADOS_MAX:
            _verificados.clear()
        _verificados[huella] = ahora + VERIFICADOS_TTL
    return True


def olvidar_verificaciones() -> None:
    with _verificados_lock:
        _verificados.clear()


def autenticar_cliente(sesion: Session, client_id: str, secreto: str) -> Cliente | None:
    """Cliente activo cuyo secreto coincide, o ``None``.

    Si el ``client_id`` no existe se verifica igualmente contra un hash ficticio para que
    la respuesta tarde lo mismo: así no se pueden enumerar identificadores por tiempo.
    """
    global _hash_ficticio
    fila = sesion.scalar(select(Cliente).where(Cliente.client_id == client_id))
    if fila is None:
        if _hash_ficticio is None:
            _hash_ficticio = hash_secreto("ficticio")
        verificar_secreto(secreto, _hash_ficticio)
        return None
    if not fila.activo or not secreto_correcto(client_id, secreto, fila.secreto_hash):
        return None
    return fila


DESCRIPCION_SCOPES = {
    "admin": "Administrar emisores, certificados y webhooks",
    "emitir": "Emitir comprobantes y enviarlos por correo",
    "consultar": "Consultar comprobantes y usar las utilidades",
}

esquema_oauth = OAuth2(
    flows={"clientCredentials": {"tokenUrl": "/oauth/token", "scopes": DESCRIPCION_SCOPES}},
    auto_error=False,
)
esquema_api_key = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass
class ClienteAutenticado:
    fila: Cliente
    scopes: set[str]

    @property
    def id(self) -> int:
        return self.fila.id


def obtener_sesion(request: Request) -> Iterator[Session]:
    sesion: Session = request.app.state.sesiones()
    try:
        yield sesion
    finally:
        sesion.close()


def _no_autorizado(detalle: str) -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, detalle, headers={"WWW-Authenticate": "Bearer"}
    )


def cliente_opcional(
    request: Request,
    sesion: Session = Depends(obtener_sesion),
    cabecera_auth: str | None = Depends(esquema_oauth),
    api_key: str | None = Depends(esquema_api_key),
) -> ClienteAutenticado | None:
    """Cliente autenticado o ``None`` si no envió credenciales. Credenciales malas → 401."""
    config = request.app.state.config
    if api_key:
        client_id, _, secreto = api_key.partition(".")
        fila = autenticar_cliente(sesion, client_id, secreto)
        if fila is None:
            raise _no_autorizado("API key inválida.")
        return ClienteAutenticado(fila, fila.conjunto_scopes)
    if cabecera_auth:
        esquema, token = get_authorization_scheme_param(cabecera_auth)
        if esquema.lower() != "bearer" or not token:
            raise _no_autorizado("Use 'Authorization: Bearer <token>'.")
        try:
            client_id, scopes = verificar_token(config.jwt_secret, token)
        except ErrorToken as e:
            raise _no_autorizado(str(e)) from e
        fila = sesion.scalar(select(Cliente).where(Cliente.client_id == client_id))
        if fila is None or not fila.activo:
            raise _no_autorizado("El cliente del token ya no existe o está inactivo.")
        # Un scope retirado al cliente deja de valer aunque el token lo traiga.
        return ClienteAutenticado(fila, scopes & fila.conjunto_scopes)
    return None


def requiere(*scopes: str):
    """Dependencia que exige autenticación y, si se indican, todos los ``scopes``."""
    for s in scopes:
        if s not in SCOPES_VALIDOS:
            raise ValueError(f"Scope desconocido: {s}")

    def dependencia(
        cliente: ClienteAutenticado | None = Depends(cliente_opcional),
    ) -> ClienteAutenticado:
        if cliente is None:
            raise _no_autorizado("Autenticación requerida.")
        faltan = set(scopes) - cliente.scopes
        if faltan:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, f"Faltan permisos: {' '.join(sorted(faltan))}."
            )
        return cliente

    return dependencia


requiere_admin = requiere("admin")
requiere_emitir = requiere("emitir")
requiere_consultar = requiere("consultar")


def limite_publico(
    request: Request, cliente: ClienteAutenticado | None = Depends(cliente_opcional)
) -> ClienteAutenticado | None:
    """Endpoints públicos: sin credenciales se limita por IP; con ellas, por cliente."""
    limitador = request.app.state.limitador
    clave = (
        f"cli:{cliente.id}" if cliente else f"ip:{request.client.host if request.client else '?'}"
    )
    if not limitador.permitir(clave):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Demasiadas peticiones; espere un minuto o autentíquese.",
            headers={"Retry-After": "60"},
        )
    return cliente
