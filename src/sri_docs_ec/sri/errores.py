"""Traducción de los errores del ciclo SRI a algo que el integrador entienda.

Quien emite necesita saber una cosa: si el problema es del SRI (esperar), de
la configuración (arreglarla) o del comprobante (corregirlo y reenviarlo). El
texto técnico se conserva siempre como ``detalle``.

``clasificar_error(texto)`` devuelve un :class:`ErrorClasificado` con
``categoria`` en: ``clave_en_proceso``, ``en_proceso``, ``sin_respuesta``, ``sri_caido``,
``configuracion``, ``clave_registrada``, ``rechazo``, ``comprobante`` o
``desconocido``. Primero se mira el código del SRI si el texto trae ``[nn]`` (así lo
escribe :func:`describir_mensajes`); si no, se buscan marcas de texto heredadas de los
errores vistos en los sistemas de origen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sri_docs_ec.modelos import MensajeSRI

_REINTENTABLES = ("sri_caido", "en_proceso", "clave_en_proceso", "clave_registrada", "sin_respuesta")  # fmt: skip


@dataclass(frozen=True)
class ErrorClasificado:
    categoria: str
    titulo: str
    ayuda: str
    detalle: str

    @property
    def reintentable(self) -> bool:
        """True cuando no hay nada que corregir: basta reintentar o esperar."""
        return self.categoria in _REINTENTABLES


# Códigos de error y de advertencia del SRI, con la descripción de la ficha técnica (2.34,
# sección 11, pp. 36-39). El SRI siempre envía el texto; esto solo lo enriquece.
CODIGOS_SRI: dict[str, str] = {
    "2": "RUC del emisor se encuentra NO ACTIVO",
    "10": "Establecimiento del emisor se encuentra clausurado",
    "26": "Tamaño máximo superado",
    "27": "Clase no permitido",
    "28": "Acuerdo de medios electrónicos no aceptado",
    "34": "Comprobante no autorizado",
    "35": "Documento inválido",
    "36": "Versión esquema descontinuada",
    "37": "RUC sin autorización de emisión",
    "39": "Firma inválida",
    "40": "Error en el certificado",
    "42": "Certificado revocado",
    "43": "Clave acceso registrada",
    "45": "Secuencial registrado",
    "46": "RUC no existe",
    "47": "Tipo de comprobante no existe",
    "48": "Esquema XSD no existe",
    "49": "Argumentos que envían al WS nulos",
    "50": "Error interno general",
    "52": "Error en diferencias",
    "56": "Establecimiento cerrado",
    "57": "Autorización suspendida",
    "58": "Error en la estructura de clave acceso",
    "59": "Identificación no existe",
    "60": "Ambiente ejecución",
    "62": "Identificación incorrecta",
    "63": "RUC clausurado",
    "64": "Código documento sustento",
    "65": "Fecha de emisión extemporánea",
    "67": "Fecha inválida",
    "68": "Documento sustento",
    "69": "Identificación del receptor",
    "70": "Clave de acceso en procesamiento",
    "80": "Error en la estructura de clave acceso",
    "82": "Error en la fecha de inicio de transporte",
    "92": "Error al validar monto de devolución del IVA",
}

# Categoría por código del SRI: manda sobre cualquier marca de texto. No la tienen las
# advertencias (59, 60, 62 y 68) ni el 80, que rechaza la consulta y no el comprobante.
_RECHAZOS = "2 10 26 27 28 34 35 36 37 39 45 46 47 48 49 52 56 57 58 63 64 65 67 69 82 92"
_CATEGORIA_POR_CODIGO: dict[str, str] = {
    "43": "clave_registrada",
    "70": "clave_en_proceso",
    "50": "sri_caido",  # error inesperado en el servidor del SRI: se reenvía lo mismo
    "40": "configuracion",  # 40 y 42: lo que hay que arreglar es el certificado, no el XML
    "42": "configuracion",
    **dict.fromkeys(_RECHAZOS.split(), "rechazo"),
}
# Los rechazos que no se arreglan corrigiendo el documento (ficha técnica 2.34, sección 11,
# nota 1). En los demás vale la ayuda de su categoría: corregir y reenviar con la misma clave.
_IMPEDIMENTO = (
    "No es un dato del documento: al emisor le falta algo en el SRI (el RUC o el establecimiento "
    "activos, o el permiso para emitir). Resuélvalo allí y vuelva a enviar el mismo comprobante."
)
_AYUDA_POR_CODIGO: dict[str, str] = {
    "45": "El SRI ya tiene otro comprobante con ese número. Emítalo con otro secuencial.",
    **dict.fromkeys("2 10 27 28 37 56 57 63".split(), _IMPEDIMENTO),
}
_PATRON_CODIGO = re.compile(r"\[(\d{1,3})\]")

# Cada categoría: (título, ayuda, marcas en minúsculas). Gana la primera que coincida.
# Las marcas de "sri_caido" van después de las de rechazo y siempre con contexto
# ("http 503", no "503"): una clave de acceso o un importe pueden contener esos dígitos.
_CATEGORIAS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    (
        "configuracion",
        "Falta configurar la firma o el ambiente",
        "Revise el certificado .p12, su clave y el ambiente del emisor.",
        ("se firmó para ambiente", "se firmo para ambiente", "sin firma", "certificado", "clave de firma", "no contiene clave privada"),
    ),
    (
        "clave_en_proceso",
        "Clave de acceso en procesamiento en el SRI",
        "No es un error: el SRI ya tiene el comprobante y aún no lo resuelve. Vuelva a consultar más tarde.",
        ("clave de acceso en procesamiento", "] 70:"),
    ),
    (
        "sin_respuesta",
        "El SRI recibió el comprobante y no respondió en su plazo",
        "Vuelva a enviarlo tal cual, sin cambiar nada: conserva el número y la clave de acceso.",
        ("no respondió en 24 horas",),
    ),
    (
        "en_proceso",
        "El SRI aún no responde la autorización",
        "El comprobante sigue ENVIADO y no se pierde. Vuelva a consultar en unos minutos.",
        ("no concluyente", "aún no registra el comprobante", "aun no registra el comprobante", "en proceso"),
    ),
    (
        "clave_registrada",
        "El SRI ya tiene este comprobante",
        "No es un rechazo: consulte la autorización para traer el resultado.",
        ("clave acceso registrada", "clave de acceso registrada", "] 43:"),
    ),
    (
        "rechazo",
        "El SRI rechazó el comprobante",
        "Corrija el documento y vuelva a enviarlo con el mismo número y la misma clave de acceso.",
        ("devuelta", "devuelto", "no autorizado", "error en el campo", "identificacion del comprador",
         "firma invalida", "firma inválida", "error estructura", "no cumple estructura",
         "estructura del comprobante", "documento invalido", "error en diferencias",
         "secuencial registrado", "fecha de emision extemporanea", "fecha de emisión extemporánea"),
    ),
    (
        "sri_caido",
        "El SRI no está disponible",
        "Es una falla del servicio del SRI. Reintente más tarde: el documento queda pendiente.",
        (
            "error de red sri", "error de transporte sri", "respuesta no válida del sri",
            "respuesta no valida del sri", "el sri redirigió", "el sri redirigio",
            "jbas0", "component is shutting down", "could not open connection", "genericjdbcexception",
            "persistenceexception", "no se pudo cargar wsdl", "connectionpool", "max retries exceeded",
            "readtimeout", "read timed out", "connection refused", "connection reset", "connectionerror",
            "timeout", "sslerror", "certificate_verify_failed", "certificate verify failed",
            "service unavailable", "temporarily unavailable", "name or service not known",
            "bad gateway", "gateway timeout", "http 502", "http 503", "http 504",
            "error 502", "error 503", "error 504",
        ),
    ),
    (
        "comprobante",
        "El comprobante tiene datos incompletos o incoherentes",
        "Corrija los datos y vuelva a generarlo.",
        ("validationerror", "validation error", "sin lineas", "no tiene detalles", "secuencial",
         "punto de emision", "consumidor final", "no cuadra"),
    ),
)  # fmt: skip
_POR_NOMBRE = {categoria[0]: categoria for categoria in _CATEGORIAS}


def clasificar_error(texto: str | Exception | None) -> ErrorClasificado:
    detalle = str(texto or "").strip()
    if not detalle:
        return ErrorClasificado("desconocido", "", "", "")
    for codigo in _PATRON_CODIGO.findall(detalle):
        categoria = _CATEGORIA_POR_CODIGO.get(codigo)
        if categoria:
            _, titulo, ayuda, _ = _POR_NOMBRE[categoria]
            ayuda = _AYUDA_POR_CODIGO.get(codigo, ayuda)
            return ErrorClasificado(categoria, titulo, ayuda, detalle)
    plano = detalle.lower()
    for categoria, titulo, ayuda, marcas in _CATEGORIAS:
        if any(marca in plano for marca in marcas):
            return ErrorClasificado(categoria, titulo, ayuda, detalle)
    return ErrorClasificado(
        "desconocido", "No se pudo procesar el comprobante", "Revise el detalle técnico.", detalle
    )


def describir_mensajes(mensajes: list[MensajeSRI]) -> str:
    """``[39] FIRMA INVALIDA (detalle); [...]`` con el nombre del código cuando se conoce."""
    partes = []
    for m in mensajes:
        nombre = CODIGOS_SRI.get(str(m.identificador).strip())
        texto = str(m)
        if nombre and nombre.upper() not in texto.upper():
            texto = f"{texto} [{nombre}]"
        partes.append(texto)
    return "; ".join(partes)
