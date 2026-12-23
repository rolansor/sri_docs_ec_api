"""Constantes de la firma XAdES-BES que exige el SRI (ficha técnica, firma electrónica).

- Estándar XAdES-BES, esquema 1.3.2, firma ENVELOPED.
- Algoritmo RSA-SHA1 con digest SHA-1 (es lo que valida el SRI a 2026; si el
  SRI pasa a SHA-256 hay que cambiar juntas ``ALG_FIRMA``, ``ALG_DIGEST``, ``HASH``
  y ``HASHLIB_NOMBRE``, que es la que usan los digests del documento).
- Canonicalización inclusiva C14N 1.0 sin comentarios.
"""

from cryptography.hazmat.primitives import hashes

NS_DS = "http://www.w3.org/2000/09/xmldsig#"
NS_ETSI = "http://uri.etsi.org/01903/v1.3.2#"

ALG_C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
ALG_FIRMA = "http://www.w3.org/2000/09/xmldsig#rsa-sha1"
ALG_DIGEST = "http://www.w3.org/2000/09/xmldsig#sha1"
ALG_ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"
HASH = hashes.SHA1  # noqa: S303 - exigido por el SRI
HASHLIB_NOMBRE = "sha1"

TIPO_SIGNED_PROPERTIES = "http://uri.etsi.org/01903#SignedProperties"

# Atributo ``id`` que debe tener la raíz del comprobante (lo referencia la firma).
ID_COMPROBANTE = "comprobante"

DESCRIPCION_OBJETO = "contenido comprobante"
MIME_XML = "text/xml"

# Plantillas de Id, como en los ejemplos oficiales del SRI; ``{0}`` es un número
# aleatorio de 6 dígitos común a toda la firma.
ID_SIGNATURE = "Signature{0}"
ID_SIGNED_INFO = "Signature-SignedInfo{0}"
ID_SIGNED_PROPERTIES = "Signature{0}-SignedProperties{0}"
ID_REF_SIGNED_PROPERTIES = "SignedPropertiesID{0}"
ID_REF_DOCUMENTO = "Reference-ID-{0}"
ID_SIGNATURE_VALUE = "SignatureValue{0}"
ID_KEY_INFO = "Certificate{0}"
ID_OBJECT = "Signature{0}-Object{0}"

DECLARACION_XML = b'<?xml version="1.0" encoding="UTF-8"?>\n'
