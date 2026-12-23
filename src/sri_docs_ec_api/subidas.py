"""Lectura acotada de lo que suben los clientes (``.p12``, logo, XML).

Starlette no limita el tamaño del cuerpo y ``await archivo.read()`` lo carga entero en
memoria antes de poder medirlo. Aquí se lee por trozos y se corta en cuanto se pasa del
máximo, además de rechazar de entrada un ``Content-Length`` claramente excesivo.
"""

from __future__ import annotations

from fastapi import Request, UploadFile

from .servicios.errores import ErrorServicio

TROZO = 64 * 1024
# El cuerpo multipart es algo mayor que el archivo (cabeceras de las partes).
HOLGURA_MULTIPART = 64 * 1024


def _tamano(octetos: int) -> str:
    if octetos >= 1024 * 1024:
        return f"{octetos // (1024 * 1024)} MB"
    return f"{octetos // 1024} KB"


def _excede(que: str, maximo: int) -> ErrorServicio:
    return ErrorServicio(413, f"{que} supera el máximo de {_tamano(maximo)}.")


def comprobar_content_length(request: Request, maximo: int, que: str) -> None:
    """Rechaza sin leer nada una petición que ya anuncia un cuerpo demasiado grande."""
    declarado = request.headers.get("content-length", "")
    if declarado.isdigit() and int(declarado) > maximo + HOLGURA_MULTIPART:
        raise _excede(que, maximo)


async def leer_archivo(
    archivo: UploadFile, maximo: int, que: str, request: Request | None = None
) -> bytes:
    """Contenido de un ``UploadFile`` de a lo sumo ``maximo`` bytes; si no, 413."""
    if request is not None:
        comprobar_content_length(request, maximo, que)
    partes: list[bytes] = []
    total = 0
    while trozo := await archivo.read(TROZO):
        total += len(trozo)
        if total > maximo:
            raise _excede(que, maximo)
        partes.append(trozo)
    return b"".join(partes)


async def leer_cuerpo(request: Request, maximo: int, que: str) -> bytes:
    """Cuerpo crudo de la petición de a lo sumo ``maximo`` bytes; si no, 413."""
    comprobar_content_length(request, maximo, que)
    partes: list[bytes] = []
    total = 0
    async for trozo in request.stream():
        total += len(trozo)
        if total > maximo:
            raise _excede(que, maximo)
        partes.append(trozo)
    return b"".join(partes)
