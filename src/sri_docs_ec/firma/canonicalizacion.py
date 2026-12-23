"""Canonicalización XML (C14N inclusivo 1.0, sin comentarios).

Debe aplicarse sobre el elemento YA insertado en el documento final: C14N
inclusivo agrega al elemento los namespaces en ámbito heredados de sus
ancestros, así que canonicalizar un elemento "suelto" produce bytes distintos
a los que calcula el verificador del SRI (ERROR 39: FIRMA INVALIDA).
"""

from lxml import etree


def canonicalizar(elemento: etree._Element) -> bytes:
    """C14N inclusivo sin comentarios, con saltos de línea LF."""
    resultado = etree.tostring(elemento, method="c14n", exclusive=False, with_comments=False)
    return resultado.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
