"""Generación del XML de cada comprobante a partir de su modelo.

Se construye con lxml siguiendo el orden exacto de la secuencia de cada XSD
vigente (factura 2.1.0, liquidación 1.1.0, nota de crédito 1.1.0, nota de
débito 1.0.0, guía de remisión 1.1.0, retención 2.0.0). El resultado es UTF-8
con declaración XML y saltos de línea LF, listo para validar y firmar.

Formatos (ficha 9.17): fechas ``dd/mm/aaaa``; montos con punto y 2 decimales;
cantidad y precio unitario con hasta 6 decimales (mínimo 2).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from lxml import etree

from sri_docs_ec.catalogos.comprobantes import ID_COMPROBANTE, VERSION_VIGENTE, TipoComprobante
from sri_docs_ec.modelos import (
    Comprobante,
    DetalleBase,
    Factura,
    GuiaRemision,
    LiquidacionCompra,
    NotaCredito,
    NotaDebito,
    Pago,
    Retencion,
    TotalImpuesto,
)
from sri_docs_ec.modelos.base import CampoAdicional, DetalleAdicional, Emisor, Impuesto

DECLARACION_XML = b'<?xml version="1.0" encoding="UTF-8"?>\n'


class ErrorGeneracion(ValueError):
    """El comprobante no está listo para generar XML (por ejemplo, sin clave de acceso)."""


# --------------------------------------------------------------------------
# Formato de valores
# --------------------------------------------------------------------------


def monto(valor: Decimal | int | str | None) -> str:
    """``12.5`` -> ``'12.50'``."""
    return f"{Decimal(str(valor if valor is not None else 0)):.2f}"


def cantidad(valor: Decimal | int | str) -> str:
    """Hasta 6 decimales sin ceros sobrantes, mínimo 2: ``1`` -> ``'1.00'``, ``0.1234`` -> ``'0.1234'``."""
    d = Decimal(str(valor)).normalize()
    exponente = d.as_tuple().exponent
    decimales = min(6, max(2, -exponente if isinstance(exponente, int) else 2))
    return f"{d:.{decimales}f}"


def fecha(valor: dt.date) -> str:
    return valor.strftime("%d/%m/%Y")


def si_no(valor: bool) -> str:
    return "SI" if valor else "NO"


def plazo(valor: Decimal) -> str:
    return str(int(valor)) if valor == valor.to_integral() else monto(valor)


# --------------------------------------------------------------------------
# Constructores de bloques
# --------------------------------------------------------------------------


def _sub(padre: etree._Element, tag: str, texto: str | None) -> etree._Element | None:
    """Agrega ``<tag>texto</tag>``; con ``None`` no agrega nada (elemento opcional)."""
    if texto is None:
        return None
    el = etree.SubElement(padre, tag)
    el.text = texto
    return el


def _info_tributaria(raiz: etree._Element, doc: Comprobante) -> None:
    if not doc.clave_acceso:
        raise ErrorGeneracion(
            "El comprobante no tiene clave de acceso; llame a generar_clave_acceso()"
        )
    e: Emisor = doc.emisor
    it = etree.SubElement(raiz, "infoTributaria")
    _sub(it, "ambiente", doc.ambiente.value)
    _sub(it, "tipoEmision", doc.tipo_emision.value)
    _sub(it, "razonSocial", e.razon_social)
    _sub(it, "nombreComercial", e.nombre_comercial)
    _sub(it, "ruc", e.ruc)
    _sub(it, "claveAcceso", doc.clave_acceso)
    _sub(it, "codDoc", doc.tipo.value)
    _sub(it, "estab", doc.establecimiento)
    _sub(it, "ptoEmi", doc.punto_emision)
    _sub(it, "secuencial", doc.secuencial_str)
    _sub(it, "dirMatriz", e.dir_matriz)
    _sub(it, "agenteRetencion", e.agente_retencion)
    _sub(it, "contribuyenteRimpe", e.leyenda_rimpe)


def _impuesto(padre: etree._Element, imp: Impuesto, con_tarifa: bool = True) -> None:
    el = etree.SubElement(padre, "impuesto")
    _sub(el, "codigo", imp.codigo.value)
    _sub(el, "codigoPorcentaje", imp.codigo_porcentaje)
    if con_tarifa:
        _sub(el, "tarifa", monto(imp.tarifa))
    _sub(el, "baseImponible", monto(imp.base_imponible))
    _sub(el, "valor", monto(imp.valor))


def _total_impuesto(
    padre: etree._Element, t: TotalImpuesto, con_tarifa: bool = True, con_descuento: bool = True
) -> None:
    el = etree.SubElement(padre, "totalImpuesto")
    _sub(el, "codigo", t.codigo.value)
    _sub(el, "codigoPorcentaje", t.codigo_porcentaje)
    if con_descuento and t.descuento_adicional is not None:
        _sub(el, "descuentoAdicional", monto(t.descuento_adicional))
    _sub(el, "baseImponible", monto(t.base_imponible))
    if con_tarifa and t.tarifa is not None:
        _sub(el, "tarifa", monto(t.tarifa))
    _sub(el, "valor", monto(t.valor))
    if t.valor_devolucion_iva is not None:
        _sub(el, "valorDevolucionIva", monto(t.valor_devolucion_iva))


def _pagos(padre: etree._Element, pagos: list[Pago], con_plazo: bool = True) -> None:
    if not pagos:
        return
    cont = etree.SubElement(padre, "pagos")
    for p in pagos:
        el = etree.SubElement(cont, "pago")
        _sub(el, "formaPago", p.forma_pago)
        _sub(el, "total", monto(p.total))
        if con_plazo and p.plazo is not None:
            _sub(el, "plazo", plazo(p.plazo))
            _sub(el, "unidadTiempo", p.unidad_tiempo)


def _detalles_adicionales(padre: etree._Element, adicionales: list[DetalleAdicional]) -> None:
    if not adicionales:
        return
    cont = etree.SubElement(padre, "detallesAdicionales")
    for da in adicionales:
        etree.SubElement(cont, "detAdicional", nombre=da.nombre, valor=da.valor)


def _detalle(
    padre: etree._Element,
    d: DetalleBase,
    codigo_interno: bool,
    con_unidad: bool,
    descuento_obligatorio: bool,
) -> None:
    el = etree.SubElement(padre, "detalle")
    if codigo_interno:
        _sub(el, "codigoInterno", d.codigo_principal)
        _sub(el, "codigoAdicional", d.codigo_auxiliar)
    else:
        _sub(el, "codigoPrincipal", d.codigo_principal)
        _sub(el, "codigoAuxiliar", d.codigo_auxiliar)
    _sub(el, "descripcion", d.descripcion)
    if con_unidad:
        _sub(el, "unidadMedida", d.unidad_medida)
    _sub(el, "cantidad", cantidad(d.cantidad))
    _sub(el, "precioUnitario", cantidad(d.precio_unitario))
    if con_unidad and d.precio_sin_subsidio is not None:
        _sub(el, "precioSinSubsidio", cantidad(d.precio_sin_subsidio))
    if descuento_obligatorio or d.descuento:
        _sub(el, "descuento", monto(d.descuento))
    _sub(el, "precioTotalSinImpuesto", monto(d.precio_total_sin_impuesto))
    _detalles_adicionales(el, d.detalles_adicionales)
    imps = etree.SubElement(el, "impuestos")
    for imp in d.impuestos:
        _impuesto(imps, imp)


def _info_adicional(raiz: etree._Element, campos: list[CampoAdicional]) -> None:
    if not campos:
        return
    cont = etree.SubElement(raiz, "infoAdicional")
    for c in campos:
        el = etree.SubElement(cont, "campoAdicional", nombre=c.nombre)
        el.text = c.valor


def _raiz(doc: Comprobante) -> etree._Element:
    return etree.Element(doc.tipo.raiz_xml, id=ID_COMPROBANTE, version=VERSION_VIGENTE[doc.tipo])


# --------------------------------------------------------------------------
# Un constructor por tipo
# --------------------------------------------------------------------------


def _factura(f: Factura) -> etree._Element:
    raiz = _raiz(f)
    _info_tributaria(raiz, f)
    e, c = f.emisor, f.comprador
    info = etree.SubElement(raiz, "infoFactura")
    _sub(info, "fechaEmision", fecha(f.fecha_emision))
    _sub(info, "dirEstablecimiento", e.dir_establecimiento)
    _sub(info, "contribuyenteEspecial", e.contribuyente_especial)
    _sub(info, "obligadoContabilidad", si_no(e.obligado_contabilidad))
    ce = f.comercio_exterior
    if ce is not None:
        _sub(info, "comercioExterior", ce.comercio_exterior)
        _sub(info, "incoTermFactura", ce.inco_term_factura)
        _sub(info, "lugarIncoTerm", ce.lugar_inco_term)
        _sub(info, "paisOrigen", ce.pais_origen)
        _sub(info, "puertoEmbarque", ce.puerto_embarque)
        _sub(info, "puertoDestino", ce.puerto_destino)
        _sub(info, "paisDestino", ce.pais_destino)
        _sub(info, "paisAdquisicion", ce.pais_adquisicion)
    _sub(info, "tipoIdentificacionComprador", c.tipo_identificacion.value)
    _sub(info, "guiaRemision", f.guia_remision)
    _sub(info, "razonSocialComprador", c.razon_social)
    _sub(info, "identificacionComprador", c.identificacion)
    _sub(info, "direccionComprador", c.direccion)
    _sub(info, "totalSinImpuestos", monto(f.total_sin_impuestos))
    if f.total_subsidio is not None:
        _sub(info, "totalSubsidio", monto(f.total_subsidio))
    if ce is not None:
        _sub(info, "incoTermTotalSinImpuestos", ce.inco_term_total_sin_impuestos)
    _sub(info, "totalDescuento", monto(f.total_descuento))
    tci = etree.SubElement(info, "totalConImpuestos")
    for t in f.total_con_impuestos or []:
        _total_impuesto(tci, t)
    _sub(info, "propina", monto(f.propina))
    if ce is not None:
        for tag, valor in (
            ("fleteInternacional", ce.flete_internacional),
            ("seguroInternacional", ce.seguro_internacional),
            ("gastosAduaneros", ce.gastos_aduaneros),
            ("gastosTransporteOtros", ce.gastos_transporte_otros),
        ):
            if valor is not None:
                _sub(info, tag, monto(valor))
    _sub(info, "importeTotal", monto(f.importe_total))
    _sub(info, "moneda", f.moneda)
    _sub(info, "placa", f.placa)
    _pagos(info, f.pagos)
    if f.valor_ret_iva is not None:
        _sub(info, "valorRetIva", monto(f.valor_ret_iva))
    if f.valor_ret_renta is not None:
        _sub(info, "valorRetRenta", monto(f.valor_ret_renta))

    dets = etree.SubElement(raiz, "detalles")
    for d in f.detalles:
        _detalle(dets, d, codigo_interno=False, con_unidad=True, descuento_obligatorio=True)
    if f.retenciones:
        rets = etree.SubElement(raiz, "retenciones")
        for r in f.retenciones:
            el = etree.SubElement(rets, "retencion")
            _sub(el, "codigo", r.codigo)
            _sub(el, "codigoPorcentaje", r.codigo_porcentaje)
            _sub(el, "tarifa", monto(r.tarifa))
            _sub(el, "valor", monto(r.valor))
    _info_adicional(raiz, f.info_adicional_completa())
    return raiz


def _liquidacion(lq: LiquidacionCompra) -> etree._Element:
    raiz = _raiz(lq)
    _info_tributaria(raiz, lq)
    e, p = lq.emisor, lq.proveedor
    info = etree.SubElement(raiz, "infoLiquidacionCompra")
    _sub(info, "fechaEmision", fecha(lq.fecha_emision))
    _sub(info, "dirEstablecimiento", e.dir_establecimiento)
    _sub(info, "contribuyenteEspecial", e.contribuyente_especial)
    _sub(info, "obligadoContabilidad", si_no(e.obligado_contabilidad))
    _sub(info, "tipoIdentificacionProveedor", p.tipo_identificacion.value)
    _sub(info, "razonSocialProveedor", p.razon_social)
    _sub(info, "identificacionProveedor", p.identificacion)
    _sub(info, "direccionProveedor", p.direccion)
    _sub(info, "totalSinImpuestos", monto(lq.total_sin_impuestos))
    _sub(info, "totalDescuento", monto(lq.total_descuento))
    tci = etree.SubElement(info, "totalConImpuestos")
    for t in lq.total_con_impuestos or []:
        _total_impuesto(tci, t)
    _sub(info, "importeTotal", monto(lq.importe_total))
    _sub(info, "moneda", lq.moneda)
    _pagos(info, lq.pagos)
    dets = etree.SubElement(raiz, "detalles")
    for d in lq.detalles:
        _detalle(dets, d, codigo_interno=False, con_unidad=True, descuento_obligatorio=True)
    _info_adicional(raiz, lq.info_adicional_completa())
    return raiz


def _nota_credito(nc: NotaCredito) -> etree._Element:
    raiz = _raiz(nc)
    _info_tributaria(raiz, nc)
    e, c = nc.emisor, nc.comprador
    info = etree.SubElement(raiz, "infoNotaCredito")
    _sub(info, "fechaEmision", fecha(nc.fecha_emision))
    _sub(info, "dirEstablecimiento", e.dir_establecimiento)
    _sub(info, "tipoIdentificacionComprador", c.tipo_identificacion.value)
    _sub(info, "razonSocialComprador", c.razon_social)
    _sub(info, "identificacionComprador", c.identificacion)
    _sub(info, "contribuyenteEspecial", e.contribuyente_especial)
    _sub(info, "obligadoContabilidad", si_no(e.obligado_contabilidad))
    _sub(info, "rise", nc.rise)
    _sub(info, "codDocModificado", nc.cod_doc_modificado)
    _sub(info, "numDocModificado", nc.num_doc_modificado)
    _sub(info, "fechaEmisionDocSustento", fecha(nc.fecha_emision_doc_sustento))
    _sub(info, "totalSinImpuestos", monto(nc.total_sin_impuestos))
    _sub(info, "valorModificacion", monto(nc.valor_modificacion))
    _sub(info, "moneda", nc.moneda)
    tci = etree.SubElement(info, "totalConImpuestos")
    for t in nc.total_con_impuestos or []:
        _total_impuesto(tci, t, con_tarifa=False, con_descuento=False)
    _sub(info, "motivo", nc.motivo)
    dets = etree.SubElement(raiz, "detalles")
    for d in nc.detalles:
        _detalle(dets, d, codigo_interno=True, con_unidad=False, descuento_obligatorio=False)
    _info_adicional(raiz, nc.info_adicional_completa())
    return raiz


def _nota_debito(nd: NotaDebito) -> etree._Element:
    raiz = _raiz(nd)
    _info_tributaria(raiz, nd)
    e, c = nd.emisor, nd.comprador
    info = etree.SubElement(raiz, "infoNotaDebito")
    _sub(info, "fechaEmision", fecha(nd.fecha_emision))
    _sub(info, "dirEstablecimiento", e.dir_establecimiento)
    _sub(info, "tipoIdentificacionComprador", c.tipo_identificacion.value)
    _sub(info, "razonSocialComprador", c.razon_social)
    _sub(info, "identificacionComprador", c.identificacion)
    _sub(info, "contribuyenteEspecial", e.contribuyente_especial)
    _sub(info, "obligadoContabilidad", si_no(e.obligado_contabilidad))
    _sub(info, "rise", nd.rise)
    _sub(info, "codDocModificado", nd.cod_doc_modificado)
    _sub(info, "numDocModificado", nd.num_doc_modificado)
    _sub(info, "fechaEmisionDocSustento", fecha(nd.fecha_emision_doc_sustento))
    _sub(info, "totalSinImpuestos", monto(nd.total_sin_impuestos))
    imps = etree.SubElement(info, "impuestos")
    for i in nd.impuestos:
        el = etree.SubElement(imps, "impuesto")
        _sub(el, "codigo", i.codigo.value)
        _sub(el, "codigoPorcentaje", i.codigo_porcentaje)
        _sub(el, "tarifa", monto(i.tarifa))
        _sub(el, "baseImponible", monto(i.base_imponible))
        _sub(el, "valor", monto(i.valor))
        if i.valor_devolucion_iva is not None:
            _sub(el, "valorDevolucionIva", monto(i.valor_devolucion_iva))
    _sub(info, "valorTotal", monto(nd.valor_total))
    _pagos(info, nd.pagos)
    motivos = etree.SubElement(raiz, "motivos")
    for m in nd.motivos:
        el = etree.SubElement(motivos, "motivo")
        _sub(el, "razon", m.razon)
        _sub(el, "valor", monto(m.valor))
    _info_adicional(raiz, nd.info_adicional_completa())
    return raiz


def _guia(g: GuiaRemision) -> etree._Element:
    raiz = _raiz(g)
    _info_tributaria(raiz, g)
    e, t = g.emisor, g.transportista
    info = etree.SubElement(raiz, "infoGuiaRemision")
    _sub(info, "dirEstablecimiento", e.dir_establecimiento)
    _sub(info, "dirPartida", g.dir_partida)
    _sub(info, "razonSocialTransportista", t.razon_social)
    _sub(info, "tipoIdentificacionTransportista", t.tipo_identificacion.value)
    _sub(info, "rucTransportista", t.identificacion)
    _sub(info, "rise", t.rise)
    _sub(info, "obligadoContabilidad", si_no(e.obligado_contabilidad))
    _sub(info, "contribuyenteEspecial", e.contribuyente_especial)
    _sub(info, "fechaIniTransporte", fecha(g.fecha_ini_transporte))
    _sub(info, "fechaFinTransporte", fecha(g.fecha_fin_transporte))
    _sub(info, "placa", g.placa)
    dests = etree.SubElement(raiz, "destinatarios")
    for d in g.destinatarios:
        el = etree.SubElement(dests, "destinatario")
        _sub(el, "identificacionDestinatario", d.identificacion)
        _sub(el, "razonSocialDestinatario", d.razon_social)
        _sub(el, "dirDestinatario", d.direccion)
        _sub(el, "motivoTraslado", d.motivo_traslado)
        _sub(el, "docAduaneroUnico", d.doc_aduanero_unico)
        _sub(el, "codEstabDestino", d.cod_estab_destino)
        _sub(el, "ruta", d.ruta)
        _sub(el, "codDocSustento", d.cod_doc_sustento)
        _sub(el, "numDocSustento", d.num_doc_sustento)
        _sub(el, "numAutDocSustento", d.num_aut_doc_sustento)
        if d.fecha_emision_doc_sustento is not None:
            _sub(el, "fechaEmisionDocSustento", fecha(d.fecha_emision_doc_sustento))
        dets = etree.SubElement(el, "detalles")
        for item in d.detalles:
            de = etree.SubElement(dets, "detalle")
            _sub(de, "codigoInterno", item.codigo_principal)
            _sub(de, "codigoAdicional", item.codigo_auxiliar)
            _sub(de, "descripcion", item.descripcion)
            _sub(de, "cantidad", cantidad(item.cantidad))
            _detalles_adicionales(de, item.detalles_adicionales)
    _info_adicional(raiz, g.info_adicional_completa())
    return raiz


def _retencion(r: Retencion) -> etree._Element:
    raiz = _raiz(r)
    _info_tributaria(raiz, r)
    e, s = r.emisor, r.sujeto
    info = etree.SubElement(raiz, "infoCompRetencion")
    _sub(info, "fechaEmision", fecha(r.fecha_emision))
    _sub(info, "dirEstablecimiento", e.dir_establecimiento)
    _sub(info, "contribuyenteEspecial", e.contribuyente_especial)
    _sub(info, "obligadoContabilidad", si_no(e.obligado_contabilidad))
    _sub(info, "tipoIdentificacionSujetoRetenido", s.tipo_identificacion.value)
    if r.tipo_sujeto_retenido is not None:
        _sub(info, "tipoSujetoRetenido", r.tipo_sujeto_retenido.value)
    _sub(info, "parteRel", si_no(r.parte_relacionada))
    _sub(info, "razonSocialSujetoRetenido", s.razon_social)
    _sub(info, "identificacionSujetoRetenido", s.identificacion)
    _sub(info, "periodoFiscal", r.periodo_fiscal)
    docs = etree.SubElement(raiz, "docsSustento")
    for d in r.docs_sustento:
        el = etree.SubElement(docs, "docSustento")
        _sub(el, "codSustento", d.cod_sustento)
        _sub(el, "codDocSustento", d.cod_doc_sustento)
        _sub(el, "numDocSustento", d.num_doc_sustento)
        _sub(el, "fechaEmisionDocSustento", fecha(d.fecha_emision_doc_sustento))
        if d.fecha_registro_contable is not None:
            _sub(el, "fechaRegistroContable", fecha(d.fecha_registro_contable))
        _sub(el, "numAutDocSustento", d.num_aut_doc_sustento)
        _sub(el, "pagoLocExt", d.pago_loc_ext.value)
        _sub(el, "tipoRegi", d.tipo_regi)
        _sub(el, "paisEfecPago", d.pais_efec_pago)
        if d.aplic_conv_dob_trib is not None:
            _sub(el, "aplicConvDobTrib", si_no(d.aplic_conv_dob_trib))
        if d.pag_ext_suj_ret_nor_leg is not None:
            _sub(el, "pagExtSujRetNorLeg", si_no(d.pag_ext_suj_ret_nor_leg))
        if d.pago_reg_fis is not None:
            _sub(el, "pagoRegFis", si_no(d.pago_reg_fis))
        _sub(el, "totalSinImpuestos", monto(d.total_sin_impuestos))
        _sub(el, "importeTotal", monto(d.importe_total))
        imps = etree.SubElement(el, "impuestosDocSustento")
        for i in d.impuestos:
            ie = etree.SubElement(imps, "impuestoDocSustento")
            _sub(ie, "codImpuestoDocSustento", i.codigo.value)
            _sub(ie, "codigoPorcentaje", i.codigo_porcentaje)
            _sub(ie, "baseImponible", monto(i.base_imponible))
            _sub(ie, "tarifa", monto(i.tarifa))
            _sub(ie, "valorImpuesto", monto(i.valor))
        rets = etree.SubElement(el, "retenciones")
        for ret in d.retenciones:
            re_ = etree.SubElement(rets, "retencion")
            _sub(re_, "codigo", ret.impuesto.value)
            _sub(re_, "codigoRetencion", ret.codigo_retencion)
            _sub(re_, "baseImponible", monto(ret.base_imponible))
            _sub(re_, "porcentajeRetener", monto(ret.porcentaje))
            _sub(re_, "valorRetenido", monto(ret.valor_retenido))
            if ret.dividendos is not None:
                dv = etree.SubElement(re_, "dividendos")
                _sub(dv, "fechaPagoDiv", fecha(ret.dividendos.fecha_pago_div))
                _sub(dv, "imRentaSoc", monto(ret.dividendos.im_renta_soc))
                _sub(dv, "ejerFisUtDiv", ret.dividendos.ejer_fis_ut_div)
            if ret.compra_cajas_banano is not None:
                cb = etree.SubElement(re_, "compraCajBanano")
                _sub(cb, "numCajBan", str(ret.compra_cajas_banano.num_caj_ban))
                _sub(cb, "precCajBan", monto(ret.compra_cajas_banano.prec_caj_ban))
        _pagos(el, d.pagos, con_plazo=False)
    _info_adicional(raiz, r.info_adicional_completa())
    return raiz


_CONSTRUCTORES = {
    TipoComprobante.FACTURA: _factura,
    TipoComprobante.LIQUIDACION_COMPRA: _liquidacion,
    TipoComprobante.NOTA_CREDITO: _nota_credito,
    TipoComprobante.NOTA_DEBITO: _nota_debito,
    TipoComprobante.GUIA_REMISION: _guia,
    TipoComprobante.RETENCION: _retencion,
}


def generar_elemento(doc: Comprobante) -> etree._Element:
    """Árbol lxml del comprobante (sin firmar)."""
    return _CONSTRUCTORES[doc.tipo](doc)


def generar_xml(doc: Comprobante, pretty: bool = True) -> bytes:
    """XML UTF-8 del comprobante, con declaración y sin firma.

    Si el comprobante no tiene clave de acceso lanza :class:`ErrorGeneracion`.
    """
    cuerpo = etree.tostring(generar_elemento(doc), encoding="UTF-8", pretty_print=pretty)
    return DECLARACION_XML + cuerpo.replace(b"\r\n", b"\n")
