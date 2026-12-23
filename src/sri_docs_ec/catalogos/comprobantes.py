"""Tipos de comprobante, versiones de esquema y ambientes (tablas 2, 3 y 4 de la ficha SRI)."""

from __future__ import annotations

from enum import StrEnum


class TipoComprobante(StrEnum):
    """Código ``codDoc`` de la tabla 3. No existe el 02 electrónico (nota de venta)."""

    FACTURA = "01"
    LIQUIDACION_COMPRA = "03"
    NOTA_CREDITO = "04"
    NOTA_DEBITO = "05"
    GUIA_REMISION = "06"
    RETENCION = "07"

    @property
    def nombre(self) -> str:
        return NOMBRES_COMPROBANTE[self]

    @property
    def raiz_xml(self) -> str:
        return RAIZ_XML[self]

    @property
    def version_vigente(self) -> str:
        return VERSION_VIGENTE[self]

    @classmethod
    def desde_raiz(cls, raiz: str) -> TipoComprobante:
        """Tipo a partir del nombre del elemento raíz del XML."""
        for tipo, nombre in RAIZ_XML.items():
            if nombre == raiz:
                return tipo
        raise ValueError(f"Raíz XML desconocida: {raiz!r}")


NOMBRES_COMPROBANTE: dict[TipoComprobante, str] = {
    TipoComprobante.FACTURA: "Factura",
    TipoComprobante.LIQUIDACION_COMPRA: "Liquidación de compra de bienes y prestación de servicios",
    TipoComprobante.NOTA_CREDITO: "Nota de crédito",
    TipoComprobante.NOTA_DEBITO: "Nota de débito",
    TipoComprobante.GUIA_REMISION: "Guía de remisión",
    TipoComprobante.RETENCION: "Comprobante de retención",
}

RAIZ_XML: dict[TipoComprobante, str] = {
    TipoComprobante.FACTURA: "factura",
    TipoComprobante.LIQUIDACION_COMPRA: "liquidacionCompra",
    TipoComprobante.NOTA_CREDITO: "notaCredito",
    TipoComprobante.NOTA_DEBITO: "notaDebito",
    TipoComprobante.GUIA_REMISION: "guiaRemision",
    TipoComprobante.RETENCION: "comprobanteRetencion",
}

ETIQUETA_INFO: dict[TipoComprobante, str] = {
    TipoComprobante.FACTURA: "infoFactura",
    TipoComprobante.LIQUIDACION_COMPRA: "infoLiquidacionCompra",
    TipoComprobante.NOTA_CREDITO: "infoNotaCredito",
    TipoComprobante.NOTA_DEBITO: "infoNotaDebito",
    TipoComprobante.GUIA_REMISION: "infoGuiaRemision",
    TipoComprobante.RETENCION: "infoCompRetencion",
}

# Versión de esquema con la que se EMITE cada comprobante (ficha 2.34, julio 2026).
VERSION_VIGENTE: dict[TipoComprobante, str] = {
    TipoComprobante.FACTURA: "2.1.0",
    TipoComprobante.LIQUIDACION_COMPRA: "1.1.0",
    TipoComprobante.NOTA_CREDITO: "1.1.0",
    TipoComprobante.NOTA_DEBITO: "1.0.0",
    TipoComprobante.GUIA_REMISION: "1.1.0",
    TipoComprobante.RETENCION: "2.0.0",
}

# Todas las versiones que la librería sabe LEER y validar (XSD empaquetados).
VERSIONES_SOPORTADAS: dict[TipoComprobante, tuple[str, ...]] = {
    TipoComprobante.FACTURA: ("1.0.0", "1.1.0", "2.0.0", "2.1.0"),
    TipoComprobante.LIQUIDACION_COMPRA: ("1.0.0", "1.1.0"),
    TipoComprobante.NOTA_CREDITO: ("1.0.0", "1.1.0"),
    TipoComprobante.NOTA_DEBITO: ("1.0.0",),
    TipoComprobante.GUIA_REMISION: ("1.0.0", "1.1.0"),
    TipoComprobante.RETENCION: ("1.0.0", "2.0.0"),
}


def nombre_xsd(tipo: TipoComprobante, version: str | None = None) -> str:
    """Nombre del XSD empaquetado para un tipo y versión (vigente si se omite)."""
    version = version or VERSION_VIGENTE[tipo]
    if version not in VERSIONES_SOPORTADAS[tipo]:
        raise ValueError(f"Versión {version!r} no soportada para {tipo.nombre}")
    return f"{RAIZ_XML[tipo]}_{version}.xsd"


class Ambiente(StrEnum):
    """Tabla 4. Va en la posición 24 de la clave de acceso."""

    PRUEBAS = "1"
    PRODUCCION = "2"

    @property
    def nombre(self) -> str:
        return "PRUEBAS" if self is Ambiente.PRUEBAS else "PRODUCCIÓN"

    @classmethod
    def desde_texto(cls, valor: str | Ambiente) -> Ambiente:
        """Acepta ``'1'``, ``'2'``, ``'pruebas'`` o ``'produccion'`` (sin distinguir mayúsculas)."""
        if isinstance(valor, Ambiente):
            return valor
        texto = str(valor).strip().lower()
        if texto in ("1", "pruebas", "test", "certificacion", "certificación"):
            return cls.PRUEBAS
        if texto in ("2", "produccion", "producción", "prod"):
            return cls.PRODUCCION
        raise ValueError(f"Ambiente inválido: {valor!r}")


class TipoEmision(StrEnum):
    """Tabla 2. El SRI retiró la emisión por indisponibilidad (2); solo queda la normal."""

    NORMAL = "1"


# Atributo ``id`` obligatorio en la raíz del XML; lo exige el firmador y el SRI.
ID_COMPROBANTE = "comprobante"

# Moneda de todos los comprobantes (el XSD la deja libre; el SRI espera este literal).
MONEDA_DEFECTO = "DOLAR"
