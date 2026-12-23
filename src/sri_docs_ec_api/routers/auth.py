"""``POST /oauth/token``: client credentials -> JWT."""

from __future__ import annotations

import base64

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from sqlalchemy.orm import Session

from ..auth import SCOPES_VALIDOS, autenticar_cliente, emitir_token, obtener_sesion
from ..esquemas import TokenSalida

router = APIRouter(tags=["autenticación"])


def _credenciales_basic(request: Request) -> tuple[str, str] | None:
    cabecera = request.headers.get("authorization", "")
    if not cabecera.lower().startswith("basic "):
        return None
    try:
        usuario, _, clave = base64.b64decode(cabecera[6:]).decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return None
    return usuario, clave


@router.post(
    "/oauth/token",
    response_model=TokenSalida,
    summary="Entrar: obtener la llave temporal (token) con el usuario y la clave de la API",
    description=(
        "Envíe `client_id` y `client_secret` como formulario (o en `Authorization: Basic`). "
        "`scope` opcional limita los permisos del token a un subconjunto de los del cliente."
    ),
)
def token(
    request: Request,
    grant_type: str = Form("client_credentials"),
    client_id: str | None = Form(None),
    client_secret: str | None = Form(None),
    scope: str = Form(""),
    sesion: Session = Depends(obtener_sesion),
) -> TokenSalida:
    if grant_type != "client_credentials":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Solo se admite grant_type=client_credentials."
        )
    if not client_id or not client_secret:
        basic = _credenciales_basic(request)
        if basic is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Faltan client_id y client_secret.")
        client_id, client_secret = basic
    fila = autenticar_cliente(sesion, client_id, client_secret, request)
    if fila is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas.")
    pedidos = set(scope.split()) if scope.strip() else fila.conjunto_scopes
    desconocidos = pedidos - set(SCOPES_VALIDOS)
    if desconocidos:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Scopes desconocidos: {' '.join(sorted(desconocidos))}."
        )
    concedidos = pedidos & fila.conjunto_scopes
    if not concedidos:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "El cliente no tiene ninguno de los scopes pedidos."
        )
    config = request.app.state.config
    jwt, segundos = emitir_token(
        config.jwt_secret, fila.client_id, concedidos, config.token_minutos
    )
    return TokenSalida(access_token=jwt, expires_in=segundos, scope=" ".join(sorted(concedidos)))
