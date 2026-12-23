"""Códigos de retención (tablas 19 y 20 de la ficha SRI y tabla 3.10 del ATS).

``RETENCIONES_RENTA`` proviene del catálogo oficial del ATS (``catalogo_ats.xls``,
TABLAS RETENCIONES) con vigencia desde el 01/08/2026. Cuando el porcentaje
depende del caso (convenios de doble tributación, paraísos fiscales, "varios
porcentajes") ``porcentaje`` es ``None`` y ``nota`` conserva el texto oficial.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class ImpuestoRetencion(StrEnum):
    """Tabla 19: ``codigo`` dentro de ``retencion``."""

    RENTA = "1"
    IVA = "2"
    ISD = "6"

    @property
    def nombre(self) -> str:
        return {"1": "RENTA", "2": "IVA", "6": "ISD"}[self.value]


@dataclass(frozen=True)
class CodigoRetencion:
    codigo: str
    impuesto: ImpuestoRetencion
    descripcion: str
    porcentaje: Decimal | None
    nota: str | None = None


def _renta(
    codigo: str, descripcion: str, porcentaje: str | float | None, nota: str | None = None
) -> CodigoRetencion:
    pct = None if porcentaje is None else Decimal(str(porcentaje))
    return CodigoRetencion(codigo, ImpuestoRetencion.RENTA, descripcion, pct, nota)


# El 2027-01-01 cambia a quién le toca cada uno, pero siguen siendo 0 y 1 (Base Contable EC,
# temas/retenciones.md, «Transporte comercial»).
_TRANSPORTE = "0 o 1 según quién preste el transporte, resolución NAC-DGERCGC26-00000028"

# Tabla 20: retención de IVA (``codigoRetencion`` con ``codigo`` = 2).
RETENCIONES_IVA: dict[str, CodigoRetencion] = {
    c.codigo: c
    for c in (
        CodigoRetencion("1", ImpuestoRetencion.IVA, "Retención IVA 30%", Decimal("30")),
        CodigoRetencion("2", ImpuestoRetencion.IVA, "Retención IVA 70%", Decimal("70")),
        CodigoRetencion("3", ImpuestoRetencion.IVA, "Retención IVA 100%", Decimal("100")),
        CodigoRetencion("7", ImpuestoRetencion.IVA, "Retención en cero (0%)", Decimal("0")),
        CodigoRetencion("8", ImpuestoRetencion.IVA, "No procede retención (0%)", Decimal("0")),
        CodigoRetencion("9", ImpuestoRetencion.IVA, "Retención IVA 10%", Decimal("10")),
        CodigoRetencion("10", ImpuestoRetencion.IVA, "Retención IVA 20%", Decimal("20")),
        CodigoRetencion("11", ImpuestoRetencion.IVA, "Retención IVA 50%", Decimal("50")),
    )
}

# Tabla 20: impuesto a la salida de divisas (``codigo`` = 6).
RETENCIONES_ISD: dict[str, CodigoRetencion] = {
    c.codigo: c
    for c in (
        CodigoRetencion("4580", ImpuestoRetencion.ISD, "ISD tarifa general (5%)", Decimal("5")),
        CodigoRetencion(
            "4586",
            ImpuestoRetencion.ISD,
            "ISD 2.5% subpartidas del Decreto Ejecutivo 589 (desde 01/05/2025)",
            Decimal("2.5"),
        ),
    )
}

# Tabla 3.10 del ATS, vigente desde 01/08/2026 (127 códigos). Cada código tiene una sola fila, sin
# fechas: solo sirve para emitir hoy.
RETENCIONES_RENTA: dict[str, CodigoRetencion] = {
    c.codigo: c
    for c in (
        _renta(
            "303",
            "Honorarios profesionales y demás pagos por servicios relacionados con el título profesional",
            10,
        ),
        _renta(
            "304", "Servicios predomina el intelecto no relacionados con el título profesional", 10
        ),
        _renta("307", "Servicios predomina la mano de obra", 3),
        _renta(
            "308",
            "Utilización o aprovechamiento de la imagen o renombre (personas naturales, sociedades, influencers)",
            10,
        ),
        _renta("309", "Servicios prestados por medios de comunicación y agencias de publicidad", 3),
        _renta(
            "310",
            "Servicio de transporte privado de pasajeros o transporte público o privado de carga",
            None,
            _TRANSPORTE,
        ),
        _renta("311", "Pagos a través de liquidación de compra (nivel cultural o rusticidad)", 3),
        _renta("312", "Transferencia de bienes muebles de naturaleza corporal", 2),
        _renta(
            "319",
            "Cuotas de arrendamiento mercantil (prestado por sociedades), inclusive la de opción de compra",
            2,
        ),
        _renta("320", "Arrendamiento bienes inmuebles", 10),
        _renta("322", "Seguros y reaseguros (primas y cesiones)", 2),
        _renta("323", "Rendimientos financieros pagados a naturales y sociedades (no a IFIs)", 3),
        _renta("325", "Anticipo dividendos", 25),
        _renta(
            "326",
            "Dividendos distribuidos que correspondan al impuesto a la renta único establecido en el art. 27 de la LRTI",
            None,
            "12 o 14",
        ),
        _renta("327", "Dividendos distribuidos a personas naturales residentes", None, "12 o 14"),
        _renta("328", "Dividendos distribuidos a sociedades residentes", 0),
        _renta("329", "Dividendos distribuidos a fideicomisos residentes", 0),
        _renta("331", "Dividendos en acciones (capitalización de utilidades)", 0),
        _renta(
            "332",
            "Otras compras de bienes y servicios no sujetas a retención (incluye RIMPE negocios populares, con cualquier forma de pago)",
            0,
        ),
        _renta(
            "333",
            "Ganancia en la enajenación de derechos representativos de capital u otros derechos de sociedades que se coticen en bolsa de valores del Ecuador",
            10,
        ),
        _renta(
            "334",
            "Contraprestación por la enajenación de derechos representativos de capital u otros derechos de sociedades no cotizados en bolsa de valores del Ecuador",
            2,
        ),
        _renta("335", "Loterías, rifas, pronósticos deportivos, apuestas y similares", 15),
        _renta("336", "Venta de combustibles a comercializadoras", "0.2", "2 por mil"),
        _renta("337", "Venta de combustibles a distribuidores", "0.3", "3 por mil"),
        _renta(
            "338",
            "Producción y venta local de banano producido o no por el mismo sujeto pasivo",
            None,
            "1 a 2",
        ),
        _renta("340", "Impuesto único a la exportación de banano", 3),
        _renta(
            "343",
            "Otras retenciones aplicables el 1% (incluye RIMPE emprendedores, con cualquier forma de pago)",
            1,
        ),
        _renta(
            "346", "Otras retenciones aplicables a otros porcentajes", None, "varios porcentajes"
        ),
        _renta("350", "Otras autorretenciones (inciso 1 y 2 Art. 92.1 RLRTI)", None, "1,50 o 1,75"),
        _renta("500", "Pago a no residentes - rentas inmobiliarias", None, "25 o 37"),
        _renta("501", "Pago a no residentes - beneficios/servicios empresariales", None, "25 o 37"),
        _renta("503", "Pago a no residentes - navegación marítima y/o aérea", None, "0, 25 o 37"),
        _renta(
            "504",
            "Pago a no residentes - dividendos distribuidos a personas naturales o a sociedades sin beneficiario efectivo persona natural residente en Ecuador",
            None,
            "3, 5, 8, 10 (5 por CDI; 3 y 8 solo CDI con China)",
        ),
        _renta(
            "505",
            "Pago a no residentes - rendimientos financieros",
            None,
            "3, 5, 8, 10, 15, 25 (5, 10 y 15 por CDI; 3 y 8 solo CDI con China)",
        ),
        _renta(
            "509",
            "Pago a no residentes - cánones, derechos de autor, marcas, patentes y similares",
            None,
            "3, 5, 8, 10, 15, 25, 37 (5, 10 y 15 por CDI; 3 y 8 solo CDI con China)",
        ),
        _renta(
            "510",
            "Pago a no residentes - otras ganancias de capital distintas de enajenación de derechos representativos de capital",
            None,
            "0, 25, 37",
        ),
        _renta(
            "511",
            "Pago a no residentes - servicios profesionales independientes",
            None,
            "0, 25, 37",
        ),
        _renta(
            "512", "Pago a no residentes - servicios profesionales dependientes", None, "0, 25, 37"
        ),
        _renta("514", "Pago a no residentes - participación de consejeros", None, "25 o 37"),
        _renta(
            "515",
            "Pago a no residentes - artistas y relacionados a organización, producción y espectáculos artísticos y culturales en Ecuador",
            None,
            "15, 25, 37 (art. 39.3 LRTI y NAC-DGERCGC24-00000008)",
        ),
        _renta(
            "516", "Pago a no residentes - pensiones", None, "0, 25, 37 (0 por casuística de CDI)"
        ),
        _renta("517", "Pago a no residentes - reembolso de gastos", None, "0 al 37"),
        _renta(
            "518",
            "Pago a no residentes - funciones públicas",
            None,
            "0, 25, 37 (0 por casuística de CDI)",
        ),
        _renta("519", "Pago a no residentes - estudiantes", None, "25 o 37"),
        _renta(
            "521",
            "Pago a no residentes - enajenación de derechos representativos de capital u otros derechos de sociedades",
            None,
            "0, 10 (0 por casuística de CDI)",
        ),
        _renta(
            "525",
            "Pago a no residentes - donaciones en dinero (impuesto a las donaciones)",
            None,
            "según art. 36 LRTI literal d)",
        ),
        _renta("303A", "Servicios profesionales prestados por sociedades residentes", 5),
        _renta(
            "304A",
            "Comisiones y demás pagos por servicios predomina intelecto no relacionados con el título profesional",
            10,
        ),
        _renta(
            "304B",
            "Pagos a notarios y registradores de la propiedad y mercantil por sus actividades ejercidas como tales",
            10,
        ),
        _renta(
            "304C",
            "Pagos a deportistas, entrenadores, árbitros, miembros del cuerpo técnico por sus actividades ejercidas como tales",
            10,
        ),
        _renta("304D", "Pagos a artistas por sus actividades ejercidas como tales", 10),
        _renta("304E", "Honorarios y demás pagos por servicios de docencia", 10),
        _renta(
            "312A",
            "Compras al productor de bienes de origen bioacuático, forestal y los descritos en el art. 27.1 de LRTI",
            1,
        ),
        _renta(
            "312C",
            "Compras al comercializador de bienes de origen bioacuático, forestal y los descritos en el art. 27.1 de LRTI",
            "1.75",
        ),
        _renta(
            "314A",
            "Regalías por concepto de franquicias de acuerdo al Código INGENIOS (COESCCI) - pago a personas naturales",
            10,
        ),
        _renta(
            "314B",
            "Cánones, derechos de autor, marcas, patentes y similares de acuerdo al Código INGENIOS (COESCCI) - pago a personas naturales",
            10,
        ),
        _renta(
            "314C",
            "Regalías por concepto de franquicias de acuerdo al Código INGENIOS (COESCCI) - pago a sociedades",
            10,
        ),
        _renta(
            "314D",
            "Cánones, derechos de autor, marcas, patentes y similares de acuerdo al Código INGENIOS (COESCCI) - pago a sociedades",
            10,
        ),
        _renta("323A", "Rendimientos financieros depósitos cuenta corriente", 3),
        _renta("323E", "Rendimientos financieros depósito a plazo fijo gravados", 3),
        _renta("323F", "Rendimientos financieros operaciones de reporto - repos", 3),
        _renta(
            "323G", "Inversiones (captaciones) rendimientos distintos de aquellos pagados a IFIs", 3
        ),
        _renta("323H", "Rendimientos financieros obligaciones", 3),
        _renta("323I", "Rendimientos financieros bonos convertibles en acciones", 3),
        _renta(
            "323M",
            "Rendimientos financieros: inversiones en títulos valores en renta fija gravados",
            3,
        ),
        _renta(
            "323N",
            "Rendimientos financieros: inversiones en títulos valores en renta fija exentos",
            0,
        ),
        _renta(
            "323O",
            "Intereses y demás rendimientos financieros pagados a bancos y otras entidades sometidas al control de la Superintendencia de Bancos y de la Economía Popular y Solidaria",
            0,
        ),
        _renta(
            "323P",
            "Intereses pagados por entidades del sector público a favor de sujetos pasivos",
            3,
        ),
        _renta("323Q", "Otros intereses y rendimientos financieros gravados", 3),
        _renta("323R", "Otros intereses y rendimientos financieros exentos", 0),
        _renta(
            "323S",
            "Pagos y créditos en cuenta efectuados por el BCE y los depósitos centralizados de valores, como intermediarios, a IFIs por cuenta de otras personas naturales y sociedades",
            3,
        ),
        _renta("323T", "Rendimientos financieros originados en la deuda pública ecuatoriana", 0),
        _renta(
            "323U",
            "Rendimientos financieros originados en títulos valores de obligaciones de 360 días o más para proyectos públicos en asociación público-privada",
            0,
        ),
        _renta(
            "324A",
            "Intereses en operaciones de crédito entre instituciones del sistema financiero y entidades de economía popular y solidaria",
            2,
        ),
        _renta(
            "324B",
            "Inversiones entre instituciones del sistema financiero y entidades de economía popular y solidaria",
            2,
        ),
        _renta(
            "324C",
            "Pagos y créditos en cuenta efectuados por el BCE y los depósitos centralizados de valores, como intermediarios, a IFIs por cuenta de otras IFIs",
            2,
        ),
        _renta(
            "3250",
            "Dividendos exentos (por no llegar a franja exenta o beneficio de otras leyes)",
            0,
        ),
        _renta(
            "325A",
            "Préstamos accionistas, beneficiarios o partícipes residentes o establecidos en el Ecuador",
            25,
        ),
        _renta("332B", "Compra de bienes inmuebles", 0),
        _renta("332C", "Transporte público de pasajeros", 0),
        _renta(
            "332D",
            "Pagos en el país por transporte de pasajeros o transporte internacional de carga, a compañías nacionales o extranjeras de aviación o marítimas",
            0,
        ),
        _renta(
            "332E",
            "Valores entregados por las cooperativas de transporte a sus socios",
            None,
            _TRANSPORTE,
        ),
        _renta(
            "332F", "Compraventa de divisas distintas al dólar de los Estados Unidos de América", 0
        ),
        _renta("332G", "Pagos con tarjeta de crédito", 0),
        _renta(
            "332H",
            "Pago al exterior tarjeta de crédito reportada por la emisora de tarjeta de crédito, solo recap",
            0,
        ),
        _renta("332I", "Pago a través de convenio de débito (clientes IFIs)", 0),
        _renta("343A", "Energía eléctrica", 2),
        _renta(
            "343B",
            "Actividades de construcción de obra material inmueble, urbanización, lotización o actividades similares",
            2,
        ),
        _renta("343C", "Recepción de botellas plásticas no retornables de PET", 2),
        _renta("3440", "Otras retenciones aplicables el 3%", 3),
        _renta(
            "344A",
            "Pago local tarjeta de crédito/débito reportada por la emisora de tarjeta de crédito / entidades del sistema financiero / sistemas auxiliares de pago",
            2,
        ),
        _renta("344B", "Adquisición de sustancias minerales dentro del territorio nacional", 2),
        _renta(
            "346A",
            "Otras ganancias de capital distintas de enajenación de derechos representativos de capital",
            None,
            "varios porcentajes",
        ),
        _renta(
            "346B",
            "Donaciones en dinero - impuesto a las donaciones",
            None,
            "conforme art. 36 LRTI literal d)",
        ),
        _renta(
            "346C",
            "Retención a cargo del propio sujeto pasivo por la producción y/o comercialización de minerales y otros bienes",
            None,
            "0 a 10 (NAC-DGERCGC16-00000217 y reformas)",
        ),
        _renta(
            "346D",
            "Retención a cargo del propio sujeto pasivo por la comercialización de productos forestales",
            None,
            "0 o 10",
        ),
        _renta(
            "3480",
            "Impuesto a la renta único sobre los ingresos percibidos por los operadores de pronósticos deportivos",
            15,
        ),
        _renta(
            "3481",
            "Autorretenciones sociedades grandes contribuyentes",
            None,
            "varios porcentajes (NAC-DGERCGC24-00000024 y reformas)",
        ),
        _renta(
            "3482",
            "Comisiones a sociedades, nacionales o extranjeras residentes y establecimientos permanentes domiciliados en el país",
            5,
        ),
        _renta(
            "501A",
            "Pago a no residentes - servicios técnicos, administrativos o de consultoría y regalías",
            None,
            "3, 5, 8, 10, 15, 25, 37 (3 y 8 solo regalías bajo CDI con China)",
        ),
        _renta(
            "504A",
            "Dividendos a sociedades con beneficiario efectivo persona natural residente en el Ecuador",
            None,
            "3, 5, 8, 10, 12 (5 y 10 por CDI; 3 y 8 solo CDI con China)",
        ),
        _renta(
            "504B",
            "Dividendos a no residentes incumpliendo el deber de informar la composición societaria",
            None,
            "3, 5, 8, 10, 14 (5 y 10 por CDI; 3 y 8 solo CDI con China)",
        ),
        _renta(
            "504C",
            "Dividendos a residentes o establecidos en paraísos fiscales o regímenes de menor imposición (con beneficiario persona natural residente en Ecuador)",
            None,
            "3, 5, 8, 10, 14 (5 y 10 por CDI; 3 y 8 solo CDI con China)",
        ),
        _renta(
            "504D",
            "Dividendos a fideicomisos o establecidos en paraísos fiscales o regímenes de menor imposición (con beneficiario persona natural residente en Ecuador)",
            None,
            "3, 5, 8, 10, 14 (5 y 10 por CDI; 3 y 8 solo CDI con China)",
        ),
        _renta(
            "504E",
            "Pago a no residentes - anticipo dividendos (no domiciliada en paraísos fiscales o regímenes de menor imposición)",
            25,
        ),
        _renta(
            "504F",
            "Pago a no residentes - anticipo dividendos (domiciliadas en paraísos fiscales o regímenes de menor imposición)",
            25,
        ),
        _renta(
            "504G",
            "Pago a no residentes - préstamos accionistas, beneficiarios o partícipes (no domiciliadas en paraísos fiscales o regímenes de menor imposición)",
            25,
        ),
        _renta(
            "504H",
            "Pago a no residentes - préstamos accionistas, beneficiarios o partícipes (domiciliadas en paraísos fiscales o regímenes de menor imposición)",
            25,
        ),
        _renta(
            "504I",
            "Pago a no residentes - préstamos no comerciales a partes relacionadas (no domiciliadas en paraísos fiscales o regímenes de menor imposición)",
            25,
        ),
        _renta(
            "504J",
            "Pago a no residentes - préstamos no comerciales a partes relacionadas (domiciliadas en paraísos fiscales o regímenes de menor imposición)",
            25,
        ),
        _renta(
            "505A",
            "Pago a no residentes - intereses de créditos de instituciones financieras del exterior",
            None,
            "0, 3, 5, 8, 10, 15, 25 (CDI; 0 o 25 art. 13 LRTI)",
        ),
        _renta(
            "505B",
            "Pago a no residentes - intereses de créditos de gobierno a gobierno",
            None,
            "0, 3, 5, 8, 10, 15, 25 (CDI; 0 o 25 art. 13 LRTI)",
        ),
        _renta(
            "505C",
            "Pago a no residentes - intereses de créditos de organismos multilaterales",
            None,
            "0, 3, 5, 8, 10, 15, 25 (CDI; 0 o 25 art. 13 LRTI)",
        ),
        _renta(
            "505D",
            "Pago a no residentes - intereses por financiamiento de proveedores externos",
            None,
            "3, 5, 8, 10, 15, 25 (CDI)",
        ),
        _renta(
            "505E",
            "Pago a no residentes - intereses de otros créditos externos",
            None,
            "3, 5, 8, 10, 15, 25 (CDI)",
        ),
        _renta(
            "505F",
            "Pago a no residentes - otros intereses y rendimientos financieros",
            None,
            "3, 5, 8, 10, 15, 25 (CDI)",
        ),
        _renta(
            "509A",
            "Pago a no residentes - regalías por concepto de franquicias",
            None,
            "3, 5, 8, 10, 15, 25, 37 (CDI)",
        ),
        _renta("513A", "Pago a no residentes - deportistas", None, "0, 25, 37"),
        _renta(
            "520A",
            "Pago a no residentes - pago a proveedores de servicios hoteleros y turísticos en el exterior",
            None,
            "25 o 37",
        ),
        _renta(
            "520B",
            "Pago a no residentes - arrendamientos mercantil internacional",
            None,
            "0, 25, 37",
        ),
        _renta(
            "520D",
            "Pago a no residentes - comisiones por exportaciones y por promoción de turismo receptivo",
            None,
            "0, 25, 37",
        ),
        _renta(
            "520E",
            "Pago a no residentes - por las empresas de transporte marítimo o aéreo y por empresas pesqueras de alta mar, por su actividad",
            0,
        ),
        _renta(
            "520F",
            "Pago a no residentes - por las agencias internacionales de prensa",
            None,
            "0, 25, 37",
        ),
        _renta(
            "520G",
            "Pago a no residentes - contratos de fletamento de naves para empresas de transporte aéreo o marítimo internacional",
            None,
            "0, 25, 37",
        ),
        _renta(
            "523A",
            "Pago a no residentes - seguros y reaseguros (primas y cesiones)",
            None,
            "0, 25, 37",
        ),
        _renta("323B1", "Rendimientos financieros depósitos cuenta de ahorros sociedades", 3),
        _renta("323E2", "Rendimientos financieros depósito a plazo fijo exentos", 0),
    )
}

VIGENCIA_RETENCIONES_RENTA = "2026-08-01"


def codigo_retencion(impuesto: ImpuestoRetencion | str, codigo: str) -> CodigoRetencion:
    """Fila del catálogo para ``(codigo, codigoRetencion)`` de una ``retencion``."""
    impuesto = ImpuestoRetencion(str(impuesto))
    tabla = {
        ImpuestoRetencion.RENTA: RETENCIONES_RENTA,
        ImpuestoRetencion.IVA: RETENCIONES_IVA,
        ImpuestoRetencion.ISD: RETENCIONES_ISD,
    }[impuesto]
    try:
        return tabla[str(codigo)]
    except KeyError:
        raise KeyError(
            f"Código de retención {codigo!r} desconocido para {impuesto.nombre}"
        ) from None
