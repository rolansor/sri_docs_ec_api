"""Firma XAdES-BES de comprobantes electrónicos del SRI (100 % Python, sin Java).

Port de `firmador_sri_ec <https://github.com/rolansor/firmador_sri_ec>`_ (MIT),
probado con decenas de miles de comprobantes autorizados.
"""

from .certificado import CertificadoP12, nombre_der_a_rfc2253
from .firmador import ErrorFirma, Firmador, FirmadorXAdES
from .xades import formatear_signing_time

__all__ = [
    "CertificadoP12",
    "ErrorFirma",
    "Firmador",
    "FirmadorXAdES",
    "formatear_signing_time",
    "nombre_der_a_rfc2253",
]
