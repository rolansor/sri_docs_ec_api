"""Construcción del correo: asunto y cuerpo por plantilla, XML y PDF adjuntos.

Las plantillas usan ``str.format`` con estos campos: ``{tipo}``, ``{numero}``,
``{empresa}``, ``{ruc}``, ``{receptor}``, ``{fecha}``, ``{total}``,
``{autorizacion}`` y ``{clave_acceso}``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any

from sri_docs_ec.catalogos.comprobantes import TipoComprobante
from sri_docs_ec.modelos import Autorizacion, Comprobante
from sri_docs_ec.ride.base import TITULOS, fmt_fecha, fmt_monto

ASUNTO_DEFECTO = "{tipo} {numero} - {empresa}"
CUERPO_DEFECTO = (
    "Estimado(a) {receptor},\n"
    "\n"
    "Esta es una notificación automática de documentos electrónicos.\n"
    "\n"
    "{tipo} ELECTRÓNICA\n"
    "\n"
    "Fecha de emisión: {fecha}\n"
    "Número: {numero}\n"
    "Autorización: {autorizacion}\n"
    "\n"
    "Adjunto al correo encontrará su comprobante en los formatos PDF y XML.\n"
    "\n"
    "Si tiene alguna inquietud, por favor no dude en contactarse con nosotros.\n"
    "\n"
    "{empresa}\n"
)


@dataclass(frozen=True)
class Plantilla:
    asunto: str = ASUNTO_DEFECTO
    cuerpo: str = CUERPO_DEFECTO

    def renderizar(self, datos: dict[str, str]) -> tuple[str, str]:
        return self.asunto.format(**datos).strip(), self.cuerpo.format(**datos)


PLANTILLA_DEFECTO = Plantilla()


def _receptor(comprobante: Comprobante) -> str:
    receptor = comprobante.receptor
    if receptor is not None:
        return receptor.razon_social
    destinatarios = getattr(comprobante, "destinatarios", None)  # guía de remisión
    return destinatarios[0].razon_social if destinatarios else ""


def datos_plantilla(
    comprobante: Comprobante, autorizacion: Autorizacion | None = None
) -> dict[str, str]:
    """Valores para las plantillas de asunto y cuerpo."""
    total = getattr(comprobante, "importe_total", None)
    clave = comprobante.clave_acceso or ""
    numero_aut = (autorizacion.numero_autorizacion if autorizacion else None) or clave
    return {
        "tipo": TITULOS[type(comprobante).tipo][0],
        "numero": comprobante.numero,
        "empresa": comprobante.emisor.razon_social,
        "ruc": comprobante.emisor.ruc,
        "receptor": _receptor(comprobante),
        "fecha": fmt_fecha(comprobante.fecha_emision),
        "total": fmt_monto(total) if total is not None else "",
        "autorizacion": numero_aut,
        "clave_acceso": clave,
    }


def nombre_base_adjuntos(comprobante: Comprobante) -> str:
    """``{clave}`` si hay clave de acceso; si no, ``factura_001-001-000000001``."""
    if comprobante.clave_acceso:
        return comprobante.clave_acceso
    tipo: TipoComprobante = type(comprobante).tipo
    return f"{tipo.raiz_xml}_{comprobante.numero}"


def _lista(valor: str | Sequence[str] | None) -> list[str]:
    if not valor:
        return []
    if isinstance(valor, str):
        return [valor]
    return [v for v in valor if v]


def construir_mensaje(
    comprobante: Comprobante,
    remitente: str,
    destinatarios: str | Sequence[str],
    xml: bytes | str | None = None,
    pdf: bytes | None = None,
    autorizacion: Autorizacion | None = None,
    plantilla: Plantilla | None = None,
    cc: str | Sequence[str] | None = None,
    bcc: str | Sequence[str] | None = None,
    responder_a: str | None = None,
    datos_extra: dict[str, Any] | None = None,
) -> EmailMessage:
    """Correo listo para un :class:`~sri_docs_ec.correo.transportes.Transporte`.

    ``xml`` y ``pdf`` se adjuntan como ``{clave}.xml`` y ``{clave}.pdf`` si se
    pasan. ``datos_extra`` añade o sobreescribe campos de la plantilla.
    """
    datos = datos_plantilla(comprobante, autorizacion)
    if datos_extra:
        datos.update({k: str(v) for k, v in datos_extra.items()})
    asunto, cuerpo = (plantilla or PLANTILLA_DEFECTO).renderizar(datos)

    mensaje = EmailMessage()
    mensaje["Subject"] = asunto
    mensaje["From"] = remitente
    mensaje["To"] = ", ".join(_lista(destinatarios))
    if cc:
        mensaje["Cc"] = ", ".join(_lista(cc))
    if bcc:
        mensaje["Bcc"] = ", ".join(_lista(bcc))
    if responder_a:
        mensaje["Reply-To"] = responder_a
    mensaje["Date"] = formatdate(localtime=True)
    mensaje["Message-ID"] = make_msgid()
    mensaje.set_content(cuerpo, charset="utf-8")

    base = nombre_base_adjuntos(comprobante)
    if xml:
        contenido = xml.encode("utf-8") if isinstance(xml, str) else xml
        mensaje.add_attachment(
            contenido, maintype="application", subtype="xml", filename=f"{base}.xml"
        )
    if pdf:
        mensaje.add_attachment(pdf, maintype="application", subtype="pdf", filename=f"{base}.pdf")
    return mensaje


def adjuntos(mensaje: EmailMessage) -> list[str]:
    """Nombres de los archivos adjuntos del mensaje, en orden."""
    return [p.get_filename() or "" for p in mensaje.iter_attachments()]
