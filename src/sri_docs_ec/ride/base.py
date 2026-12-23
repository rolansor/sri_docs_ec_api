"""Motor común de los seis RIDE (Representación Impresa del Documento Electrónico).

Port de ``sri_xml_bot/rides/funciones_auxiliares.py`` con el acabado visual de
NeoSICAR, pero tipado: la entrada es el modelo (:class:`Comprobante`) y la
autorización, no el dict del XML. Cada ``ride/<tipo>.py`` solo aporta lo que
cambia por tipo (columnas de su tabla y bloques propios).

Reglas de robustez (los comprobantes pueden ser de terceros):

- Todo texto que entra a un ``Paragraph`` pasa por :func:`esc`: ReportLab lo
  interpreta como mini-XML y un ``&`` o ``<`` sin escapar aborta el PDF.
- Los montos se formatean con :func:`fmt_monto` (``Decimal``, nunca lanza).
- El logo se dibuja sin deformar; si no se puede cargar, el RIDE sale sin él.
- Cada página 2+ lleva una cabecera de continuación (tipo, número, RUC y
  clave) y todas llevan "Página X de Y" al pie.

Las medidas son milímetros salvo los tamaños de fuente (puntos).
"""

from __future__ import annotations

import datetime as dt
import io
import logging
from collections.abc import Callable, Iterable, Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as _escape_xml

from reportlab.graphics.barcode import code128
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from sri_docs_ec.catalogos.comprobantes import TipoComprobante
from sri_docs_ec.catalogos.formas_pago import FORMAS_PAGO
from sri_docs_ec.catalogos.impuestos import CodigoImpuesto
from sri_docs_ec.modelos import Autorizacion, CampoAdicional, Comprobante, Pago
from sri_docs_ec.recursos import ruta_fuente

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Fuentes: Liberation Sans (TrueType, licencia SIL OFL), métricamente compatible con
# Arial/Helvetica pero con Latin extendido, griego y cirílico. Con las Type1 de ReportLab
# (Helvetica, WinAnsi) cualquier carácter fuera de Latin-1 salía como una caja.
# --------------------------------------------------------------------------

FUENTE = "LiberationSans"
NEGRITA = "LiberationSans-Bold"


def _registrar_fuentes() -> None:
    if FUENTE in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(TTFont(FUENTE, str(ruta_fuente("LiberationSans-Regular.ttf"))))
    pdfmetrics.registerFont(TTFont(NEGRITA, str(ruta_fuente("LiberationSans-Bold.ttf"))))
    pdfmetrics.registerFontFamily(
        FUENTE, normal=FUENTE, bold=NEGRITA, italic=FUENTE, boldItalic=NEGRITA
    )


_registrar_fuentes()

# --------------------------------------------------------------------------
# Constantes de diseño
# --------------------------------------------------------------------------

ALTO_A4 = 297.0
ANCHO_A4 = 210.0
ESP_BLOQUE = 4.0  # separación entre bloques y con el borde de la hoja
ESP_LINEA = 4.0  # alto de una línea de texto de 8 pt
MARGEN_INFERIOR = 10.0  # espacio reservado al pie (numeración)

ANCHO_UTIL = ANCHO_A4 - ESP_BLOQUE * 2  # 202
ANCHO_MEDIO = (ANCHO_A4 - ESP_BLOQUE * 4) / 2  # 97: cada mitad del encabezado
ANCHO_IZQ = ANCHO_UTIL / 1.5  # formas de pago / info adicional (2/3)
ANCHO_DER = ANCHO_UTIL - ANCHO_IZQ - ESP_BLOQUE  # totales (1/3)
ALTO_BARRAS = 10.0

TAM_6, TAM_8, TAM_9, TAM_10, TAM_14, TAM_16, TAM_18 = 6, 8, 9, 10, 14, 16, 18

AZUL = (0, 0, 1)
ROJO = (1, 0, 0)
NEGRO = (0, 0, 0)
GRIS = (0.35, 0.35, 0.35)

P8_IZQ = ParagraphStyle("p8i", fontSize=TAM_8, fontName=FUENTE, leading=10, alignment=TA_LEFT)
P8_CEN = ParagraphStyle("p8c", fontSize=TAM_8, fontName=FUENTE, leading=10, alignment=TA_CENTER)
P8_DER = ParagraphStyle("p8d", fontSize=TAM_8, fontName=FUENTE, leading=10, alignment=TA_RIGHT)
P8_NEG_IZQ = ParagraphStyle("p8ni", fontSize=TAM_8, fontName=NEGRITA, leading=10, alignment=TA_LEFT)
P8_NEG_DER = ParagraphStyle(
    "p8nd", fontSize=TAM_8, fontName=NEGRITA, leading=10, alignment=TA_RIGHT
)

# Rótulo del bloque derecho y tamaño de letra (los largos bajan de tamaño).
TITULOS: dict[TipoComprobante, tuple[str, int]] = {
    TipoComprobante.FACTURA: ("FACTURA", TAM_18),
    TipoComprobante.LIQUIDACION_COMPRA: ("LIQUIDACIÓN DE COMPRA", TAM_16),
    TipoComprobante.NOTA_CREDITO: ("NOTA DE CRÉDITO", TAM_18),
    TipoComprobante.NOTA_DEBITO: ("NOTA DE DÉBITO", TAM_18),
    TipoComprobante.GUIA_REMISION: ("GUÍA DE REMISIÓN", TAM_18),
    TipoComprobante.RETENCION: ("COMPROBANTE DE RETENCIÓN", TAM_14),
}

TEXTO_SIN_AUTORIZAR = "SIN AUTORIZAR"

_D0 = Decimal(0)
_CENT = Decimal("0.01")

Logo = bytes | str | Path | None


class ErrorRide(ValueError):
    """No se pudo generar el RIDE."""


# --------------------------------------------------------------------------
# Texto y formato
# --------------------------------------------------------------------------


def esc(valor: Any) -> str:
    """Escapa ``& < >`` para ``Paragraph`` (tolera ``None``)."""
    return _escape_xml("" if valor is None else str(valor))


def texto(valor: Any, defecto: str = "") -> str:
    if valor is None:
        return defecto
    cadena = str(valor).strip()
    return cadena if cadena else defecto


def a_decimal(valor: Any, defecto: Decimal = _D0) -> Decimal:
    if valor is None or valor == "":
        return defecto
    if isinstance(valor, Decimal):
        return valor
    try:
        return Decimal(str(valor).strip())
    except (InvalidOperation, ValueError, TypeError):
        return defecto


def fmt_monto(valor: Any, decimales: int = 2) -> str:
    """``Decimal('1234.5')`` -> ``'1234.50'`` con redondeo comercial."""
    cuanto = Decimal(1).scaleb(-decimales)
    return f"{a_decimal(valor).quantize(cuanto, rounding=ROUND_HALF_UP):.{decimales}f}"


def fmt_cantidad(valor: Any) -> str:
    """Cantidad con sus decimales significativos (hasta 6): ``10`` -> ``'10'``, ``0.125`` -> ``'0.125'``."""
    return f"{a_decimal(valor):.6f}".rstrip("0").rstrip(".") or "0"


def fmt_precio(valor: Any) -> str:
    """2 decimales salvo que el precio traiga más significativos (combustibles, gramos)."""
    d = a_decimal(valor)
    if d == d.quantize(_CENT):
        return fmt_monto(d)
    return f"{d:.6f}".rstrip("0")


def fmt_porcentaje(valor: Any) -> str:
    """``15.00`` -> ``'15'``, ``0.1`` -> ``'0.1'``."""
    d = a_decimal(valor)
    return str(int(d)) if d == d.to_integral() else f"{d:f}".rstrip("0").rstrip(".")


def fmt_fecha(valor: dt.date | None) -> str:
    return valor.strftime("%d/%m/%Y") if valor else ""


def fmt_fecha_hora(valor: dt.datetime | None) -> str:
    return valor.strftime("%d/%m/%Y %H:%M:%S") if valor else ""


def fmt_numero_15(numero: str | None) -> str:
    """``001001000000123`` -> ``001-001-000000123`` (ya con guiones se devuelve igual)."""
    numero = texto(numero)
    if len(numero) == 15 and numero.isdigit():
        return f"{numero[:3]}-{numero[3:6]}-{numero[6:]}"
    return numero


def nombre_forma_pago(codigo: str) -> str:
    forma = FORMAS_PAGO.get(codigo)
    return forma.nombre.upper() if forma else (codigo or "DESCONOCIDA")


# --------------------------------------------------------------------------
# Celdas y tablas
# --------------------------------------------------------------------------


def celda(contenido: Any, estilo: ParagraphStyle = P8_IZQ) -> Paragraph:
    return Paragraph(esc(contenido), estilo)


def encabezado_tabla(*titulos: str) -> list[Paragraph]:
    return [Paragraph(f"<b>{esc(t)}</b>", P8_CEN) for t in titulos]


def _estilo_tabla(con_encabezado: bool, fila_total: bool) -> TableStyle:
    estilo: list[tuple] = [
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]
    if con_encabezado:
        estilo.append(("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey))
    if fila_total:
        estilo.append(("BACKGROUND", (0, -1), (-1, -1), colors.lightgrey))
    return TableStyle(estilo)


def construir_tabla(
    data: list, anchos: Sequence[float], con_encabezado: bool = True, fila_total: bool = False
) -> Table:
    tabla = Table(data, colWidths=[a * mm for a in anchos])
    tabla.setStyle(_estilo_tabla(con_encabezado, fila_total))
    return tabla


def alto_tabla(tabla: Table | None) -> float:
    if tabla is None:
        return 0.0
    _w, h = tabla.wrap(0, 0)
    return h / mm


def alto_de(data: list, anchos: Sequence[float]) -> float:
    """Alto (mm) que ocuparía la tabla sin dibujarla."""
    if not data:
        return 0.0
    return alto_tabla(construir_tabla(data, anchos, con_encabezado=False))


# Una función por tipo: (items, ancho_mm, con_encabezado) -> (data, anchos_mm)
CrearTabla = Callable[[list, float, bool], tuple[list, list[float]]]


# --------------------------------------------------------------------------
# Totales
# --------------------------------------------------------------------------

_SUBTOTALES_FIJOS = {
    "0": "SUBTOTAL 0%",
    "6": "SUBTOTAL NO OBJETO DE IVA",
    "7": "SUBTOTAL EXENTO DE IVA",
    "8": "SUBTOTAL IVA DIFERENCIADO",
}
_ORDEN_FIJOS = ["8", "0", "6", "7"]


def filas_totales(
    impuestos: Iterable[Any],
    total_sin_impuestos: Any,
    total: Any,
    descuento: Any = None,
    propina: Any = None,
    etiqueta_total: str = "VALOR TOTAL",
    extras: Sequence[tuple[str, Any]] = (),
    gastos: Sequence[tuple[str, Any]] = (),
) -> list[tuple[str, Decimal]]:
    """Filas ``(etiqueta, valor)`` del bloque de totales, en el orden de la ficha.

    ``impuestos`` son objetos con ``codigo``, ``codigo_porcentaje``, ``tarifa``,
    ``base_imponible`` y ``valor`` (``TotalImpuesto`` o ``ImpuestoNotaDebito``).
    ``gastos`` van antes del total, porque suman en él; ``extras``, después.
    Se omiten las filas en cero salvo subtotal sin impuestos, descuento y total.
    """
    gravados: dict[str, tuple[Decimal, Decimal, Decimal]] = {}  # tarifa -> (base, iva)
    fijos: dict[str, Decimal] = {}
    ice = irbpnr = _D0
    for imp in impuestos:
        base = a_decimal(imp.base_imponible)
        valor = a_decimal(imp.valor)
        if imp.codigo is CodigoImpuesto.IVA or str(imp.codigo) == "2":
            cod = str(imp.codigo_porcentaje)
            if cod in _SUBTOTALES_FIJOS:
                fijos[cod] = fijos.get(cod, _D0) + base
            else:
                tarifa = a_decimal(imp.tarifa)
                b, v, _ = gravados.get(str(tarifa), (_D0, _D0, tarifa))
                gravados[str(tarifa)] = (b + base, v + valor, tarifa)
        elif str(imp.codigo) == "3":
            ice += valor
        elif str(imp.codigo) == "5":
            irbpnr += valor

    por_tarifa = sorted(gravados.values(), key=lambda t: t[2], reverse=True)
    filas: list[tuple[str, Decimal]] = []
    for base, _iva, tarifa in por_tarifa:
        filas.append((f"SUBTOTAL {fmt_porcentaje(tarifa)}%", base))
    for cod in _ORDEN_FIJOS:
        if cod in fijos:
            filas.append((_SUBTOTALES_FIJOS[cod], fijos[cod]))
    filas.append(("SUBTOTAL SIN IMPUESTOS", a_decimal(total_sin_impuestos)))
    if descuento is not None:
        filas.append(("DESCUENTO", a_decimal(descuento)))
    filas.append(("ICE", ice))
    filas.append(("IRBPNR", irbpnr))
    for _base, iva, tarifa in por_tarifa:
        filas.append((f"IVA {fmt_porcentaje(tarifa)}%", iva))
    if propina is not None:
        filas.append(("PROPINA", a_decimal(propina)))
    for etiqueta, valor in gastos:
        filas.append((etiqueta, a_decimal(valor)))
    filas.append((etiqueta_total, a_decimal(total)))
    for etiqueta, valor in extras:
        filas.append((etiqueta, a_decimal(valor)))
    siempre = {"SUBTOTAL SIN IMPUESTOS", "DESCUENTO", etiqueta_total}
    return [(e, v) for e, v in filas if v != 0 or e in siempre]


def indice_fila_total(filas: Sequence[tuple[str, Any]], etiqueta_total: str) -> int:
    """Posición de la fila a resaltar: la de ``etiqueta_total`` o, si no está, la última.

    Las retenciones y el subsidio van después del total, así que "la última" no sirve
    cuando existen.
    """
    for i, (etiqueta, _valor) in enumerate(filas):
        if etiqueta == etiqueta_total:
            return i
    return len(filas) - 1


def tabla_totales(
    filas: Sequence[tuple[str, Any]],
    ancho: float,
    indice_total: int | None = None,
    etiqueta_total: str = "VALOR TOTAL",
) -> Table:
    """Tabla etiqueta | valor; la fila del total en negrita y gris (ver :func:`indice_fila_total`)."""
    if indice_total is None:
        indice_total = indice_fila_total(filas, etiqueta_total)
    data = []
    for i, (etiqueta, valor) in enumerate(filas):
        es_total = i == indice_total
        data.append(
            [
                Paragraph(esc(etiqueta), P8_NEG_IZQ if es_total else P8_IZQ),
                Paragraph(fmt_monto(valor), P8_NEG_DER if es_total else P8_DER),
            ]
        )
    return construir_tabla(
        data, [ancho * 0.64, ancho * 0.36], con_encabezado=False, fila_total=True
    )


def tabla_pagos(pagos: Sequence[Pago], ancho: float) -> Table | None:
    if not pagos:
        return None
    data = [encabezado_tabla("Forma de pago", "Valor", "Plazo", "Tiempo")]
    for pago in pagos:
        data.append(
            [
                celda(nombre_forma_pago(pago.forma_pago), P8_IZQ),
                celda(fmt_monto(pago.total), P8_DER),
                celda(fmt_cantidad(pago.plazo) if pago.plazo is not None else "", P8_CEN),
                celda(pago.unidad_tiempo or "", P8_CEN),
            ]
        )
    col = ancho / 4.0
    return construir_tabla(data, [col * 1.9, col * 0.9, col * 0.5, col * 0.7])


def tabla_info_adicional(campos: Sequence[CampoAdicional], ancho: float) -> Table | None:
    if not campos:
        return None
    data = [[Paragraph(f"<b>{esc(c.nombre)}:</b>  {esc(c.valor)}", P8_IZQ)] for c in campos]
    tabla = Table(data, colWidths=[(ancho - 4) * mm])
    tabla.setStyle(
        TableStyle(
            [
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return tabla


_ALTO_TITULO_INFO = ESP_LINEA * 1.5 + ESP_LINEA / 3 + ESP_LINEA


# --------------------------------------------------------------------------
# Canvas con numeración de páginas
# --------------------------------------------------------------------------


class _Canvas(canvas.Canvas):
    """Canvas A4 que escribe "Página X de Y" al pie: guarda cada página y las
    emite todas en ``save`` cuando ya conoce el total."""

    def __init__(self, destino: io.BytesIO, pie: str | None):
        super().__init__(destino, pagesize=A4)
        self._estados: list[dict] = []
        self._pie = pie

    def showPage(self) -> None:  # noqa: N802 (API de ReportLab)
        self._estados.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        total = len(self._estados)
        for estado in self._estados:
            self.__dict__.update(estado)
            self._dibujar_pie(self._pageNumber, total)
            canvas.Canvas.showPage(self)
        canvas.Canvas.save(self)

    def _dibujar_pie(self, numero: int, total: int) -> None:
        self.setFont(FUENTE, TAM_6)
        self.setFillColorRGB(*GRIS)
        self.drawCentredString(ANCHO_A4 / 2 * mm, 4 * mm, f"Página {numero} de {total}")
        if self._pie:
            self.drawRightString((ANCHO_A4 - ESP_BLOQUE) * mm, 4 * mm, self._pie)
        self.setFillColorRGB(*NEGRO)


# --------------------------------------------------------------------------
# El RIDE: estado de dibujo compartido por los seis tipos
# --------------------------------------------------------------------------


class Ride:
    """Lienzo A4 con los bloques comunes. ``y`` es el borde inferior del último bloque."""

    def __init__(
        self,
        comprobante: Comprobante,
        autorizacion: Autorizacion | None = None,
        logo: Logo = None,
        pie: str | None = None,
    ):
        self.comprobante = comprobante
        self.autorizacion = autorizacion
        self.logo = _cargar_logo(logo)
        self.titulo, self.tam_titulo = TITULOS[type(comprobante).tipo]
        self._buffer = io.BytesIO()
        self.pdf = _Canvas(self._buffer, pie)
        self.y = ALTO_A4
        # (página, y bajo las formas de pago, y bajo los totales) tras pagos_y_totales().
        self._columna_libre: tuple[int, float, float] | None = None

    # -- resultado ----------------------------------------------------------

    def guardar(self) -> bytes:
        self.pdf.showPage()
        self.pdf.save()
        return self._buffer.getvalue()

    # -- datos derivados ----------------------------------------------------

    @property
    def clave_acceso(self) -> str:
        return texto(self.comprobante.clave_acceso)

    @property
    def numero_autorizacion(self) -> str:
        if self.autorizacion and self.autorizacion.numero_autorizacion:
            return self.autorizacion.numero_autorizacion
        return self.clave_acceso

    @property
    def fecha_autorizacion(self) -> str:
        if self.autorizacion is None:
            return TEXTO_SIN_AUTORIZAR
        if not self.autorizacion.autorizado:
            return self.autorizacion.estado.value
        return fmt_fecha_hora(self.autorizacion.fecha_autorizacion)

    def campos_info_adicional(self) -> list[CampoAdicional]:
        """Campos del comprobante y del receptor; las leyendas del emisor ya van en su bloque."""
        del_emisor = {(c.nombre, c.valor) for c in self.comprobante.emisor.campos_adicionales()}
        return [
            c
            for c in self.comprobante.info_adicional_completa()
            if (c.nombre, c.valor) not in del_emisor
        ]

    # -- paginación ---------------------------------------------------------

    def nueva_pagina(self) -> float:
        """Salta de página y dibuja la cabecera de continuación. Devuelve el nuevo ``y``."""
        self.pdf.showPage()
        pdf = self.pdf
        x = ESP_BLOQUE
        y = ALTO_A4 - ESP_BLOQUE - ESP_LINEA
        pdf.setFont(NEGRITA, TAM_8)
        pdf.drawString(
            (x + 2) * mm, y * mm, f"{self.titulo} No. {self.comprobante.numero}  (continuación)"
        )
        pdf.drawRightString(
            (x + ANCHO_UTIL - 2) * mm, y * mm, f"RUC: {self.comprobante.emisor.ruc}"
        )
        y -= ESP_LINEA
        pdf.setFont(FUENTE, TAM_8)
        pdf.drawString((x + 2) * mm, y * mm, f"CLAVE DE ACCESO: {self.clave_acceso}")
        y -= ESP_LINEA / 2
        pdf.line(x * mm, y * mm, (x + ANCHO_UTIL) * mm, y * mm)
        self.y = y
        return y

    def asegurar_espacio(self, alto: float) -> float:
        """Si ``alto`` no cabe desde ``y``, salta de página. Devuelve ``y``."""
        if alto > self.y - MARGEN_INFERIOR:
            return self.nueva_pagina()
        return self.y

    # -- texto --------------------------------------------------------------

    def ancho_texto(self, cadena: str, fuente: str = FUENTE, tam: int = TAM_8) -> float:
        return self.pdf.stringWidth(cadena, fuente, tam) / mm

    def recortar(self, cadena: str, ancho: float, fuente: str = FUENTE, tam: int = TAM_8) -> str:
        cadena = texto(cadena)
        while cadena and self.ancho_texto(cadena, fuente, tam) > ancho:
            cadena = cadena[:-1]
        return cadena

    def _lineas_centradas(self, cadena: str, fuente: str, tam: int, ancho: float) -> list[str]:
        lineas = simpleSplit(texto(cadena), fuente, tam, ancho * mm) or [""]
        if len(lineas) > 2:  # como máximo dos líneas; la segunda se recorta
            lineas = [lineas[0], self.recortar(" ".join(lineas[1:]), ancho, fuente, tam)]
        return lineas

    def alto_centrado(self, cadena: str, fuente: str, tam: int, ancho: float) -> float:
        return ESP_LINEA * len(self._lineas_centradas(cadena, fuente, tam, ancho))

    def centrado(
        self, cadena: str, y: float, x: float, ancho: float, fuente: str, tam: int
    ) -> float:
        """Texto centrado en ``[x, x+ancho]``; parte en dos líneas si no cabe. Devuelve el alto usado."""
        self.pdf.setFont(fuente, tam)
        lineas = self._lineas_centradas(cadena, fuente, tam, ancho)
        for i, linea in enumerate(lineas):
            self.pdf.drawCentredString((x + ancho / 2) * mm, (y - i * ESP_LINEA) * mm, linea)
        return ESP_LINEA * len(lineas)

    # -- encabezado (bloques emisor y documento) ------------------------------

    def encabezado(self) -> float:
        """Logo + datos del emisor (izquierda) y RUC/título/autorización/barras (derecha)."""
        pdf = self.pdf
        c = self.comprobante
        e = c.emisor
        x = ESP_BLOQUE
        ancho = ANCHO_MEDIO
        y_tope = ALTO_A4 - ESP_BLOQUE
        y = y_tope

        # El recuadro del logo va siempre: con la imagen, o con el nombre de la empresa en
        # grande si el emisor no tiene logo (así todos los RIDE tienen la misma forma).
        alto_logo = ancho / 2.5
        if self.logo is not None:
            self._dibujar_logo(x, y, ancho, alto_logo)
        else:
            self._dibujar_logo_texto(x, y, ancho, alto_logo, e.nombre_comercial or e.razon_social)
        y -= alto_logo + ESP_BLOQUE

        # Líneas del bloque de datos: (texto, fuente, tamaño, color, espacio previo).
        lineas: list[tuple[str, str, int, tuple | None, float]] = [
            (e.razon_social, NEGRITA, TAM_10, AZUL, 0.0),
        ]
        if e.nombre_comercial and e.nombre_comercial != e.razon_social:
            lineas.append((e.nombre_comercial, NEGRITA, TAM_10, AZUL, ESP_LINEA * 0.5))
        lineas.append((f"DIRECCIÓN MATRIZ: {e.dir_matriz}", FUENTE, TAM_6, None, ESP_LINEA * 0.5))
        lineas.append(
            (f"DIRECCIÓN SUCURSAL: {e.dir_establecimiento or e.dir_matriz}", FUENTE, TAM_6, None, 0)
        )
        lineas.append(
            (
                f"Contribuyente Especial: {e.contribuyente_especial or 'NO'}  ---  "
                f"Obligado a llevar contabilidad: {e.obligado_contabilidad_xml}",
                FUENTE, TAM_6, None, 0.0,
            )
        )  # fmt: skip
        lineas.extend((leyenda, FUENTE, TAM_6, None, 0.0) for leyenda in leyendas_emisor(c))

        alto_datos = ESP_LINEA + ESP_LINEA / 2
        alto_datos += sum(
            self.alto_centrado(t, f, tam, ancho) + sep for t, f, tam, _, sep in lineas
        )

        # El bloque derecho necesita un alto mínimo; el izquierdo se estira hasta igualarlo
        # y sus datos se centran verticalmente en el espacio que queda (sin logo sería
        # un recuadro casi vacío con el texto pegado arriba).
        y_inicio_datos = y
        alto = max(y_tope - y + alto_datos, self._alto_bloque_documento() + ESP_LINEA * 2)
        y_fin = y_tope - alto
        sobrante = (y_inicio_datos - y_fin) - alto_datos
        y = y_inicio_datos - sobrante / 2 - ESP_LINEA
        for cadena, fuente, tam, color, sep in lineas:
            y -= sep
            if color:
                pdf.setFillColorRGB(*color)
            y -= self.centrado(cadena, y, x, ancho, fuente, tam)
            if color:
                pdf.setFillColorRGB(*NEGRO)

        pdf.roundRect(x * mm, y_fin * mm, ancho * mm, (y_inicio_datos - y_fin) * mm, 5)
        self._bloque_documento(alto)
        self.y = y_fin
        return y_fin

    def _dibujar_logo(self, x: float, y: float, ancho: float, alto: float) -> None:
        try:
            self.pdf.drawImage(
                self.logo,
                x * mm,
                (y - alto) * mm,
                width=ancho * mm,
                height=alto * mm,
                mask="auto",
                preserveAspectRatio=True,
                anchor="c",
            )
        except Exception:  # noqa: BLE001 (un logo roto no debe impedir el RIDE)
            logger.warning("No se pudo dibujar el logo; el RIDE sale sin él.", exc_info=True)
        self.pdf.roundRect(x * mm, (y - alto) * mm, ancho * mm, alto * mm, 5)

    def _dibujar_logo_texto(
        self, x: float, y: float, ancho: float, alto: float, nombre: str
    ) -> None:
        """Sustituto del logo: el nombre en negrita, al tamaño mayor que quepa (máx. 2 líneas)."""
        pdf = self.pdf
        nombre = texto(nombre).upper()
        margen = 6.0
        tam = 22
        while tam > TAM_10:
            lineas = simpleSplit(nombre, NEGRITA, tam, (ancho - margen * 2) * mm)
            interlineado = tam * 0.42  # mm aproximados por línea
            if len(lineas) <= 2 and len(lineas) * interlineado <= alto - margen:
                break
            tam -= 1
        else:
            lineas = self._lineas_centradas(nombre, NEGRITA, tam, ancho - margen * 2)
            interlineado = tam * 0.42
        pdf.setFont(NEGRITA, tam)
        pdf.setFillColorRGB(*GRIS)
        alto_texto = len(lineas) * interlineado
        y_linea = y - (alto - alto_texto) / 2 - interlineado * 0.75
        for linea in lineas:
            pdf.drawCentredString((x + ancho / 2) * mm, y_linea * mm, linea)
            y_linea -= interlineado
        pdf.setFillColorRGB(*NEGRO)
        pdf.roundRect(x * mm, (y - alto) * mm, ancho * mm, alto * mm, 5)

    def _lineas_documento(self) -> list[tuple[str, str, int, tuple | None]]:
        """(texto, fuente, tamaño, color) del bloque derecho, en orden."""
        c = self.comprobante
        return [
            (f"RUC:  {c.emisor.ruc}", NEGRITA, TAM_14, None),
            (self.titulo, NEGRITA, self.tam_titulo, None),
            (f"No. {c.numero}", NEGRITA, TAM_16, ROJO),
            ("NÚMERO DE AUTORIZACIÓN", NEGRITA, TAM_9, None),
            (self.numero_autorizacion, FUENTE, TAM_8, None),
            ("FECHA Y HORA DE AUTORIZACIÓN", NEGRITA, TAM_9, None),
            (self.fecha_autorizacion, FUENTE, TAM_8, None),
            (f"AMBIENTE: {c.ambiente.nombre}", FUENTE, TAM_9, None),
            ("TIPO DE EMISIÓN: NORMAL", FUENTE, TAM_9, None),
            ("CLAVE DE ACCESO", NEGRITA, TAM_9, None),
        ]

    def _alto_bloque_documento(self) -> float:
        reducido = ESP_LINEA * 0.6
        alto = sum(
            self.alto_centrado(t, f, tam, ANCHO_MEDIO) for t, f, tam, _ in self._lineas_documento()
        )
        return alto + reducido * 5 + ALTO_BARRAS + ESP_LINEA

    def _bloque_documento(self, alto_bloque: float) -> None:
        pdf = self.pdf
        x = ESP_BLOQUE * 3 + ANCHO_MEDIO
        ancho = ANCHO_MEDIO
        y_tope = ALTO_A4 - ESP_BLOQUE
        reducido = ESP_LINEA * 0.6
        sobrante = alto_bloque - self._alto_bloque_documento()
        y = y_tope - max(sobrante / 2, ESP_LINEA) - reducido

        for i, (cadena, fuente, tam, color) in enumerate(self._lineas_documento()):
            if color:
                pdf.setFillColorRGB(*color)
            y -= self.centrado(cadena, y, x, ancho, fuente, tam)
            if color:
                pdf.setFillColorRGB(*NEGRO)
            if i in (0, 1, 2):  # RUC, título y número van más separados
                y -= reducido
        y -= reducido
        if self.clave_acceso:
            barras = code128.Code128(
                self.clave_acceso, barHeight=ALTO_BARRAS * mm, barWidth=0.2565 * mm
            )
            y -= ALTO_BARRAS
            barras.drawOn(pdf, (x + ancho / 2 - barras.width / mm / 2) * mm, y * mm)
        y -= reducido
        self.centrado(self.clave_acceso, y, x, ancho, FUENTE, TAM_8)

        pdf.roundRect(x * mm, (y_tope - alto_bloque) * mm, ancho * mm, alto_bloque * mm, 5)

    # -- bloques de texto en recuadro ----------------------------------------

    def bloque(self, lineas: Sequence[tuple[str, str | None] | None]) -> float:
        """Recuadro de ancho completo con líneas ``(izquierda, derecha)``.

        ``derecha`` se alinea al borde derecho de la misma línea; ``None`` en
        la lista dibuja una línea separadora. La izquierda se parte en varias
        líneas si no cabe. Salta de página si el bloque no entra.
        """
        pdf = self.pdf
        x = ESP_BLOQUE
        ancho = ANCHO_UTIL
        filas: list[tuple[list[str], str | None]] = []
        for item in lineas:
            if item is None:
                filas.append(([], None))
                continue
            izq, der = item
            der = texto(der) or None
            disponible = ancho - 4 - (self.ancho_texto(der) + 6 if der else 0)
            partes = simpleSplit(texto(izq), FUENTE, TAM_8, disponible * mm) or [""]
            filas.append((partes, der))
        alto = ESP_LINEA * 1.5 + sum((len(p) * ESP_LINEA if p else ESP_LINEA / 2) for p, _ in filas)
        self.asegurar_espacio(alto + ESP_BLOQUE)

        y_inicio = self.y - ESP_BLOQUE
        y = y_inicio - ESP_LINEA
        pdf.setFont(FUENTE, TAM_8)
        for partes, der in filas:
            if not partes:
                pdf.line(
                    x * mm, (y + ESP_LINEA / 2) * mm, (x + ancho) * mm, (y + ESP_LINEA / 2) * mm
                )
                y -= ESP_LINEA / 2
                continue
            if der:
                pdf.drawRightString((x + ancho - 2) * mm, y * mm, der)
            for parte in partes:
                pdf.drawString((x + 2) * mm, y * mm, parte)
                y -= ESP_LINEA
        y += ESP_LINEA / 2
        pdf.roundRect(x * mm, y * mm, ancho * mm, (y_inicio - y) * mm, 5)
        self.y = y
        return y

    def bloque_receptor(
        self,
        etiqueta: str,
        persona: Any,
        fecha_emision: dt.date,
        extra_derecha: str | None = None,
        lineas_extra: Sequence[tuple[str, str | None] | None] = (),
    ) -> float:
        """Razón social + identificación, fecha de emisión y dirección (si hay)."""
        lineas: list[tuple[str, str | None] | None] = [
            (f"{etiqueta}: {persona.razon_social}", f"IDENTIFICACIÓN: {persona.identificacion}"),
            (f"FECHA DE EMISIÓN: {fmt_fecha(fecha_emision)}", extra_derecha),
        ]
        if getattr(persona, "direccion", None):
            lineas.append((f"DIRECCIÓN: {persona.direccion}", None))
        lineas.extend(lineas_extra)
        return self.bloque(lineas)

    # -- tablas -------------------------------------------------------------

    def dibujar_tabla(
        self, x: float, y: float, data: list, anchos: Sequence[float], con_encabezado: bool = True
    ) -> float:
        if not data:
            return 0.0
        tabla = construir_tabla(data, anchos, con_encabezado)
        alto = alto_tabla(tabla)
        tabla.drawOn(self.pdf, x * mm, (y - alto) * mm)
        return alto

    def tabla_paginada(self, items: list, crear_tabla: CrearTabla) -> float:
        """Tabla de ítems con paginación: cabecera repetida en cada página, filas enteras."""
        x = ESP_BLOQUE
        y = self.y - ESP_BLOQUE
        ancho = ANCHO_UTIL

        data, anchos = crear_tabla(items, ancho, True)
        if alto_de(data, anchos) <= y - MARGEN_INFERIOR:
            y -= self.dibujar_tabla(x, y, data, anchos)
            self.y = y
            return y

        # El alto de una tabla con GRID es la suma de sus filas: se mide fila a fila.
        data_enc, _ = crear_tabla([], ancho, True)
        alto_enc = alto_de(data_enc, anchos)
        pagina: list = []
        acumulado = alto_enc
        for item in items:
            data_item, _ = crear_tabla([item], ancho, False)
            alto_item = alto_de(data_item, anchos)
            if acumulado + alto_item > y - MARGEN_INFERIOR:
                if pagina:
                    data_pag, _ = crear_tabla(pagina, ancho, True)
                    y -= self.dibujar_tabla(x, y, data_pag, anchos)
                    y = self.nueva_pagina() - ESP_BLOQUE
                    pagina = [item]
                    acumulado = alto_enc + alto_item
                else:
                    # No cabe ni la primera fila en lo que queda de página: página nueva.
                    y = self.nueva_pagina() - ESP_BLOQUE
                    if alto_enc + alto_item <= y - MARGEN_INFERIOR:
                        pagina = [item]
                        acumulado = alto_enc + alto_item
                    else:
                        # Una sola fila más alta que una página entera: va sola y desborda.
                        data_solo, _ = crear_tabla([item], ancho, True)
                        y -= self.dibujar_tabla(x, y, data_solo, anchos)
                        acumulado = alto_enc
            else:
                pagina.append(item)
                acumulado += alto_item
        if pagina:
            data_pag, _ = crear_tabla(pagina, ancho, True)
            y -= self.dibujar_tabla(x, y, data_pag, anchos)
        self.y = y
        return y

    # -- pie: formas de pago / totales / información adicional ---------------

    def pagos_y_totales(
        self,
        pagos: Sequence[Pago],
        filas: Sequence[tuple[str, Any]],
        etiqueta_total: str = "VALOR TOTAL",
    ) -> float:
        """Formas de pago (izquierda) y totales (derecha), alineados por arriba."""
        t_pagos = tabla_pagos(pagos, ANCHO_IZQ)
        t_tot = tabla_totales(filas, ANCHO_DER, etiqueta_total=etiqueta_total)
        alto = max(alto_tabla(t_pagos), alto_tabla(t_tot))
        self.asegurar_espacio(alto + ESP_BLOQUE * 2)
        x = ESP_BLOQUE
        y = self.y - ESP_BLOQUE
        if t_pagos is not None:
            t_pagos.drawOn(self.pdf, x * mm, (y - alto_tabla(t_pagos)) * mm)
        t_tot.drawOn(self.pdf, (x + ANCHO_IZQ + ESP_BLOQUE) * mm, (y - alto_tabla(t_tot)) * mm)
        # La columna izquierda suele quedar libre bajo las formas de pago: la información
        # adicional se dibuja ahí, junto a los totales, si cabe en la misma página.
        self._columna_libre = (
            self.pdf.getPageNumber(),
            y - alto_tabla(t_pagos),
            y - alto_tabla(t_tot),
        )
        self.y = y - alto
        return self.y

    def _bloque_info(self, x: float, y: float, ancho: float, tabla: Table) -> float:
        y_inicio = y
        y -= ESP_LINEA * 1.5
        y -= self.centrado("INFORMACIÓN ADICIONAL", y, x, ancho, NEGRITA, TAM_14)
        y += ESP_LINEA / 1.5
        self.pdf.line(x * mm, y * mm, (x + ancho) * mm, y * mm)
        y -= ESP_LINEA / 2
        alto = alto_tabla(tabla)
        tabla.drawOn(self.pdf, (x + 2) * mm, (y - alto) * mm)
        y -= alto + ESP_LINEA / 2
        self.pdf.roundRect(x * mm, y * mm, ancho * mm, (y_inicio - y) * mm, 5)
        return y

    def _alto_info(self, tabla: Table | None) -> float:
        if tabla is None:
            return 0.0
        return _ALTO_TITULO_INFO + alto_tabla(tabla) + ESP_LINEA / 2

    def info_adicional(self, ancho_completo: bool = False) -> float:
        """Bloque INFORMACIÓN ADICIONAL (2/3 del ancho, o completo en guía y retención)."""
        campos = self.campos_info_adicional()
        ancho = ANCHO_UTIL if ancho_completo else ANCHO_IZQ
        tabla = tabla_info_adicional(campos, ancho)
        columna, self._columna_libre = self._columna_libre, None
        if tabla is None:
            return self.y
        alto = self._alto_info(tabla)
        if not ancho_completo and columna is not None:
            pagina, y_izq, y_der = columna
            if pagina == self.pdf.getPageNumber() and alto + ESP_BLOQUE <= y_izq - MARGEN_INFERIOR:
                # Debajo de las formas de pago, al lado de los totales.
                y_fin = self._bloque_info(ESP_BLOQUE, y_izq - ESP_BLOQUE, ancho, tabla)
                self.y = min(y_fin, y_der)
                return self.y
        self.asegurar_espacio(alto + ESP_BLOQUE * 2)
        self.y = self._bloque_info(ESP_BLOQUE, self.y - ESP_BLOQUE, ancho, tabla)
        return self.y

    def info_adicional_y_totales(self, filas: Sequence[tuple[str, Any]]) -> float:
        """Info adicional a la izquierda y totales a la derecha (nota de crédito y de débito)."""
        tabla = tabla_info_adicional(self.campos_info_adicional(), ANCHO_IZQ)
        t_tot = tabla_totales(filas, ANCHO_DER)
        alto = max(self._alto_info(tabla), alto_tabla(t_tot))
        self.asegurar_espacio(alto + ESP_BLOQUE * 2)
        x = ESP_BLOQUE
        y = self.y - ESP_BLOQUE
        t_tot.drawOn(self.pdf, (x + ANCHO_IZQ + ESP_BLOQUE) * mm, (y - alto_tabla(t_tot)) * mm)
        y_info = self._bloque_info(x, y, ANCHO_IZQ, tabla) if tabla is not None else y
        self.y = min(y_info, y - alto_tabla(t_tot))
        return self.y


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------


def desenvolver(documento: Any) -> tuple[Comprobante, Autorizacion | None, str | None]:
    """``(comprobante, autorizacion, xml_autorizado)`` de un modelo, un ``Proceso`` o un ``DocumentoLeido``.

    Se resuelve por atributos para no importar el pipeline (y zeep) desde aquí.
    """
    if isinstance(documento, Comprobante):
        return documento, None, None
    comprobante = getattr(documento, "comprobante", None)
    if not isinstance(comprobante, Comprobante):
        raise ErrorRide(
            f"No sé generar un RIDE de {type(documento).__name__}: se espera un comprobante, "
            "un Proceso o un DocumentoLeido"
        )
    autorizacion = getattr(documento, "autorizacion", None)
    xml = getattr(documento, "xml_autorizado", None)
    if xml is None and autorizacion is not None and hasattr(autorizacion, "xml_autorizado"):
        xml = autorizacion.xml_autorizado()
    return comprobante, autorizacion, xml


def leyendas_emisor(comprobante: Comprobante) -> list[str]:
    """Leyendas de los anexos 21, 22 y 24, solo las que el emisor declara."""
    e = comprobante.emisor
    leyendas: list[str] = []
    if e.agente_retencion:
        leyendas.append(f"Agente de Retención Resolución No. {e.agente_retencion}")
    if e.regimen_rimpe:
        leyendas.append(e.regimen_rimpe.leyenda)
    if e.gran_contribuyente:
        if e.gran_contribuyente.upper() == "SI":
            leyendas.append("Gran Contribuyente")
        else:
            leyendas.append(f"Gran Contribuyente Resolución No. {e.gran_contribuyente}")
    if e.artesano_calificado:
        if e.artesano_calificado.upper() == "SI":
            leyendas.append("Artesano Calificado")
        else:
            leyendas.append(f"Artesano Calificado No. {e.artesano_calificado}")
    if e.regimen_general:
        leyendas.append("Contribuyente Régimen General")
    return leyendas


def _cargar_logo(logo: Logo) -> ImageReader | None:
    if logo is None:
        return None
    try:
        if isinstance(logo, bytes):
            return ImageReader(io.BytesIO(logo))
        ruta = Path(logo)
        if not ruta.is_file():
            logger.warning("Logo no encontrado: %s; el RIDE sale sin logo.", ruta)
            return None
        return ImageReader(str(ruta))
    except Exception:  # noqa: BLE001
        logger.warning("Logo ilegible; el RIDE sale sin logo.", exc_info=True)
        return None


def descripcion_con_adicionales(descripcion: str, adicionales: Iterable[Any]) -> str:
    """Descripción de la línea con sus ``detAdicional`` debajo, escapada para ``Paragraph``."""
    partes = [esc(descripcion)]
    for det in adicionales:
        partes.append(f"<font size='7'>{esc(det.nombre)}: {esc(det.valor)}</font>")
    return "<br/>".join(partes)
