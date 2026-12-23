"""Tipos y modelos compartidos por todos los comprobantes (pydantic v2).

Convenciones:

- Campos en snake_case en español, con el mismo nombre que la etiqueta XML
  siempre que sea posible (``razon_social`` -> ``razonSocial``).
- Montos como ``Decimal`` redondeados a 2 decimales con ROUND_HALF_UP; cantidades
  y precios unitarios admiten hasta 6 decimales.
- Fechas como ``date``; se aceptan también ``dd/mm/aaaa`` e ISO ``aaaa-mm-dd``.
- Los totales se calculan solos si no se envían; si se envían, se comprueba que
  cuadren (tolerancia 0.01) y en caso contrario la validación falla.

Modo estricto y modo lectura
----------------------------
Por defecto los modelos validan para EMITIR (modo estricto): reglas de negocio,
totales que cuadran, consumidor final, etc. Al LEER un XML ajeno ya autorizado
por el SRI esas reglas no deben bloquear, así que el lector valida con
``model_validate(datos, context={"estricto": False})``: se completan los
valores que falten pero se respeta lo que el XML declara.
"""

from __future__ import annotations

import datetime as dt
from collections import OrderedDict
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

from sri_docs_ec.catalogos.formas_pago import FORMA_PAGO_EFECTIVO, FORMAS_PAGO
from sri_docs_ec.catalogos.identificacion import (
    IDENTIFICACION_CONSUMIDOR_FINAL,
    RAZON_SOCIAL_CONSUMIDOR_FINAL,
    TipoIdentificacion,
)
from sri_docs_ec.catalogos.impuestos import TARIFAS_IVA, CodigoImpuesto
from sri_docs_ec.catalogos.leyendas import (
    CAMPO_ARTESANO_CALIFICADO,
    CAMPO_GRAN_CONTRIBUYENTE,
    CAMPO_REGIMEN_GENERAL,
    TEXTO_REGIMEN_GENERAL,
    RegimenRimpe,
    numero_agente_retencion,
)
from sri_docs_ec.validaciones.identificacion import coherente_con_tipo, validar_ruc
from sri_docs_ec.validaciones.negocio import MAX_DETALLES_ADICIONALES, iguales, redondear

# --------------------------------------------------------------------------
# Contexto de validación
# --------------------------------------------------------------------------

CONTEXTO_LECTURA = {"estricto": False}


def es_estricto(info: ValidationInfo | None) -> bool:
    """True salvo que la validación corra con ``context={"estricto": False}``."""
    if info is None or not info.context:
        return True
    return bool(info.context.get("estricto", True))


# --------------------------------------------------------------------------
# Tipos anotados
# --------------------------------------------------------------------------


_MAX_DIGITOS = 18  # el número más largo que admite el XSD (cantidad y precioUnitario)


def _a_decimal(valor: Any) -> Any:
    if isinstance(valor, float):
        # str() evita el ruido binario: 0.1 -> "0.1", no "0.1000000000000000055"
        valor = Decimal(str(valor))
    elif isinstance(valor, int | str):
        try:
            valor = Decimal(str(valor).strip().replace(",", "."))
        except InvalidOperation:
            raise ValueError(f"No es un número: {valor!r}") from None
    if isinstance(valor, Decimal) and valor.adjusted() >= _MAX_DIGITOS:
        raise ValueError(f"Número demasiado grande: caben hasta {_MAX_DIGITOS} dígitos")
    return valor


def _redondear_2(valor: Decimal) -> Decimal:
    return redondear(valor, 2)


def _max_6_decimales(valor: Decimal, info: ValidationInfo) -> Decimal:
    if valor != valor.quantize(Decimal("0.000001")):
        if es_estricto(info):
            raise ValueError("Admite como máximo 6 decimales")
        valor = redondear(valor, 6)  # al leer un XML ajeno se redondea, no se rechaza
    # Enteros sin decimales de relleno ("10", no "10.000000"). No se usa normalize():
    # Decimal("10").normalize() es "1E+1" y así saldría en el JSON.
    return valor.quantize(Decimal(1)) if valor == valor.to_integral() else valor


Monto = Annotated[Decimal, BeforeValidator(_a_decimal), AfterValidator(_redondear_2)]
MontoPositivo = Annotated[Monto, Field(ge=0)]
Cantidad = Annotated[Decimal, BeforeValidator(_a_decimal), AfterValidator(_max_6_decimales)]
Porcentaje = Annotated[Decimal, BeforeValidator(_a_decimal), Field(ge=0, le=100)]

Texto300 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Texto300Opcional = (
    Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)] | None
)
Codigo25 = (
    Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=25)] | None
)
NumeroComprobante = Annotated[str, StringConstraints(pattern=r"^\d{3}-\d{3}-\d{9}$")]


def _a_fecha(valor: Any) -> Any:
    if valor is None or isinstance(valor, dt.date) and not isinstance(valor, dt.datetime):
        return valor
    if isinstance(valor, dt.datetime):
        return valor.date()
    if isinstance(valor, str):
        texto = valor.strip()
        for formato in ("%d/%m/%Y", "%Y-%m-%d"):
            try:
                return dt.datetime.strptime(texto[:10], formato).date()
            except ValueError:
                continue
        raise ValueError(f"Fecha inválida {valor!r}: use dd/mm/aaaa o aaaa-mm-dd")
    return valor


Fecha = Annotated[dt.date, BeforeValidator(_a_fecha)]


def _serie(valor: Any) -> Any:
    """``1`` -> ``'001'``."""
    if isinstance(valor, int):
        return f"{valor:03d}"
    if isinstance(valor, str) and valor.strip().isdigit():
        return valor.strip().zfill(3)
    return valor


Serie = Annotated[str, BeforeValidator(_serie), StringConstraints(pattern=r"^\d{3}$")]


def _si_no(valor: Any) -> Any:
    if isinstance(valor, str):
        texto = valor.strip().upper()
        if texto in ("SI", "SÍ", "S", "TRUE", "1"):
            return True
        if texto in ("NO", "N", "FALSE", "0", ""):
            return False
    return valor


SiNo = Annotated[bool, BeforeValidator(_si_no)]


class ModeloSRI(BaseModel):
    """Base de todos los modelos: rechaza campos desconocidos y recorta espacios."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        populate_by_name=True,
    )


# --------------------------------------------------------------------------
# Bloques comunes
# --------------------------------------------------------------------------


class CampoAdicional(ModeloSRI):
    """``<campoAdicional nombre="...">valor</campoAdicional>`` (máximo 15 por comprobante)."""

    nombre: Texto300
    valor: Texto300


class DetalleAdicional(ModeloSRI):
    """``<detAdicional nombre="..." valor="..."/>`` (máximo 3 por línea)."""

    nombre: Texto300
    valor: Texto300


class Emisor(ModeloSRI):
    """Datos del contribuyente que emite (``infoTributaria`` + leyendas tributarias)."""

    ruc: str
    razon_social: Texto300
    nombre_comercial: Texto300Opcional = None
    dir_matriz: Texto300
    dir_establecimiento: Texto300Opcional = None
    contribuyente_especial: (
        Annotated[str, StringConstraints(min_length=3, max_length=13, pattern=r"^[A-Za-z0-9]*$")]
        | None
    ) = None
    obligado_contabilidad: SiNo = False
    # Número de resolución de agente de retención (se normaliza a dígitos sin ceros a la izquierda).
    agente_retencion: str | None = None
    regimen_rimpe: RegimenRimpe | None = None
    # Resolución de gran contribuyente (anexo 24): va como campoAdicional.
    gran_contribuyente: str | None = None
    # Número de calificación artesanal; "SI" si no se conoce el número.
    artesano_calificado: str | None = None
    regimen_general: bool = False

    @field_validator("ruc")
    @classmethod
    def _ruc_valido(cls, v: str, info: ValidationInfo) -> str:
        v = v.strip()
        resultado = validar_ruc(v)
        if not resultado and es_estricto(info):
            raise ValueError(resultado.mensaje)
        return v

    @field_validator("agente_retencion")
    @classmethod
    def _agente(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is None or str(v).strip() == "":
            return None
        numero = numero_agente_retencion(v)
        if numero is None:
            if es_estricto(info):
                raise ValueError(
                    f"Resolución de agente de retención inválida: {v!r} (máximo 8 dígitos)"
                )
            return str(v).strip()
        return numero

    @model_validator(mode="after")
    def _rimpe_que_admite_el_xsd(self, info: ValidationInfo) -> Emisor:
        # El XSD vigente solo admite el literal de emprendedor; emitir con el de negocio
        # popular fallaría más tarde con un ErrorXSD poco claro. Al leer XML se tolera.
        if es_estricto(info) and self.regimen_rimpe is RegimenRimpe.NEGOCIO_POPULAR:
            raise ValueError(
                "El XSD vigente del SRI no admite la leyenda de negocio popular "
                f"({self.regimen_rimpe.leyenda!r}); use regimen_rimpe='emprendedor' "
                "(leyenda 'CONTRIBUYENTE RÉGIMEN RIMPE') o déjelo vacío"
            )
        return self

    @property
    def leyenda_rimpe(self) -> str | None:
        return self.regimen_rimpe.leyenda if self.regimen_rimpe else None

    @property
    def obligado_contabilidad_xml(self) -> str:
        return "SI" if self.obligado_contabilidad else "NO"

    def campos_adicionales(self) -> list[CampoAdicional]:
        """Leyendas del emisor que viajan como ``campoAdicional`` (van primero en infoAdicional)."""
        campos: list[CampoAdicional] = []
        if self.gran_contribuyente:
            campos.append(
                CampoAdicional(nombre=CAMPO_GRAN_CONTRIBUYENTE, valor=self.gran_contribuyente)
            )
        if self.artesano_calificado:
            campos.append(
                CampoAdicional(nombre=CAMPO_ARTESANO_CALIFICADO, valor=self.artesano_calificado)
            )
        if self.regimen_general:
            campos.append(CampoAdicional(nombre=CAMPO_REGIMEN_GENERAL, valor=TEXTO_REGIMEN_GENERAL))
        return campos


class Persona(ModeloSRI):
    """Comprador, proveedor, sujeto retenido o destinatario."""

    tipo_identificacion: TipoIdentificacion
    identificacion: Annotated[str, StringConstraints(min_length=1, max_length=20)]
    razon_social: Texto300
    direccion: Texto300Opcional = None
    email: Annotated[str, StringConstraints(max_length=300)] | None = None
    telefono: Annotated[str, StringConstraints(max_length=300)] | None = None

    @model_validator(mode="after")
    def _coherencia(self, info: ValidationInfo) -> Persona:
        if es_estricto(info):
            ok, mensaje = coherente_con_tipo(self.identificacion, self.tipo_identificacion)
            if not ok:
                raise ValueError(mensaje)
        return self

    @property
    def es_consumidor_final(self) -> bool:
        return self.identificacion == IDENTIFICACION_CONSUMIDOR_FINAL

    @classmethod
    def consumidor_final(cls) -> Persona:
        return cls(
            tipo_identificacion=TipoIdentificacion.CONSUMIDOR_FINAL,
            identificacion=IDENTIFICACION_CONSUMIDOR_FINAL,
            razon_social=RAZON_SOCIAL_CONSUMIDOR_FINAL,
        )

    def campos_adicionales(self) -> list[CampoAdicional]:
        """EMAIL, TELEFONO y DIRECCION como ``campoAdicional`` (práctica habitual en el RIDE)."""
        campos = []
        if self.email:
            campos.append(CampoAdicional(nombre="EMAIL", valor=self.email))
        if self.telefono:
            campos.append(CampoAdicional(nombre="TELEFONO", valor=self.telefono))
        if self.direccion:
            campos.append(CampoAdicional(nombre="DIRECCION", valor=self.direccion))
        return campos


class Impuesto(ModeloSRI):
    """``<impuesto>`` de una línea: IVA, ICE o IRBPNR.

    Para IVA basta ``codigo_porcentaje`` y ``base_imponible``: la tarifa sale de
    la tabla 17 y el valor se calcula. Si se envían, se comprueba que cuadren.
    """

    codigo: CodigoImpuesto = CodigoImpuesto.IVA
    codigo_porcentaje: Annotated[
        str, StringConstraints(min_length=1, max_length=4, pattern=r"^\d+$")
    ]
    tarifa: Porcentaje | None = None
    base_imponible: MontoPositivo
    valor: MontoPositivo | None = None

    @model_validator(mode="after")
    def _completar(self, info: ValidationInfo) -> Impuesto:
        estricto = es_estricto(info)
        if self.codigo is CodigoImpuesto.IVA:
            tarifa_catalogo = TARIFAS_IVA.get(self.codigo_porcentaje)
            if tarifa_catalogo is None:
                if estricto:
                    raise ValueError(
                        f"codigoPorcentaje de IVA desconocido: {self.codigo_porcentaje!r}"
                    )
            elif tarifa_catalogo.porcentaje is None:
                # IVA diferenciado: la tarifa la declara cada línea.
                if self.tarifa is None and estricto:
                    raise ValueError(
                        f"El codigoPorcentaje {self.codigo_porcentaje} "
                        f"({tarifa_catalogo.nombre}) exige indicar la tarifa"
                    )
            elif self.tarifa is None:
                self.tarifa = tarifa_catalogo.porcentaje
            elif self.tarifa != tarifa_catalogo.porcentaje and estricto:
                raise ValueError(
                    f"La tarifa {self.tarifa}% no corresponde al codigoPorcentaje "
                    f"{self.codigo_porcentaje} ({tarifa_catalogo.porcentaje}%)"
                )
            if self.tarifa is not None:
                esperado = redondear(self.base_imponible * self.tarifa / 100)
                if self.valor is None:
                    self.valor = esperado
                elif estricto and not iguales(self.valor, esperado):
                    raise ValueError(
                        f"valor de IVA {self.valor} no corresponde a "
                        f"{self.base_imponible} × {self.tarifa}% = {esperado}"
                    )
        if estricto and (self.tarifa is None or self.valor is None):
            raise ValueError(f"tarifa y valor son obligatorios para {self.codigo.nombre}")
        if self.valor is None:
            self.valor = Decimal("0.00")
        return self

    @classmethod
    def iva(cls, codigo_porcentaje: str, base_imponible: Decimal | str | int) -> Impuesto:
        return cls(
            codigo=CodigoImpuesto.IVA,
            codigo_porcentaje=str(codigo_porcentaje),
            base_imponible=base_imponible,
        )


class TotalImpuesto(ModeloSRI):
    """``<totalImpuesto>`` de la cabecera: agregado por (codigo, codigoPorcentaje)."""

    codigo: CodigoImpuesto
    codigo_porcentaje: Annotated[
        str, StringConstraints(min_length=1, max_length=4, pattern=r"^\d+$")
    ]
    tarifa: Porcentaje | None = None
    descuento_adicional: MontoPositivo | None = None
    base_imponible: MontoPositivo
    valor: MontoPositivo
    valor_devolucion_iva: MontoPositivo | None = None

    @model_validator(mode="after")
    def _tarifa_iva(self) -> TotalImpuesto:
        # Muchos XML omiten <tarifa> en la cabecera; para IVA se completa de la tabla 17.
        if self.tarifa is None and self.codigo is CodigoImpuesto.IVA:
            fila = TARIFAS_IVA.get(self.codigo_porcentaje)
            if fila is not None:
                self.tarifa = fila.porcentaje
        return self

    @property
    def llave(self) -> tuple[str, str]:
        return (self.codigo.value, self.codigo_porcentaje)


def agregar_impuestos(impuestos: list[Impuesto]) -> list[TotalImpuesto]:
    """Suma las líneas por (codigo, codigoPorcentaje) conservando el orden de aparición."""
    acumulado: OrderedDict[tuple[str, str], TotalImpuesto] = OrderedDict()
    for imp in impuestos:
        llave = (imp.codigo.value, imp.codigo_porcentaje)
        if llave in acumulado:
            total = acumulado[llave]
            total.base_imponible = redondear(total.base_imponible + imp.base_imponible)
            total.valor = redondear(total.valor + (imp.valor or 0))
        else:
            acumulado[llave] = TotalImpuesto(
                codigo=imp.codigo,
                codigo_porcentaje=imp.codigo_porcentaje,
                tarifa=imp.tarifa,
                base_imponible=imp.base_imponible,
                valor=imp.valor or Decimal(0),
            )
    return list(acumulado.values())


class Pago(ModeloSRI):
    """``<pago>``: forma de pago de la tabla 24 con su total y plazo opcional."""

    forma_pago: Annotated[str, StringConstraints(pattern=r"^\d{2}$")] = FORMA_PAGO_EFECTIVO
    total: MontoPositivo
    plazo: Annotated[Decimal, BeforeValidator(_a_decimal), Field(ge=0)] | None = None
    unidad_tiempo: Annotated[str, StringConstraints(min_length=1, max_length=10)] | None = None

    @field_validator("forma_pago")
    @classmethod
    def _forma(cls, v: str, info: ValidationInfo) -> str:
        if v not in FORMAS_PAGO and es_estricto(info):
            raise ValueError(f"Forma de pago desconocida (tabla 24): {v!r}")
        return v

    @model_validator(mode="after")
    def _plazo(self, info: ValidationInfo) -> Pago:
        if es_estricto(info) and (self.plazo is None) != (self.unidad_tiempo is None):
            raise ValueError("plazo y unidad_tiempo van juntos")
        return self


class DetalleBase(ModeloSRI):
    """Línea de factura, nota de crédito o liquidación.

    ``codigo_principal``/``codigo_auxiliar`` se escriben como ``codigoInterno``/
    ``codigoAdicional`` en la nota de crédito y la guía (mismo significado).
    """

    codigo_principal: Codigo25 = None
    codigo_auxiliar: Codigo25 = None
    descripcion: Texto300
    unidad_medida: Annotated[str, StringConstraints(min_length=1, max_length=50)] | None = None
    cantidad: Annotated[Cantidad, Field(ge=0)]
    precio_unitario: Annotated[Cantidad, Field(ge=0)]
    precio_sin_subsidio: Annotated[Cantidad, Field(ge=0)] | None = None
    descuento: MontoPositivo = Decimal("0.00")
    precio_total_sin_impuesto: MontoPositivo | None = None
    detalles_adicionales: list[DetalleAdicional] = Field(
        default_factory=list, max_length=MAX_DETALLES_ADICIONALES
    )
    impuestos: list[Impuesto] = Field(default_factory=list)

    @model_validator(mode="after")
    def _totales(self, info: ValidationInfo) -> DetalleBase:
        estricto = es_estricto(info)
        if estricto and self.cantidad <= 0:
            raise ValueError("La cantidad debe ser mayor que cero")
        if estricto and not self.impuestos:
            raise ValueError("Cada línea necesita al menos un impuesto")
        esperado = redondear(self.cantidad * self.precio_unitario - self.descuento)
        if self.precio_total_sin_impuesto is None:
            if estricto and esperado < 0:
                raise ValueError("El descuento supera el valor de la línea")
            self.precio_total_sin_impuesto = max(esperado, Decimal("0.00"))
        elif estricto and not iguales(self.precio_total_sin_impuesto, esperado):
            raise ValueError(
                f"precioTotalSinImpuesto {self.precio_total_sin_impuesto} no corresponde a "
                f"{self.cantidad} × {self.precio_unitario} - {self.descuento} = {esperado}"
            )
        return self

    @property
    def total_impuestos(self) -> Decimal:
        return redondear(sum((i.valor or 0 for i in self.impuestos), Decimal(0)))

    @classmethod
    def simple(
        cls,
        descripcion: str,
        cantidad: Decimal | str | int,
        precio_unitario: Decimal | str | int,
        codigo_porcentaje_iva: str,
        codigo_principal: str | None = None,
        descuento: Decimal | str | int = 0,
    ):
        """Línea con un solo impuesto IVA calculado a partir de la tarifa."""
        base = redondear(
            Decimal(str(cantidad)) * Decimal(str(precio_unitario)) - Decimal(str(descuento))
        )
        return cls(
            codigo_principal=codigo_principal,
            descripcion=descripcion,
            cantidad=cantidad,
            precio_unitario=precio_unitario,
            descuento=descuento,
            impuestos=[Impuesto.iva(codigo_porcentaje_iva, base)],
        )

    @classmethod
    def con_iva_incluido(
        cls,
        descripcion: str,
        cantidad: Decimal | str | int,
        precio_final: Decimal | str | int,
        codigo_porcentaje_iva: str,
        codigo_principal: str | None = None,
        descuento_final: Decimal | str | int = 0,
    ):
        """Línea a partir del precio que paga el cliente, con el IVA dentro.

        1. Importe = cantidad × precio final − descuento, en centavos.
        2. Base = importe ÷ (1 + tarifa), en centavos.
        3. IVA = base × tarifa, en centavos (la regla del SRI, en :class:`Impuesto`).
        4. Total de la línea = base + IVA.

        El total casi siempre es el importe, pero no siempre: con el 15 %, una línea de 0,50 da
        base 0,43 e IVA 0,06, y cobra 0,49. Vale el calculado. El precio unitario del XML es la
        base entre la cantidad, con hasta seis decimales; el descuento queda dentro de él
        (docs/punto_emision/venta.md, sección 4). Con miles de unidades seis decimales pueden
        no alcanzar para que la línea cuadre: entonces el precio se redondea hacia arriba y lo
        que sobra, unos centavos, va como ``descuento``.
        """
        tarifa = TARIFAS_IVA.get(str(codigo_porcentaje_iva))
        if tarifa is None or tarifa.porcentaje is None:
            raise ValueError(
                f"codigoPorcentaje de IVA {codigo_porcentaje_iva!r}: hace falta una tarifa fija"
            )
        cantidad_d = Decimal(str(cantidad))
        if cantidad_d <= 0:
            raise ValueError("La cantidad debe ser mayor que cero")
        importe = redondear(cantidad_d * Decimal(str(precio_final)) - Decimal(str(descuento_final)))
        if importe < 0:
            raise ValueError("El descuento supera el valor de la línea")
        base = redondear(importe / (1 + tarifa.porcentaje / 100))
        unitario = redondear(base / cantidad_d, 6)
        sobra = redondear(cantidad_d * unitario) - base
        if sobra:
            unitario = (base / cantidad_d).quantize(Decimal("0.000001"), rounding=ROUND_CEILING)
            sobra = redondear(cantidad_d * unitario) - base
        return cls(
            codigo_principal=codigo_principal,
            descripcion=descripcion,
            cantidad=cantidad_d,
            precio_unitario=unitario,
            descuento=sobra,
            precio_total_sin_impuesto=base,
            impuestos=[Impuesto.iva(codigo_porcentaje_iva, base)],
        )


class Totales(ModeloSRI):
    """Resultado de :func:`calcular_totales`."""

    total_sin_impuestos: Monto
    total_descuento: Monto
    total_con_impuestos: list[TotalImpuesto]
    total_impuestos: Monto
    descuento_adicional: Monto = Decimal("0.00")

    @property
    def importe_total(self) -> Decimal:
        return redondear(self.total_sin_impuestos - self.descuento_adicional + self.total_impuestos)


def calcular_totales(
    detalles: list[DetalleBase], declarados: list[TotalImpuesto] | None = None
) -> Totales:
    """Tabla 21: subtotal = suma de líneas (con descuento aplicado); impuestos agregados.

    ``declarados`` son los ``totalImpuesto`` del comprobante, el único sitio donde va el
    ``descuentoAdicional`` del IVA. La base se declara sin él, pero el IVA se calcula con él
    restado, cuenta en el total de descuentos (ejemplos de la ficha 2.34, pp. 50 y 67) y baja
    el importe total (así son los XML autorizados; el primer ejemplo de la ficha no lo resta).
    """
    total_sin = redondear(sum((d.precio_total_sin_impuesto or 0 for d in detalles), Decimal(0)))
    total_desc = redondear(sum((d.descuento for d in detalles), Decimal(0)))
    agregados = agregar_impuestos([i for d in detalles for i in d.impuestos])
    adicional = Decimal("0.00")
    descuentos = {
        t.llave: t.descuento_adicional
        for t in declarados or []
        if t.codigo is CodigoImpuesto.IVA and t.descuento_adicional
    }
    for t in agregados:
        if descuento := descuentos.get(t.llave):
            t.descuento_adicional = descuento
            t.valor = redondear(t.valor - descuento * (t.tarifa or 0) / 100)
            adicional += descuento
    total_imp = redondear(sum((t.valor for t in agregados), Decimal(0)))
    return Totales(
        total_sin_impuestos=total_sin,
        total_descuento=total_desc + adicional,
        total_con_impuestos=agregados,
        total_impuestos=total_imp,
        descuento_adicional=adicional,
    )


def conciliar_totales(
    nombre: str, declarado: Decimal | None, calculado: Decimal, estricto: bool = True
) -> Decimal:
    """Devuelve el calculado si no se declaró; si se declaró y no cuadra, error (modo estricto)."""
    if declarado is None:
        return calculado
    if estricto and not iguales(declarado, calculado):
        raise ValueError(f"{nombre} declarado {declarado} no cuadra con el calculado {calculado}")
    return declarado


def conciliar_total_con_impuestos(
    declarados: list[TotalImpuesto] | None, calculados: list[TotalImpuesto], estricto: bool = True
) -> list[TotalImpuesto]:
    if declarados is None:
        return calculados
    if not estricto:
        return declarados
    por_llave = {t.llave: t for t in calculados}
    for t in declarados:
        calc = por_llave.get(t.llave)
        if calc is None:
            raise ValueError(f"totalImpuesto {t.llave} no aparece en las líneas")
        if t.descuento_adicional and t.codigo is not CodigoImpuesto.IVA:
            raise ValueError("descuentoAdicional solo aplica al IVA (código 2)")
        if not iguales(t.base_imponible, calc.base_imponible) or not iguales(t.valor, calc.valor):
            raise ValueError(
                f"totalImpuesto {t.llave} declarado ({t.base_imponible}, {t.valor}) no cuadra con "
                f"las líneas ({calc.base_imponible}, {calc.valor})"
            )
    if len(declarados) != len(calculados):
        raise ValueError("Faltan totalImpuesto para alguna combinación de impuesto de las líneas")
    return declarados


def pagos_por_defecto(importe_total: Decimal) -> list[Pago]:
    """Sin formas de pago declaradas se asume efectivo por el total."""
    return [Pago(forma_pago=FORMA_PAGO_EFECTIVO, total=importe_total)]


def suma_pagos(pagos: list[Pago]) -> Decimal:
    return redondear(sum((p.total for p in pagos), Decimal(0)))
