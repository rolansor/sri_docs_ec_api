"""Construcción de la estructura ``ds:Signature`` XAdES-BES que exige el SRI.

::

    ds:Signature
    ├── ds:SignedInfo (CanonicalizationMethod, SignatureMethod, 2 References)
    ├── ds:SignatureValue
    ├── ds:KeyInfo (X509Certificate, RSAKeyValue)
    └── ds:Object
        └── etsi:QualifyingProperties
            └── etsi:SignedProperties (SigningTime, SigningCertificate, DataObjectFormat)

Los valores que dependen de la canonicalización (DigestValue de SignedProperties
y SignatureValue) se rellenan después, con la firma ya insertada en el documento.
"""

from __future__ import annotations

import datetime as dt

from lxml import etree

from . import constantes as K
from .certificado import CertificadoP12

# Ecuador continental: UTC-5 todo el año, sin horario de verano.
ZONA_ECUADOR = dt.timezone(dt.timedelta(hours=-5))


def ahora_ecuador() -> dt.datetime:
    return dt.datetime.now(ZONA_ECUADOR)


def formatear_signing_time(momento: dt.datetime | None = None) -> str:
    """``2026-03-04T15:06:07-05:00``. Un datetime naive se asume en hora de Ecuador."""
    if momento is None:
        momento = ahora_ecuador()
    elif momento.tzinfo is None:
        momento = momento.replace(tzinfo=ZONA_ECUADOR)
    else:
        momento = momento.astimezone(ZONA_ECUADOR)
    return momento.strftime("%Y-%m-%dT%H:%M:%S") + "-05:00"


def _ds(tag: str) -> str:
    return f"{{{K.NS_DS}}}{tag}"


def _etsi(tag: str) -> str:
    return f"{{{K.NS_ETSI}}}{tag}"


class ConstructorXAdES:
    def __init__(self, certificado: CertificadoP12, numero: str):
        self.cert = certificado
        self.numero = numero

    def _id(self, plantilla: str) -> str:
        return plantilla.format(self.numero)

    @property
    def id_signature(self) -> str:
        return self._id(K.ID_SIGNATURE)

    @property
    def id_signed_properties(self) -> str:
        return self._id(K.ID_SIGNED_PROPERTIES)

    @property
    def id_ref_documento(self) -> str:
        return self._id(K.ID_REF_DOCUMENTO)

    def signed_properties(self, momento: dt.datetime | None) -> etree._Element:
        props = etree.Element(
            _etsi("SignedProperties"),
            attrib={"Id": self.id_signed_properties},
            nsmap={"etsi": K.NS_ETSI, "ds": K.NS_DS},
        )
        ssp = etree.SubElement(props, _etsi("SignedSignatureProperties"))
        etree.SubElement(ssp, _etsi("SigningTime")).text = formatear_signing_time(momento)
        cert = etree.SubElement(etree.SubElement(ssp, _etsi("SigningCertificate")), _etsi("Cert"))
        digest = etree.SubElement(cert, _etsi("CertDigest"))
        etree.SubElement(digest, _ds("DigestMethod"), attrib={"Algorithm": K.ALG_DIGEST})
        etree.SubElement(digest, _ds("DigestValue")).text = self.cert.digest_certificado_b64
        serial = etree.SubElement(cert, _etsi("IssuerSerial"))
        etree.SubElement(serial, _ds("X509IssuerName")).text = self.cert.emisor_rfc2253
        etree.SubElement(serial, _ds("X509SerialNumber")).text = str(self.cert.serial)

        sdop = etree.SubElement(props, _etsi("SignedDataObjectProperties"))
        formato = etree.SubElement(
            sdop, _etsi("DataObjectFormat"), attrib={"ObjectReference": "#" + self.id_ref_documento}
        )
        etree.SubElement(formato, _etsi("Description")).text = K.DESCRIPCION_OBJETO
        etree.SubElement(formato, _etsi("MimeType")).text = K.MIME_XML
        return props

    def key_info(self) -> etree._Element:
        ki = etree.Element(
            _ds("KeyInfo"), attrib={"Id": self._id(K.ID_KEY_INFO)}, nsmap={"ds": K.NS_DS}
        )
        x509 = etree.SubElement(ki, _ds("X509Data"))
        etree.SubElement(x509, _ds("X509Certificate")).text = self.cert.certificado_b64
        rsa = etree.SubElement(etree.SubElement(ki, _ds("KeyValue")), _ds("RSAKeyValue"))
        etree.SubElement(rsa, _ds("Modulus")).text = self.cert.modulo_b64
        etree.SubElement(rsa, _ds("Exponent")).text = self.cert.exponente_b64
        return ki

    def signed_info(self, digest_documento_b64: str) -> etree._Element:
        """El ``Id`` se asigna aquí, antes de canonicalizar: forma parte de los bytes firmados."""
        si = etree.Element(
            _ds("SignedInfo"), attrib={"Id": self._id(K.ID_SIGNED_INFO)}, nsmap={"ds": K.NS_DS}
        )
        etree.SubElement(si, _ds("CanonicalizationMethod"), attrib={"Algorithm": K.ALG_C14N})
        etree.SubElement(si, _ds("SignatureMethod"), attrib={"Algorithm": K.ALG_FIRMA})

        ref_props = etree.SubElement(
            si,
            _ds("Reference"),
            attrib={
                "Id": self._id(K.ID_REF_SIGNED_PROPERTIES),
                "Type": K.TIPO_SIGNED_PROPERTIES,
                "URI": "#" + self.id_signed_properties,
            },
        )
        etree.SubElement(ref_props, _ds("DigestMethod"), attrib={"Algorithm": K.ALG_DIGEST})
        etree.SubElement(ref_props, _ds("DigestValue")).text = ""

        ref_doc = etree.SubElement(
            si,
            _ds("Reference"),
            attrib={"Id": self.id_ref_documento, "URI": "#" + K.ID_COMPROBANTE},
        )
        transforms = etree.SubElement(ref_doc, _ds("Transforms"))
        etree.SubElement(transforms, _ds("Transform"), attrib={"Algorithm": K.ALG_ENVELOPED})
        etree.SubElement(ref_doc, _ds("DigestMethod"), attrib={"Algorithm": K.ALG_DIGEST})
        etree.SubElement(ref_doc, _ds("DigestValue")).text = digest_documento_b64
        return si

    def signature(
        self, digest_documento_b64: str, momento: dt.datetime | None = None
    ) -> etree._Element:
        """``ds:Signature`` completa con DigestValue de SignedProperties y SignatureValue vacíos."""
        firma = etree.Element(
            _ds("Signature"),
            attrib={"Id": self.id_signature},
            nsmap={"ds": K.NS_DS, "etsi": K.NS_ETSI},
        )
        firma.append(self.signed_info(digest_documento_b64))
        sv = etree.SubElement(
            firma, _ds("SignatureValue"), attrib={"Id": self._id(K.ID_SIGNATURE_VALUE)}
        )
        sv.text = ""
        firma.append(self.key_info())
        obj = etree.SubElement(firma, _ds("Object"), attrib={"Id": self._id(K.ID_OBJECT)})
        qp = etree.SubElement(
            obj,
            _etsi("QualifyingProperties"),
            attrib={"Target": "#" + self.id_signature},
            nsmap={"etsi": K.NS_ETSI},
        )
        qp.append(self.signed_properties(momento))
        return firma

    # -- accesores sobre una firma construida ---------------------------------

    @staticmethod
    def signed_info_de(firma: etree._Element) -> etree._Element:
        return firma.find(_ds("SignedInfo"))

    @staticmethod
    def signature_value_de(firma: etree._Element) -> etree._Element:
        return firma.find(_ds("SignatureValue"))

    @staticmethod
    def signed_properties_de(firma: etree._Element) -> etree._Element:
        return firma.find(".//" + _etsi("SignedProperties"))

    @staticmethod
    def digest_signed_properties_de(firma: etree._Element) -> etree._Element:
        for ref in firma.find(_ds("SignedInfo")).findall(_ds("Reference")):
            if ref.get("Type") == K.TIPO_SIGNED_PROPERTIES:
                return ref.find(_ds("DigestValue"))
        raise ValueError("La firma no tiene Reference a SignedProperties")
