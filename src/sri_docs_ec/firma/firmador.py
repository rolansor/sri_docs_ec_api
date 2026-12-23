"""Firmador XAdES-BES nativo en Python para comprobantes del SRI.

Orden de operaciones (el mismo que sigue el verificador del SRI):

1. Parsear el comprobante (LF, sin BOM, sin espacio entre elementos) y
   comprobar que la raíz tenga ``id="comprobante"``.
2. Eliminar firmas ``ds:Signature`` previas.
3. Calcular el digest del comprobante sin firma (transform enveloped).
4. Construir ``ds:Signature`` completa e insertarla al final del comprobante.
5. Canonicalizar ``etsi:SignedProperties`` dentro del documento y escribir su digest.
6. Canonicalizar ``ds:SignedInfo`` dentro del documento, firmarlo y escribir
   ``ds:SignatureValue``.
7. Serializar con ``<?xml version="1.0" encoding="UTF-8"?>`` y LF.

Los pasos 5 y 6 se hacen con la firma ya insertada porque C14N inclusivo
hereda los namespaces del documento (por ejemplo ``xmlns:xsi`` en la raíz).
"""

from __future__ import annotations

import base64
import copy
import datetime as dt
import hashlib
import os
import secrets
import threading

from lxml import etree

from . import constantes as K
from .canonicalizacion import canonicalizar
from .certificado import CertificadoP12
from .xades import ConstructorXAdES

_BOM = b"\xef\xbb\xbf"


class ErrorFirma(ValueError):
    """XML inválido, sin ``id="comprobante"`` o certificado no utilizable."""


class FirmadorXAdES:
    """Firma documentos con un :class:`CertificadoP12` ya cargado."""

    def __init__(self, certificado: CertificadoP12):
        self.certificado = certificado

    def firmar(self, xml: str | bytes, momento: dt.datetime | None = None) -> bytes:
        """Devuelve el XML firmado en bytes UTF-8 con LF.

        ``momento`` fija ``SigningTime`` (útil para pruebas reproducibles); por
        defecto es la hora actual de Ecuador.
        """
        doc = self._parsear(xml)
        for firma_previa in doc.findall(f".//{{{K.NS_DS}}}Signature"):
            firma_previa.getparent().remove(firma_previa)

        constructor = ConstructorXAdES(self.certificado, f"{secrets.randbelow(900000) + 100000}")
        firma = constructor.signature(self._digest_documento(doc), momento)
        doc.append(firma)

        props = constructor.signed_properties_de(firma)
        constructor.digest_signed_properties_de(firma).text = self._digest_b64(canonicalizar(props))

        signed_info = constructor.signed_info_de(firma)
        constructor.signature_value_de(firma).text = self.certificado.firmar_b64(
            canonicalizar(signed_info)
        )

        cuerpo = etree.tostring(doc, encoding="UTF-8", xml_declaration=False)
        return K.DECLARACION_XML + cuerpo.replace(b"\r\n", b"\n").replace(b"\r", b"\n")

    @staticmethod
    def _parsear(xml: str | bytes) -> etree._Element:
        datos = xml.encode("utf-8") if isinstance(xml, str) else bytes(xml)
        datos = datos.replace(b"\r\n", b"\n").replace(b"\r", b"\n").strip()
        if datos.startswith(_BOM):
            datos = datos[3:]
        if not datos:
            raise ErrorFirma("El documento XML está vacío")
        parser = etree.XMLParser(remove_blank_text=True, resolve_entities=False, no_network=True)
        try:
            doc = etree.fromstring(datos, parser)
        except etree.XMLSyntaxError as e:
            raise ErrorFirma(f"El documento no es un XML válido: {e}") from None
        if doc.get("id") != K.ID_COMPROBANTE:
            raise ErrorFirma(f'La raíz <{doc.tag}> debe tener el atributo id="{K.ID_COMPROBANTE}"')
        return doc

    @staticmethod
    def _digest_b64(datos: bytes) -> str:
        return base64.b64encode(hashlib.new(K.HASHLIB_NOMBRE, datos).digest()).decode("ascii")

    def _digest_documento(self, doc: etree._Element) -> str:
        copia = copy.deepcopy(doc)
        for firma in copia.findall(f".//{{{K.NS_DS}}}Signature"):
            firma.getparent().remove(firma)
        return self._digest_b64(canonicalizar(copia))


# Llave: hash de (huella del .p12, clave). La clave nunca se guarda en claro en el caché.
_cache: dict[str, FirmadorXAdES] = {}
_cache_lock = threading.Lock()


class Firmador:
    """Interfaz principal: carga el certificado una sola vez y firma en ~1 ms.

    ``p12`` puede ser una ruta o los bytes del archivo. Las instancias con el
    mismo certificado y clave comparten el certificado cargado (caché global).

    >>> firmador = Firmador("firma.p12", "clave")
    >>> xml_firmado = firmador.firmar(xml)
    """

    def __init__(self, p12: bytes | str | os.PathLike[str], clave: str | bytes | None):
        clave_texto = clave.decode("utf-8") if isinstance(clave, bytes) else clave
        if isinstance(p12, bytes | bytearray):
            huella = hashlib.sha256(bytes(p12)).hexdigest()
        else:
            ruta = os.fspath(p12)
            try:
                huella = f"{os.path.abspath(ruta)}|{os.path.getmtime(ruta)}"
            except OSError:
                huella = os.path.abspath(ruta)
        llave = hashlib.sha256(f"{huella}\0{clave_texto or ''}".encode()).hexdigest()
        with _cache_lock:
            firmador = _cache.get(llave)
            if firmador is None:
                try:
                    firmador = FirmadorXAdES(CertificadoP12(p12, clave))
                except ValueError as e:
                    raise ErrorFirma(str(e)) from None
                _cache[llave] = firmador
        self._firmador = firmador

    @property
    def certificado(self) -> CertificadoP12:
        return self._firmador.certificado

    def firmar(self, xml: str | bytes, momento: dt.datetime | None = None) -> bytes:
        return self._firmador.firmar(xml, momento)

    @staticmethod
    def limpiar_cache() -> None:
        with _cache_lock:
            _cache.clear()
