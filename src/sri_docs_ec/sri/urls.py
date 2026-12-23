"""URLs de los web services del SRI (recepción y autorización offline).

Son del SRI y estables desde hace años; lo único que cambia es el ambiente.
Las copias locales de los WSDL viven en ``sri/wsdl/<host>__<servicio>.wsdl``
y se usan en lugar de descargarlo en cada proceso (ver :mod:`soap`).
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from sri_docs_ec.catalogos.comprobantes import Ambiente

_BASE = {
    Ambiente.PRUEBAS: "https://celcer.sri.gob.ec/comprobantes-electronicos-ws",
    Ambiente.PRODUCCION: "https://cel.sri.gob.ec/comprobantes-electronicos-ws",
}

SERVICIO_RECEPCION = "RecepcionComprobantesOffline"
SERVICIO_AUTORIZACION = "AutorizacionComprobantesOffline"

CARPETA_WSDL = Path(__file__).resolve().parent / "wsdl"


def wsdl_recepcion(ambiente: Ambiente | str) -> str:
    return f"{_BASE[Ambiente.desde_texto(ambiente)]}/{SERVICIO_RECEPCION}?wsdl"


def wsdl_autorizacion(ambiente: Ambiente | str) -> str:
    return f"{_BASE[Ambiente.desde_texto(ambiente)]}/{SERVICIO_AUTORIZACION}?wsdl"


def wsdl_local(wsdl_url: str) -> Path | None:
    """Copia local del WSDL (``celcer.sri.gob.ec__RecepcionComprobantesOffline.wsdl``) o ``None``."""
    partes = urlparse(wsdl_url)
    servicio = partes.path.rstrip("/").rsplit("/", 1)[-1]
    ruta = CARPETA_WSDL / f"{partes.hostname}__{servicio}.wsdl"
    return ruta if ruta.is_file() else None
