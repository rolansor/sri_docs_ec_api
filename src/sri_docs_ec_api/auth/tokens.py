"""JWT (HS256) para OAuth2 client credentials."""

from __future__ import annotations

import datetime as dt

import jwt

ALGORITMO = "HS256"
SCOPES_VALIDOS = ("admin", "emitir", "consultar")


class ErrorToken(ValueError):
    pass


def emitir_token(secreto: str, client_id: str, scopes: set[str], minutos: int) -> tuple[str, int]:
    """Devuelve ``(token, segundos_de_vigencia)``."""
    ahora = dt.datetime.now(dt.UTC)
    carga = {
        "sub": client_id,
        "scope": " ".join(sorted(scopes)),
        "iat": int(ahora.timestamp()),
        "exp": int((ahora + dt.timedelta(minutes=minutos)).timestamp()),
    }
    return jwt.encode(carga, secreto, algorithm=ALGORITMO), minutos * 60


def verificar_token(secreto: str, token: str) -> tuple[str, set[str]]:
    """``(client_id, scopes)`` o :class:`ErrorToken`."""
    try:
        carga = jwt.decode(token, secreto, algorithms=[ALGORITMO])
    except jwt.ExpiredSignatureError as e:
        raise ErrorToken("El token expiró.") from e
    except jwt.PyJWTError as e:
        raise ErrorToken("Token inválido.") from e
    return str(carga.get("sub", "")), set(str(carga.get("scope", "")).split())
