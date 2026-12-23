"""``GET /health``: estado del servicio, base de datos y (opcional) conectividad con el SRI."""

from __future__ import annotations

import urllib.error
import urllib.request

from fastapi import APIRouter, Query, Request
from sqlalchemy import text

from sri_docs_ec.catalogos import Ambiente
from sri_docs_ec.sri.urls import wsdl_recepcion

from .. import __version__
from ..esquemas import SaludSalida

router = APIRouter(tags=["salud"])


def _sri_alcanzable(ambiente: Ambiente, timeout: float = 5.0) -> dict:
    url = wsdl_recepcion(ambiente)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
            return {"url": url, "alcanzable": True, "http": r.status}
    except urllib.error.HTTPError as e:
        return {"url": url, "alcanzable": True, "http": e.code}
    except Exception as e:  # noqa: BLE001
        return {"url": url, "alcanzable": False, "error": f"{type(e).__name__}: {e}"}


@router.get(
    "/health",
    response_model=SaludSalida,
    summary="¿Está funcionando el servicio?",
    description=(
        "Comprueba la base de datos. Con `?sri=true` también intenta alcanzar los web "
        "services del SRI de ambos ambientes (tarda hasta 5 s por ambiente)."
    ),
)
def salud(
    request: Request,
    sri: bool = Query(
        False, description="Comprobar también que los web services del SRI responden"
    ),
) -> SaludSalida:
    try:
        with request.app.state.engine.connect() as conexion:
            conexion.execute(text("SELECT 1"))
        bd = "ok"
    except Exception as e:  # noqa: BLE001
        bd = f"error: {type(e).__name__}"
    salida = SaludSalida(
        estado="ok" if bd == "ok" else "degradado", version=__version__, base_datos=bd
    )
    if sri:
        salida.sri = {a.nombre.lower(): _sri_alcanzable(a) for a in Ambiente}
    return salida
