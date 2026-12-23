"""Certificados PKCS#12 (.p12 / .pfx) para la firma XAdES-BES.

Sobre ``X509IssuerName``: el SRI compara ``ds:X509IssuerName`` con el emisor
real del certificado usando la representación RFC 2253 que genera Java
(``X500Principal.getName()``), que es la del firmador de referencia. Para que
la firma sea aceptada con cualquier entidad certificadora ecuatoriana
(Security Data, BCE, UANATACA, ANF, Datilmedia) ``nombre_der_a_rfc2253``
reproduce ese formato exacto a partir del DER del emisor:

- Atributos con palabra clave RFC 2253 (CN, C, L, ST, O, OU, STREET, DC, UID)
  se emiten como texto escapado.
- Cualquier otro atributo (2.5.4.97 organizationIdentifier de UANATACA,
  2.5.4.5 serialNumber de ANF...) se emite como OID numérico seguido de ``#``
  y el valor DER completo en hexadecimal.

Emitir ``UNDEF=...`` (pyOpenSSL) o ``serialNumber=...`` provoca ERROR 39.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import os
from collections.abc import Iterator

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs12

from .constantes import HASH, HASHLIB_NOMBRE

_PALABRAS_CLAVE_RFC2253 = {
    "2.5.4.3": "CN",
    "2.5.4.6": "C",
    "2.5.4.7": "L",
    "2.5.4.8": "ST",
    "2.5.4.10": "O",
    "2.5.4.11": "OU",
    "2.5.4.9": "STREET",
    "0.9.2342.19200300.100.1.25": "DC",
    "0.9.2342.19200300.100.1.1": "UID",
}

# Tags ASN.1 que Java considera cadenas y emite como texto.
_TAGS_CADENA_ASN1 = (0x0C, 0x13, 0x14, 0x16, 0x1B, 0x1E)
_ESCAPADOS_RFC2253 = ',=+<>#;"\\'
_ASN1_SEQUENCE = 0x30
_ASN1_SET = 0x31
_ASN1_OID = 0x06


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _leer_tlv(data: bytes, pos: int) -> tuple[int, bytes, int, bytes]:
    """Lee un TLV DER que empieza en ``data[pos]``: (tag, contenido, siguiente, tlv completo)."""
    if pos + 2 > len(data):
        raise ValueError("DER truncado")
    tag = data[pos]
    if tag & 0x1F == 0x1F:
        raise ValueError("Tag DER de forma larga no soportado")
    longitud = data[pos + 1]
    cabecera = 2
    if longitud & 0x80:
        n = longitud & 0x7F
        if n == 0 or n > 4:
            raise ValueError("Longitud DER inválida")
        longitud = 0
        for i in range(n):
            longitud = (longitud << 8) | data[pos + 2 + i]
        cabecera = 2 + n
    inicio = pos + cabecera
    fin = inicio + longitud
    if fin > len(data):
        raise ValueError("DER truncado")
    return tag, data[inicio:fin], fin, data[pos:fin]


def _hijos(contenido: bytes) -> Iterator[tuple[int, bytes, bytes]]:
    pos = 0
    while pos < len(contenido):
        tag, valor, pos, tlv = _leer_tlv(contenido, pos)
        yield tag, valor, tlv


def _decodificar_oid(contenido: bytes) -> str:
    if not contenido:
        raise ValueError("OID vacío")
    primero = contenido[0]
    partes = [2, primero - 80] if primero >= 80 else [primero // 40, primero % 40]
    valor = 0
    for byte in contenido[1:]:
        valor = (valor << 7) | (byte & 0x7F)
        if not byte & 0x80:
            partes.append(valor)
            valor = 0
    return ".".join(str(p) for p in partes)


def _escapar_rfc2253(texto: str) -> str:
    chars = []
    for c in texto:
        if c in _ESCAPADOS_RFC2253:
            chars.append("\\" + c)
        elif c == "\x00":
            chars.append("\\00")
        else:
            chars.append(c)
    escapado = "".join(chars)
    inicio = 0
    while inicio < len(escapado) and escapado[inicio] in " \r":
        inicio += 1
    fin = len(escapado) - 1
    while fin >= 0 and escapado[fin] in " \r":
        fin -= 1
    return "".join(("\\" + c) if (i < inicio or i > fin) else c for i, c in enumerate(escapado))


def _formatear_ava(oid: str, tag_valor: int, contenido: bytes, tlv: bytes) -> str:
    clave = _PALABRAS_CLAVE_RFC2253.get(oid)
    if clave is None or tag_valor not in _TAGS_CADENA_ASN1:
        return f"{clave or oid}=#{binascii.hexlify(tlv).decode('ascii')}"
    return f"{clave}={_escapar_rfc2253(contenido.decode('utf-8', 'replace'))}"


def nombre_der_a_rfc2253(nombre_der: bytes) -> str:
    """DER de un X.501 Name -> cadena RFC 2253 tal como la genera Java (RDN en orden inverso)."""
    data = bytes(nombre_der)
    tag, contenido, fin, _ = _leer_tlv(data, 0)
    if tag != _ASN1_SEQUENCE or fin != len(data):
        raise ValueError("El DER no es un Name válido")
    rdns = []
    for tag_rdn, contenido_rdn, _ in _hijos(contenido):
        if tag_rdn != _ASN1_SET:
            raise ValueError("RDN inválido en el Name")
        avas = []
        for tag_ava, contenido_ava, _ in _hijos(contenido_rdn):
            if tag_ava != _ASN1_SEQUENCE:
                raise ValueError("AttributeTypeAndValue inválido")
            tag_oid, contenido_oid, pos, _ = _leer_tlv(contenido_ava, 0)
            if tag_oid != _ASN1_OID:
                raise ValueError("Se esperaba un OID en el AttributeTypeAndValue")
            tag_valor, contenido_valor, pos, tlv_valor = _leer_tlv(contenido_ava, pos)
            avas.append(
                _formatear_ava(
                    _decodificar_oid(contenido_oid), tag_valor, contenido_valor, tlv_valor
                )
            )
        rdns.append("+".join(avas))
    return ",".join(reversed(rdns))


class CertificadoP12:
    """Certificado y clave privada cargados desde un PKCS#12 (ruta o bytes)."""

    def __init__(self, p12: bytes | str | os.PathLike[str], clave: str | bytes | None):
        if isinstance(p12, bytes | bytearray):
            datos = bytes(p12)
            self.origen = "<bytes>"
        else:
            self.origen = str(p12)
            try:
                with open(p12, "rb") as f:
                    datos = f.read()
            except OSError as e:
                raise ValueError(f"No se pudo leer el certificado {self.origen}: {e}") from None

        clave_bytes = clave.encode("utf-8") if isinstance(clave, str) else clave
        candidatas: list[bytes | None] = [clave_bytes] if clave_bytes else [b"", None]
        ultimo_error: Exception | None = None
        cargado = None
        for candidata in candidatas:
            try:
                cargado = pkcs12.load_key_and_certificates(datos, candidata)
                break
            except Exception as e:  # noqa: BLE001 - ValueError/TypeError según versión
                ultimo_error = e
        if cargado is None:
            raise ValueError(f"No se pudo abrir el certificado {self.origen}: {ultimo_error}")

        clave_privada, certificado, adicionales = cargado
        if clave_privada is None:
            raise ValueError(f"El certificado {self.origen} no contiene clave privada")
        if certificado is None:
            certificado = self._certificado_de_la_clave(clave_privada, adicionales or [])
        if certificado is None:
            raise ValueError(f"El archivo {self.origen} no contiene un certificado")
        if not isinstance(clave_privada, rsa.RSAPrivateKey):
            raise ValueError(
                f"El SRI exige certificados RSA; la clave de {self.origen} es {type(clave_privada).__name__}"
            )

        self.clave_privada = clave_privada
        self.certificado = certificado
        self.der = certificado.public_bytes(serialization.Encoding.DER)
        self._numeros = certificado.public_key().public_numbers()
        self._emisor_rfc2253: str | None = None

    @staticmethod
    def _certificado_de_la_clave(clave_privada, certificados):
        numeros = clave_privada.public_key().public_numbers()
        for cert in certificados:
            try:
                if cert.public_key().public_numbers() == numeros:
                    return cert
            except Exception:  # noqa: BLE001
                continue
        return None

    # -- datos para la firma -------------------------------------------------

    @property
    def certificado_b64(self) -> str:
        return _b64(self.der)

    @property
    def digest_certificado_b64(self) -> str:
        return _b64(hashlib.new(HASHLIB_NOMBRE, self.der).digest())

    @property
    def emisor_rfc2253(self) -> str:
        if self._emisor_rfc2253 is None:
            self._emisor_rfc2253 = nombre_der_a_rfc2253(self.certificado.issuer.public_bytes())
        return self._emisor_rfc2253

    @property
    def serial(self) -> int:
        return self.certificado.serial_number

    @property
    def modulo_b64(self) -> str:
        return _b64(self._entero_a_bytes(self._numeros.n))

    @property
    def exponente_b64(self) -> str:
        return _b64(self._entero_a_bytes(self._numeros.e))

    @staticmethod
    def _entero_a_bytes(valor: int) -> bytes:
        longitud = max(1, (valor.bit_length() + 7) // 8)
        return valor.to_bytes(longitud, "big")

    def firmar(self, datos: bytes) -> bytes:
        """RSA PKCS#1 v1.5 con el hash que exige el SRI."""
        return self.clave_privada.sign(datos, padding.PKCS1v15(), HASH())

    def firmar_b64(self, datos: bytes) -> str:
        return _b64(self.firmar(datos))

    # -- información útil para el integrador ---------------------------------

    @property
    def vigencia(self) -> tuple[dt.datetime, dt.datetime]:
        """(no antes, no después) en UTC con zona horaria."""
        cert = self.certificado
        return cert.not_valid_before_utc, cert.not_valid_after_utc

    def vigente(self, momento: dt.datetime | None = None) -> bool:
        momento = momento or dt.datetime.now(dt.UTC)
        if momento.tzinfo is None:
            momento = momento.replace(tzinfo=dt.UTC)
        inicio, fin = self.vigencia
        return inicio <= momento <= fin

    @property
    def dias_para_vencer(self) -> int:
        return (self.vigencia[1] - dt.datetime.now(dt.UTC)).days

    @property
    def titular_nombre(self) -> str | None:
        """CN del titular (nombre de la persona o empresa), si existe."""
        atributos = self.certificado.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
        return str(atributos[0].value) if atributos else None

    def resumen(self) -> dict[str, object]:
        inicio, fin = self.vigencia
        return {
            "titular": self.titular_nombre,
            "emisor": self.emisor_rfc2253,
            "serial": self.serial,
            "valido_desde": inicio.isoformat(),
            "valido_hasta": fin.isoformat(),
            "vigente": self.vigente(),
            "dias_para_vencer": self.dias_para_vencer,
        }
