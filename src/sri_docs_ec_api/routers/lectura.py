"""``/v1/lectura``: subir un XML autorizado (propio o de un proveedor) y obtener JSON o RIDE.

Endpoints públicos: sin credenciales se limitan por IP; con ellas, por cliente. Leer el XML y
dibujar el PDF van en otro hilo: mientras tanto la API sigue atendiendo a los demás.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool

from sri_docs_ec.ride import generar_ride
from sri_docs_ec.xml import leer_xml
from sri_docs_ec.xml.leer import ErrorLectura

from ..auth import limite_publico
from ..esquemas import LecturaSalida, a_json
from ..servicios import ErrorServicio
from ..subidas import leer_archivo, leer_cuerpo

router = APIRouter(prefix="/v1/lectura", tags=["lectura (público)"])

MAX_XML = 5 * 1024 * 1024


async def _contenido(request: Request, archivo: UploadFile | None) -> bytes:
    """El XML llega como archivo multipart (``archivo``) o como cuerpo crudo (máx. 5 MB)."""
    if archivo is not None:
        contenido = await leer_archivo(archivo, MAX_XML, "El XML", request)
    else:
        contenido = await leer_cuerpo(request, MAX_XML, "El XML")
    if not contenido or not contenido.strip():
        raise ErrorServicio(
            422, "Envíe el XML como archivo 'archivo' (multipart) o como cuerpo de la petición."
        )
    return contenido


def _leer(contenido: bytes):
    try:
        return leer_xml(contenido)
    except ErrorLectura as e:
        raise ErrorServicio(422, f"No es un comprobante legible: {e}") from e
    except ValueError as e:
        raise ErrorServicio(422, f"El comprobante tiene datos inválidos: {e}") from e


@router.post(
    "/xml",
    response_model=LecturaSalida,
    summary="XML → JSON tipado",
    dependencies=[Depends(limite_publico)],
)
async def leer(request: Request, archivo: UploadFile | None = File(None)) -> LecturaSalida:
    return await run_in_threadpool(_en_limpio, await _contenido(request, archivo))


def _en_limpio(contenido: bytes) -> LecturaSalida:
    doc = _leer(contenido)
    return LecturaSalida(
        tipo=doc.tipo.value,
        tipo_nombre=doc.tipo.nombre,
        version=doc.version,
        firmado=doc.firmado,
        autorizado=doc.autorizado,
        clave_acceso=doc.clave_acceso,
        autorizacion=a_json(doc.autorizacion) if doc.autorizacion else None,
        comprobante=doc.comprobante.model_dump(mode="json"),
        rellenos=doc.rellenos,
    )


@router.post(
    "/xml/pdf",
    summary="XML → RIDE en PDF",
    dependencies=[Depends(limite_publico)],
    responses={200: {"content": {"application/pdf": {}}}},
)
async def ride(request: Request, archivo: UploadFile | None = File(None)) -> Response:
    return await run_in_threadpool(_en_pdf, await _contenido(request, archivo))


def _en_pdf(contenido: bytes) -> Response:
    doc = _leer(contenido)
    nombre = doc.clave_acceso or doc.comprobante.numero
    return Response(
        generar_ride(doc),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{nombre}.pdf"'},
    )
