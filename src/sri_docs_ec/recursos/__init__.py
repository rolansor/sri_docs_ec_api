"""Recursos empaquetados: XSD oficiales del SRI y fuentes TrueType del RIDE.

Los WSDL de los web services viven junto al cliente SOAP (``sri/wsdl/``).
"""

from importlib import resources
from pathlib import Path


def ruta_xsd(nombre: str) -> Path:
    """Ruta a un XSD empaquetado, por ejemplo ``ruta_xsd("factura_2.1.0.xsd")``."""
    return Path(str(resources.files(__name__) / "xsd" / nombre))


def ruta_fuente(nombre: str) -> Path:
    """Ruta a una fuente TrueType empaquetada (``fuentes/``), p. ej. ``LiberationSans-Regular.ttf``."""
    return Path(str(resources.files(__name__) / "fuentes" / nombre))
