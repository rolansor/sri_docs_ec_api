"""Lectura de XML de comprobantes (propios o de terceros) a modelos tipados.

Acepta cualquiera de los envoltorios con los que circula un comprobante:

- ``<autorizacion>`` directa, como lo descarga el portal del SRI (con el
  comprobante dentro de ``<comprobante>`` como CDATA o texto escapado).
- ``<autorizaciones>`` / ``RespuestaAutorizacionComprobante`` del web service,
  con o sin sobre SOAP y namespaces; si hay varias se prefiere la AUTORIZADA.
- El comprobante suelto (``<factura>``, ``<comprobanteRetencion>``...), con o
  sin firma.

El parser está endurecido (sin entidades, sin DTD, sin red) y tolera BOM,
caracteres de control, doble escape ``&amp;lt;`` y codificación mal declarada
(latin-1 como UTF-8). Port de ``utils_xml.py`` de sri_xml_bot.

Dos salidas:

- :func:`xml_a_dict`: dict crudo con los tags del XML como claves (nada se
  descarta: un tag nuevo del SRI entra solo).
- :func:`leer_xml`: :class:`DocumentoLeido` con el modelo tipado (validado en
  modo lectura, sin reglas de negocio), la autorización y el dict crudo.

En modo lectura, un dato que el modelo no admite (un monto que no es un número, un código
fuera de catálogo, un texto demasiado largo) no impide leer el comprobante: se repara y se
anota en ``DocumentoLeido.rellenos`` (ver :func:`leer_xml`).
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from lxml import etree
from pydantic import ValidationError

from sri_docs_ec.catalogos.comprobantes import Ambiente, TipoComprobante
from sri_docs_ec.catalogos.leyendas import regimen_rimpe_desde_leyenda
from sri_docs_ec.estados import EstadoAutorizacion
from sri_docs_ec.modelos import (
    Autorizacion,
    Comprobante,
    Factura,
    GuiaRemision,
    LiquidacionCompra,
    MensajeSRI,
    NotaCredito,
    NotaDebito,
    Retencion,
    modelo_para,
)
from sri_docs_ec.modelos.base import CONTEXTO_LECTURA
from sri_docs_ec.validaciones.clave_acceso import descomponer_clave_acceso

logger = logging.getLogger(__name__)

NS_DS = "http://www.w3.org/2000/09/xmldsig#"

_DECLARACION_XML = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
_BYTES_CONTROL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")

# Contenedores que el esquema define como repetibles: SIEMPRE lista.
_CONTENEDORES_LISTA = frozenset(
    {
        "totalConImpuestos", "compensaciones", "pagos", "detalles", "detallesAdicionales",
        "impuestos", "reembolsos", "detalleImpuestos", "compensacionesReembolso", "retenciones",
        "destinos", "destinatarios", "otrosRubrosTerceros", "motivos", "docsSustento",
        "impuestosDocSustento", "infoAdicional", "mensajes",
    }
)  # fmt: skip


class ErrorLectura(ValueError):
    """El contenido no es un comprobante del SRI legible."""


# --------------------------------------------------------------------------
# Parseo seguro
# --------------------------------------------------------------------------


def _parser() -> etree.XMLParser:
    # Uno por operación: los parsers de lxml no son reentrantes.
    return etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, load_dtd=False)


def _localname(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1] if tag.startswith("{") else tag


def _hijos(el: etree._Element) -> list[etree._Element]:
    """Hijos sin namespace (omite ``ds:Signature``, comentarios y PIs)."""
    return [h for h in el if isinstance(h.tag, str) and not h.tag.startswith("{")]


def _buscar(el: etree._Element, nombre: str) -> etree._Element | None:
    """Primer descendiente (nunca ``el`` mismo) con ese nombre local, o ``None``."""
    for e in el.iterdescendants():
        if _localname(e.tag) == nombre:
            return e
    return None


def _texto(el: etree._Element | None, nombre: str, defecto: str = "") -> str:
    if el is None:
        return defecto
    hijo = _buscar(el, nombre)
    if hijo is None or hijo.text is None:
        return defecto
    return hijo.text.strip() or defecto


def _sin_bom_ni_control(contenido: bytes | str) -> bytes:
    datos = contenido.encode("utf-8") if isinstance(contenido, str) else bytes(contenido)
    if datos.startswith(b"\xef\xbb\xbf"):
        datos = datos[3:]
    return _BYTES_CONTROL.sub(b"", datos).strip()


def limpiar_xml(contenido: bytes | str) -> bytes:
    """Quita BOM y caracteres de control y deshace el doble escape (idempotente)."""
    datos = _sin_bom_ni_control(contenido)
    while b"&amp;lt;" in datos or b"&amp;gt;" in datos:
        datos = (
            datos.replace(b"&amp;lt;", b"&lt;")
            .replace(b"&amp;gt;", b"&gt;")
            .replace(b"&amp;amp;", b"&amp;")
        )
    return datos.strip()


def _parsear_bytes(datos: bytes) -> etree._Element | None:
    """Parsea tolerando una declaración ``encoding`` que no coincide con los bytes."""
    try:
        return etree.fromstring(datos, _parser())
    except etree.XMLSyntaxError:
        pass
    for codificacion in ("utf-8", "latin-1"):
        try:
            texto = datos.decode(codificacion)
        except UnicodeDecodeError:
            continue
        texto = _DECLARACION_XML.sub("", texto)
        try:
            return etree.fromstring(texto.encode("utf-8"), _parser())
        except etree.XMLSyntaxError:
            continue
    return None


def _parsear_embebido(texto: str | None) -> etree._Element | None:
    """El XML del ``<comprobante>`` (CDATA o texto escapado)."""
    if not texto or "<" not in texto:
        return None
    texto = _DECLARACION_XML.sub("", texto.strip())
    try:
        return etree.fromstring(texto.encode("utf-8"), _parser())
    except etree.XMLSyntaxError:
        return _parsear_bytes(limpiar_xml(texto))


def _mejor_autorizacion(candidatas: list[etree._Element]) -> etree._Element:
    for auth in candidatas:
        if _texto(auth, "estado").upper() == "AUTORIZADO":
            return auth
    return candidatas[-1]


def separar_envoltorio(raiz: etree._Element) -> tuple[etree._Element | None, etree._Element | None]:
    """``(autorizacion, comprobante)`` para cualquiera de los formatos aceptados."""
    if _localname(raiz.tag) == "autorizacion":
        auth = raiz
    else:
        candidatas = [e for e in raiz.iter() if _localname(e.tag) == "autorizacion"]
        if not candidatas:
            return None, raiz
        auth = _mejor_autorizacion(candidatas)
    comp = _buscar(auth, "comprobante")
    if comp is None:
        return auth, None
    hijos = _hijos(comp)
    if hijos:
        return auth, hijos[0]  # incrustado como XML real
    return auth, _parsear_embebido(comp.text)


def elementos(contenido: bytes | str) -> tuple[etree._Element | None, etree._Element]:
    """``(autorizacion, comprobante)`` como elementos lxml. ``ErrorLectura`` si es ilegible.

    Se lee como viene y, solo si así no se puede, deshaciendo el doble escape: en un comprobante
    escapado sin CDATA, el ``&amp;lt;`` de una descripción es correcto y deshacerlo lo rompe.
    """
    datos = _sin_bom_ni_control(contenido)
    try:
        return _elementos_de(datos)
    except ErrorLectura:
        sin_doble_escape = limpiar_xml(datos)
        if sin_doble_escape == datos:
            raise
        return _elementos_de(sin_doble_escape)


def _elementos_de(datos: bytes) -> tuple[etree._Element | None, etree._Element]:
    raiz = _parsear_bytes(datos)
    if raiz is None:
        raise ErrorLectura("El contenido no es un XML legible")
    auth, comp = separar_envoltorio(raiz)
    if comp is None:
        raise ErrorLectura("El envoltorio de autorización no trae un comprobante legible")
    return auth, comp


# --------------------------------------------------------------------------
# Dict crudo
# --------------------------------------------------------------------------


def _nodo_a_valor(el: etree._Element) -> Any:
    nombre = _localname(el.tag)
    hijos = _hijos(el)
    if not hijos:
        if nombre in _CONTENEDORES_LISTA:
            return []
        texto = (el.text or "").strip() or None
        atributos = {k: v for k, v in el.attrib.items() if not k.startswith("{")}
        if atributos:
            atributos.setdefault("valor", texto)
            return atributos
        return texto
    tags = {_localname(h.tag) for h in hijos}
    if nombre in _CONTENEDORES_LISTA or (len(hijos) > 1 and len(tags) == 1):
        return [_nodo_a_valor(h) for h in hijos]
    return {_localname(h.tag): _nodo_a_valor(h) for h in hijos}


def elemento_a_dict(comprobante: etree._Element) -> dict[str, Any]:
    """Dict con los tags del XML como claves; ``version`` y ``raiz`` como extras."""
    datos: dict[str, Any] = {
        "raiz": _localname(comprobante.tag),
        "version": comprobante.get("version"),
    }
    for hijo in _hijos(comprobante):
        datos[_localname(hijo.tag)] = _nodo_a_valor(hijo)
    datos.setdefault("infoTributaria", {})
    return datos


def xml_a_dict(contenido: bytes | str) -> dict[str, Any]:
    """Dict crudo del comprobante (ver :func:`elemento_a_dict`)."""
    _, comp = elementos(contenido)
    return elemento_a_dict(comp)


# --------------------------------------------------------------------------
# Autorización
# --------------------------------------------------------------------------


def _fecha_autorizacion(texto: str) -> dt.datetime | None:
    if not texto:
        return None
    texto = texto.strip()
    for formato in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
    ):
        try:
            return dt.datetime.strptime(texto, formato)
        except ValueError:
            continue
    try:
        return dt.datetime.fromisoformat(texto)
    except ValueError:
        return None


def _ambiente_desde_texto(texto: str) -> Ambiente | None:
    try:
        return Ambiente.desde_texto(texto)
    except ValueError:
        return None


def _mensajes(el: etree._Element | None) -> list[MensajeSRI]:
    """Los ``<mensaje>`` hijos directos de ``<mensajes>``.

    Solo hijos directos: cada ``<mensaje>`` contiene a su vez un ``<mensaje>`` hoja con
    el texto, que no es un mensaje más.
    """
    if el is None:
        return []
    mensajes = []
    for m in el.iterchildren():
        if _localname(m.tag) != "mensaje":
            continue
        mensajes.append(
            MensajeSRI(
                identificador=_texto(m, "identificador", "?"),
                mensaje=_texto(m, "mensaje", ""),
                informacion_adicional=_texto(m, "informacionAdicional") or None,
                tipo=_texto(m, "tipo", "ERROR"),
            )
        )
    return mensajes


def autorizacion_desde_elemento(
    auth: etree._Element, clave: str, comprobante_xml: str | None
) -> Autorizacion:
    estado_texto = _texto(auth, "estado", "").upper()
    try:
        estado = EstadoAutorizacion(estado_texto)
    except ValueError:
        estado = EstadoAutorizacion.NO_AUTORIZADO if estado_texto else EstadoAutorizacion.EN_PROCESO
    return Autorizacion(
        estado=estado,
        clave_acceso=clave,
        numero_autorizacion=_texto(auth, "numeroAutorizacion") or None,
        fecha_autorizacion=_fecha_autorizacion(_texto(auth, "fechaAutorizacion")),
        ambiente=_ambiente_desde_texto(_texto(auth, "ambiente")),
        mensajes=_mensajes(_buscar(auth, "mensajes")),
        comprobante_xml=comprobante_xml,
    )


# --------------------------------------------------------------------------
# Dict crudo -> modelo
# --------------------------------------------------------------------------


def _seccion(doc: dict, nombre: str) -> dict:
    """Una sección del comprobante (``infoTributaria``, ``infoFactura``...), siempre un dict."""
    valor = doc.get(nombre)
    return valor if isinstance(valor, dict) else {}


def _lista(valor: Any) -> list:
    if valor is None:
        return []
    if isinstance(valor, list):
        return [v for v in valor if v is not None]
    return [valor]


def _normalizar(texto: Any) -> str:
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    return " ".join("".join(c for c in texto if not unicodedata.combining(c)).upper().split())


_PATRONES_LEYENDA = {
    "GCT": re.compile(r"GRAN(?:DE)?\s*CONTRIBUYENTE"),
    "CES": re.compile(r"CONTRIBUYENTE\s*ESPECIAL"),
    "ARE": re.compile(r"AGENTE\s*DE\s*RETENCION"),
}
_PATRON_RESOLUCION = re.compile(r"(?<![A-Z0-9-])[A-Z0-9-]*\d[A-Z0-9-]*")
_NEGATIVOS = {"NO", "N/A", "NA", "NINGUNO", "NINGUNA", "-", ""}


def resolucion_en_info_adicional(info_adicional: list, codigo: str) -> str:
    """Número de resolución de una leyenda (GCT, CES, ARE) leída de ``infoAdicional``.

    ``'SI'`` si está la leyenda sin número; ``''`` si no se declara (o se
    declara en negativo).
    """
    patron = _PATRONES_LEYENDA[codigo]
    for campo in info_adicional or []:
        if not isinstance(campo, dict):
            continue
        nombre = _normalizar(campo.get("nombre"))
        valor = _normalizar(campo.get("valor"))
        en_nombre, en_valor = patron.search(nombre), patron.search(valor)
        if not en_nombre and not en_valor:
            continue
        if en_nombre and not en_valor and valor in _NEGATIVOS:
            if valor == "":
                return "SI"
            continue
        resto = (nombre[en_nombre.end() :] + " " + valor) if en_nombre else valor[en_valor.end() :]
        if resto.strip(" :.-") in _NEGATIVOS - {""}:
            continue
        numero = _PATRON_RESOLUCION.search(resto)
        return numero.group(0) if numero else "SI"
    return ""


def _afirmativo(valor: Any) -> str | None:
    texto = str(valor or "").strip()
    return texto if texto and _normalizar(texto) not in _NEGATIVOS else None


def _emisor(doc: dict, info: dict) -> dict:
    it = _seccion(doc, "infoTributaria")
    info_adicional = _lista(doc.get("infoAdicional"))
    agente = (
        _afirmativo(it.get("agenteRetencion"))
        or resolucion_en_info_adicional(info_adicional, "ARE")
        or None
    )
    gran = resolucion_en_info_adicional(info_adicional, "GCT")
    especial = (
        _afirmativo(info.get("contribuyenteEspecial"))
        or resolucion_en_info_adicional(info_adicional, "CES")
        or None
    )
    if especial is not None and not re.fullmatch(r"[A-Za-z0-9]{3,13}", especial):
        # "SI" sin número, o una resolución con guiones ("NAC-DGERCGC24-..."): no cabe en
        # el XSD (3 a 13 alfanuméricos) y rompería la lectura tolerante.
        especial = None
    return {
        "ruc": it.get("ruc") or "",
        "razon_social": it.get("razonSocial") or "",
        "nombre_comercial": it.get("nombreComercial"),
        "dir_matriz": it.get("dirMatriz") or "",
        "dir_establecimiento": info.get("dirEstablecimiento"),
        "contribuyente_especial": especial,
        "obligado_contabilidad": _normalizar(info.get("obligadoContabilidad")) in ("SI", "S"),
        "agente_retencion": None if agente == "SI" else agente,
        "regimen_rimpe": regimen_rimpe_desde_leyenda(it.get("contribuyenteRimpe")),
        "gran_contribuyente": gran if gran and gran != "SI" else ("SI" if gran else None),
    }


_NOMBRES_EMAIL = ("EMAIL", "CORREO", "E-MAIL", "MAIL", "CORREO ELECTRONICO")
_NOMBRES_TELEFONO = ("TELEFONO", "TELF", "TELF.", "CELULAR", "TELEFONOS")
_NOMBRES_DIRECCION = ("DIRECCION", "DIRECCIÓN", "DIR", "DIRECCION CLIENTE")


def _campo_info_adicional(doc: dict, nombres: tuple[str, ...]) -> str | None:
    """Valor del primer ``campoAdicional`` cuyo nombre (sin tildes) esté en ``nombres``."""
    objetivo = {_normalizar(n) for n in nombres}
    for campo in _lista(doc.get("infoAdicional")):
        if isinstance(campo, dict) and _normalizar(campo.get("nombre")) in objetivo:
            valor = campo.get("valor")
            if isinstance(valor, str) and valor.strip():
                return valor.strip()
    return None


def _persona(doc: dict, info: dict, sufijo: str, direccion: str | None = None) -> dict:
    """Comprador/proveedor/sujeto; EMAIL, TELEFONO y DIRECCION se recuperan de infoAdicional."""
    return {
        "tipo_identificacion": info.get(f"tipoIdentificacion{sufijo}") or "08",
        "identificacion": info.get(f"identificacion{sufijo}") or "",
        "razon_social": info.get(f"razonSocial{sufijo}") or "",
        "direccion": direccion or _campo_info_adicional(doc, _NOMBRES_DIRECCION),
        "email": _campo_info_adicional(doc, _NOMBRES_EMAIL),
        "telefono": _campo_info_adicional(doc, _NOMBRES_TELEFONO),
    }


def _impuesto(imp: dict) -> dict:
    return {
        "codigo": imp.get("codigo") or "2",
        "codigo_porcentaje": imp.get("codigoPorcentaje") or "0",
        "tarifa": imp.get("tarifa"),
        "base_imponible": imp.get("baseImponible") or 0,
        "valor": imp.get("valor") or 0,
    }


def _total_impuesto(t: dict) -> dict:
    # Sin tarifa en la cabecera, el modelo la completa desde la tabla 17 (modo lectura).
    return {
        **_impuesto(t),
        "descuento_adicional": t.get("descuentoAdicional"),
        "valor_devolucion_iva": t.get("valorDevolucionIva"),
    }


def _detalle(det: dict) -> dict:
    return {
        "codigo_principal": det.get("codigoPrincipal") or det.get("codigoInterno"),
        "codigo_auxiliar": det.get("codigoAuxiliar") or det.get("codigoAdicional"),
        "descripcion": det.get("descripcion") or "-",
        "unidad_medida": det.get("unidadMedida"),
        "cantidad": det.get("cantidad") or 0,
        "precio_unitario": det.get("precioUnitario") or 0,
        "precio_sin_subsidio": det.get("precioSinSubsidio"),
        "descuento": det.get("descuento") or 0,
        "precio_total_sin_impuesto": det.get("precioTotalSinImpuesto"),
        "detalles_adicionales": [
            {"nombre": da.get("nombre") or "-", "valor": da.get("valor") or "-"}
            for da in _lista(det.get("detallesAdicionales"))
            if isinstance(da, dict)
        ],
        "impuestos": [_impuesto(i) for i in _lista(det.get("impuestos")) if isinstance(i, dict)],
    }


def _pago(p: dict) -> dict:
    return {
        "forma_pago": p.get("formaPago") or "01",
        "total": p.get("total") or 0,
        "plazo": p.get("plazo"),
        "unidad_tiempo": p.get("unidadTiempo"),
    }


def _info_adicional(doc: dict) -> list[dict]:
    return [
        {"nombre": c.get("nombre") or "-", "valor": c.get("valor") or "-"}
        for c in _lista(doc.get("infoAdicional"))
        if isinstance(c, dict) and (c.get("nombre") or c.get("valor"))
    ]


def _comunes(doc: dict, info: dict, tipo: TipoComprobante) -> dict:
    it = _seccion(doc, "infoTributaria")
    clave = it.get("claveAcceso") or ""
    fecha_emision = info.get("fechaEmision")
    if not fecha_emision and len(clave) == 49:
        try:
            fecha_emision = descomponer_clave_acceso(clave).fecha_emision
        except ValueError:
            fecha_emision = None
    try:
        secuencial = int(it.get("secuencial") or 0)
    except (TypeError, ValueError):
        secuencial = 0
    return {
        "emisor": _emisor(doc, info),
        "ambiente": it.get("ambiente") or "1",
        # El SRI retiró la emisión por contingencia (2): todo comprobante vigente es normal.
        "tipo_emision": "1",
        "establecimiento": it.get("estab") or "001",
        "punto_emision": it.get("ptoEmi") or "001",
        "secuencial": max(secuencial, 1),
        "fecha_emision": fecha_emision or dt.date(2000, 1, 1),
        "clave_acceso": clave or None,
        "info_adicional": _info_adicional(doc),
    }


def _a_factura(doc: dict) -> dict:
    info = _seccion(doc, "infoFactura")
    datos = _comunes(doc, info, TipoComprobante.FACTURA)
    ce = None
    if info.get("comercioExterior"):
        ce = {
            "comercio_exterior": "EXPORTADOR",
            "inco_term_factura": info.get("incoTermFactura"),
            "lugar_inco_term": info.get("lugarIncoTerm"),
            "pais_origen": info.get("paisOrigen"),
            "puerto_embarque": info.get("puertoEmbarque"),
            "puerto_destino": info.get("puertoDestino"),
            "pais_destino": info.get("paisDestino"),
            "pais_adquisicion": info.get("paisAdquisicion"),
            "inco_term_total_sin_impuestos": info.get("incoTermTotalSinImpuestos"),
            "flete_internacional": info.get("fleteInternacional"),
            "seguro_internacional": info.get("seguroInternacional"),
            "gastos_aduaneros": info.get("gastosAduaneros"),
            "gastos_transporte_otros": info.get("gastosTransporteOtros"),
        }
    datos.update(
        {
            "comprador": _persona(doc, info, "Comprador", info.get("direccionComprador")),
            "guia_remision": info.get("guiaRemision"),
            "detalles": [_detalle(d) for d in _lista(doc.get("detalles")) if isinstance(d, dict)],
            "propina": info.get("propina") or 0,
            "moneda": info.get("moneda") or "DOLAR",
            "pagos": [_pago(p) for p in _lista(info.get("pagos")) if isinstance(p, dict)],
            "placa": info.get("placa"),
            "comercio_exterior": ce,
            "retenciones": [
                {
                    "codigo": "4",
                    "codigo_porcentaje": r.get("codigoPorcentaje") or "0",
                    "tarifa": r.get("tarifa") or 0,
                    "valor": r.get("valor") or 0,
                }
                for r in _lista(doc.get("retenciones"))
                if isinstance(r, dict)
            ],
            "valor_ret_iva": info.get("valorRetIva"),
            "valor_ret_renta": info.get("valorRetRenta"),
            "total_subsidio": info.get("totalSubsidio"),
            "total_sin_impuestos": info.get("totalSinImpuestos"),
            "total_descuento": info.get("totalDescuento"),
            "total_con_impuestos": [
                _total_impuesto(t)
                for t in _lista(info.get("totalConImpuestos"))
                if isinstance(t, dict)
            ]
            or None,
            "importe_total": info.get("importeTotal"),
        }
    )
    return datos


def _a_liquidacion(doc: dict) -> dict:
    info = _seccion(doc, "infoLiquidacionCompra")
    datos = _comunes(doc, info, TipoComprobante.LIQUIDACION_COMPRA)
    datos.update(
        {
            "proveedor": _persona(doc, info, "Proveedor", info.get("direccionProveedor")),
            "detalles": [_detalle(d) for d in _lista(doc.get("detalles")) if isinstance(d, dict)],
            "moneda": info.get("moneda") or "DOLAR",
            "pagos": [_pago(p) for p in _lista(info.get("pagos")) if isinstance(p, dict)],
            "total_sin_impuestos": info.get("totalSinImpuestos"),
            "total_descuento": info.get("totalDescuento"),
            "total_con_impuestos": [
                _total_impuesto(t)
                for t in _lista(info.get("totalConImpuestos"))
                if isinstance(t, dict)
            ]
            or None,
            "importe_total": info.get("importeTotal"),
        }
    )
    return datos


def _a_nota_credito(doc: dict) -> dict:
    info = _seccion(doc, "infoNotaCredito")
    datos = _comunes(doc, info, TipoComprobante.NOTA_CREDITO)
    datos.update(
        {
            "comprador": _persona(doc, info, "Comprador"),
            "rise": info.get("rise"),
            "cod_doc_modificado": info.get("codDocModificado") or "01",
            "num_doc_modificado": info.get("numDocModificado") or "000-000-000000000",
            "fecha_emision_doc_sustento": info.get("fechaEmisionDocSustento")
            or datos["fecha_emision"],
            "motivo": info.get("motivo") or "-",
            "moneda": info.get("moneda") or "DOLAR",
            "detalles": [_detalle(d) for d in _lista(doc.get("detalles")) if isinstance(d, dict)],
            "total_sin_impuestos": info.get("totalSinImpuestos"),
            "total_con_impuestos": [
                _total_impuesto(t)
                for t in _lista(info.get("totalConImpuestos"))
                if isinstance(t, dict)
            ]
            or None,
            "valor_modificacion": info.get("valorModificacion"),
        }
    )
    return datos


def _a_nota_debito(doc: dict) -> dict:
    info = _seccion(doc, "infoNotaDebito")
    datos = _comunes(doc, info, TipoComprobante.NOTA_DEBITO)
    datos.update(
        {
            "comprador": _persona(doc, info, "Comprador"),
            "rise": info.get("rise"),
            "cod_doc_modificado": info.get("codDocModificado") or "01",
            "num_doc_modificado": info.get("numDocModificado") or "000-000-000000000",
            "fecha_emision_doc_sustento": info.get("fechaEmisionDocSustento")
            or datos["fecha_emision"],
            "motivos": [
                {"razon": m.get("razon") or "-", "valor": m.get("valor") or 0}
                for m in _lista(doc.get("motivos"))
                if isinstance(m, dict)
            ],
            "impuestos": [
                {**_impuesto(i), "valor_devolucion_iva": i.get("valorDevolucionIva")}
                for i in _lista(info.get("impuestos"))
                if isinstance(i, dict)
            ],
            "pagos": [_pago(p) for p in _lista(info.get("pagos")) if isinstance(p, dict)],
            "total_sin_impuestos": info.get("totalSinImpuestos"),
            "valor_total": info.get("valorTotal"),
        }
    )
    return datos


def _a_guia(doc: dict) -> dict:
    info = _seccion(doc, "infoGuiaRemision")
    datos = _comunes(doc, info, TipoComprobante.GUIA_REMISION)
    destinatarios = []
    for d in _lista(doc.get("destinatarios")):
        if not isinstance(d, dict):
            continue
        destinatarios.append(
            {
                "identificacion": d.get("identificacionDestinatario") or "",
                "razon_social": d.get("razonSocialDestinatario") or "-",
                "direccion": d.get("dirDestinatario") or "-",
                "motivo_traslado": d.get("motivoTraslado") or "-",
                "doc_aduanero_unico": d.get("docAduaneroUnico"),
                "cod_estab_destino": d.get("codEstabDestino"),
                "ruta": d.get("ruta"),
                "cod_doc_sustento": d.get("codDocSustento"),
                "num_doc_sustento": d.get("numDocSustento"),
                "num_aut_doc_sustento": d.get("numAutDocSustento"),
                "fecha_emision_doc_sustento": d.get("fechaEmisionDocSustento"),
                "detalles": [
                    {
                        "codigo_principal": x.get("codigoInterno") or x.get("codigoPrincipal"),
                        "codigo_auxiliar": x.get("codigoAdicional") or x.get("codigoAuxiliar"),
                        "descripcion": x.get("descripcion") or "-",
                        "cantidad": x.get("cantidad") or 0,
                        "detalles_adicionales": [
                            {"nombre": da.get("nombre") or "-", "valor": da.get("valor") or "-"}
                            for da in _lista(x.get("detallesAdicionales"))
                            if isinstance(da, dict)
                        ],
                    }
                    for x in _lista(d.get("detalles"))
                    if isinstance(x, dict)
                ],
            }
        )
    datos.update(
        {
            "dir_partida": info.get("dirPartida") or "-",
            "transportista": {
                "tipo_identificacion": info.get("tipoIdentificacionTransportista") or "04",
                "identificacion": info.get("rucTransportista") or "",
                "razon_social": info.get("razonSocialTransportista") or "-",
                "rise": info.get("rise"),
            },
            "fecha_ini_transporte": info.get("fechaIniTransporte") or datos["fecha_emision"],
            "fecha_fin_transporte": info.get("fechaFinTransporte") or datos["fecha_emision"],
            "placa": info.get("placa") or "-",
            "destinatarios": destinatarios,
        }
    )
    return datos


def _retencion_detalle(r: dict) -> dict:
    codigo = str(r.get("codigo") or "1")
    datos = {
        # Fuera de catálogo (ejemplos del SRI traen "0") se lee como renta.
        "impuesto": codigo if codigo in ("1", "2", "6") else "1",
        "codigo_retencion": r.get("codigoRetencion") or "0",
        "base_imponible": r.get("baseImponible") or 0,
        "porcentaje": r.get("porcentajeRetener"),
        "valor_retenido": r.get("valorRetenido"),
    }
    div = r.get("dividendos")
    if isinstance(div, dict):
        datos["dividendos"] = {
            "fecha_pago_div": div.get("fechaPagoDiv"),
            "im_renta_soc": div.get("imRentaSoc") or 0,
            "ejer_fis_ut_div": div.get("ejerFisUtDiv") or "2000",
        }
    banano = r.get("compraCajBanano")
    if isinstance(banano, dict):
        datos["compra_cajas_banano"] = {
            "num_caj_ban": banano.get("numCajBan") or 1,
            "prec_caj_ban": banano.get("precCajBan") or 0,
        }
    return datos


def _a_retencion(doc: dict) -> dict:
    info = _seccion(doc, "infoCompRetencion")
    datos = _comunes(doc, info, TipoComprobante.RETENCION)
    docs = []
    for d in _lista(doc.get("docsSustento")):
        if not isinstance(d, dict):
            continue
        docs.append(
            {
                "cod_sustento": d.get("codSustento") or "01",
                "cod_doc_sustento": d.get("codDocSustento") or "01",
                "num_doc_sustento": d.get("numDocSustento") or "",
                "fecha_emision_doc_sustento": d.get("fechaEmisionDocSustento")
                or datos["fecha_emision"],
                "fecha_registro_contable": d.get("fechaRegistroContable"),
                "num_aut_doc_sustento": d.get("numAutDocSustento"),
                "pago_loc_ext": d.get("pagoLocExt") or "01",
                "tipo_regi": d.get("tipoRegi"),
                "pais_efec_pago": d.get("paisEfecPago"),
                "aplic_conv_dob_trib": d.get("aplicConvDobTrib"),
                "pag_ext_suj_ret_nor_leg": d.get("pagExtSujRetNorLeg"),
                "pago_reg_fis": d.get("pagoRegFis"),
                "total_sin_impuestos": d.get("totalSinImpuestos"),
                "importe_total": d.get("importeTotal"),
                "impuestos": [
                    {
                        "codigo": i.get("codImpuestoDocSustento") or "2",
                        "codigo_porcentaje": i.get("codigoPorcentaje") or "0",
                        "base_imponible": i.get("baseImponible") or 0,
                        "tarifa": i.get("tarifa"),
                        "valor": i.get("valorImpuesto"),
                    }
                    for i in _lista(d.get("impuestosDocSustento"))
                    if isinstance(i, dict)
                ],
                "retenciones": [
                    _retencion_detalle(r)
                    for r in _lista(d.get("retenciones"))
                    if isinstance(r, dict)
                ],
                "pagos": [_pago(p) for p in _lista(d.get("pagos")) if isinstance(p, dict)],
            }
        )
    if not docs:
        # Retención 1.0.0: un <impuesto> por retención con los datos del sustento en cada fila.
        por_sustento: dict[str, dict] = {}
        for imp in _lista(doc.get("impuestos")):
            if not isinstance(imp, dict):
                continue
            num = str(imp.get("numDocSustento") or "").replace("-", "")
            sustento = por_sustento.setdefault(
                num,
                {
                    "cod_sustento": "01",
                    "cod_doc_sustento": imp.get("codDocSustento") or "01",
                    "num_doc_sustento": num or "000000000000000",
                    "fecha_emision_doc_sustento": imp.get("fechaEmisionDocSustento")
                    or datos["fecha_emision"],
                    "retenciones": [],
                },
            )
            sustento["retenciones"].append(_retencion_detalle(imp))
        docs = list(por_sustento.values())
    datos.update(
        {
            "sujeto": _persona(doc, info, "SujetoRetenido"),
            "tipo_sujeto_retenido": info.get("tipoSujetoRetenido"),
            "parte_relacionada": info.get("parteRel") or "NO",
            "periodo_fiscal": info.get("periodoFiscal"),
            "docs_sustento": docs,
        }
    )
    return datos


_CONVERSORES = {
    TipoComprobante.FACTURA: _a_factura,
    TipoComprobante.LIQUIDACION_COMPRA: _a_liquidacion,
    TipoComprobante.NOTA_CREDITO: _a_nota_credito,
    TipoComprobante.NOTA_DEBITO: _a_nota_debito,
    TipoComprobante.GUIA_REMISION: _a_guia,
    TipoComprobante.RETENCION: _a_retencion,
}


# --------------------------------------------------------------------------
# Modo lectura: reparar lo que el modelo no admite
# --------------------------------------------------------------------------

_FECHA_RELLENO = dt.date(2000, 1, 1)

# Valor neutro de cada campo obligatorio, por su nombre en el modelo. Con «padre.campo» se
# precisa uno que cambia según dónde esté. Son los mismos que ponen los conversores cuando el
# dato falta; una prueba comprueba que ningún campo obligatorio se quede sin el suyo.
_RELLENOS: dict[str, Any] = {
    # Emisor y cabecera
    "ruc": "",
    "razon_social": "-",
    "dir_matriz": "-",
    "ambiente": "1",
    "establecimiento": "001",
    "punto_emision": "001",
    "secuencial": 1,
    "fecha_emision": _FECHA_RELLENO,
    # Personas
    "tipo_identificacion": "08",
    "transportista.tipo_identificacion": "04",
    "identificacion": "-",
    # Líneas, impuestos, pagos y campos adicionales
    "descripcion": "-",
    "cantidad": 0,
    "precio_unitario": 0,
    "codigo": "2",
    "codigo_porcentaje": "0",
    "base_imponible": 0,
    "tarifa": 0,
    "valor": 0,
    "total": 0,
    "nombre": "-",
    "info_adicional.valor": "-",
    "detalles_adicionales.valor": "-",
    # Notas de crédito y de débito
    "num_doc_modificado": "000-000-000000000",
    "fecha_emision_doc_sustento": _FECHA_RELLENO,
    "motivo": "-",
    "razon": "-",
    # Guía de remisión
    "dir_partida": "-",
    "fecha_ini_transporte": _FECHA_RELLENO,
    "fecha_fin_transporte": _FECHA_RELLENO,
    "placa": "-",
    "direccion": "-",
    "motivo_traslado": "-",
    # Retención
    "num_doc_sustento": "000000000000000",
    "impuesto": "1",
    "codigo_retencion": "0",
    "fecha_pago_div": _FECHA_RELLENO,
    "im_renta_soc": 0,
    "ejer_fis_ut_div": "2000",
    "num_caj_ban": 0,
    "prec_caj_ban": 0,
}
_SIN_RELLENO = object()
# Un dato malo se repara en dos pasadas (se quita y, si era obligatorio, se rellena); el resto
# es margen para lo que esté anidado.
_PASADAS_REPARAR = 6


def relleno_de(ruta: tuple) -> Any:
    """El valor neutro del campo al que apunta ``ruta``, o ``_SIN_RELLENO`` si no tiene."""
    campo = ruta[-1]
    padre = next((p for p in reversed(ruta[:-1]) if isinstance(p, str)), None)
    if padre is not None and f"{padre}.{campo}" in _RELLENOS:
        return _RELLENOS[f"{padre}.{campo}"]
    return _RELLENOS.get(campo, _SIN_RELLENO)


def _reparar(datos: dict, errores: list, rellenados: set[tuple]) -> list[str]:
    """Arregla en ``datos`` lo que señalan los errores del modelo. Devuelve los campos tocados.

    - Un texto o una lista más largos de lo admitido se recortan.
    - Cualquier otro dato que no valga se quita: si el campo es opcional, queda vacío o con su
      valor por defecto; si es obligatorio, el modelo lo pedirá en la pasada siguiente y
      entonces se pone su valor neutro (``_RELLENOS``).
    - No se toca lo que no es un dato suelto: una lista obligatoria vacía (un comprobante sin
      líneas) o una regla de un bloque entero.
    """
    tocados = []
    for error in errores:
        ruta = tuple(error["loc"])
        if not ruta or not isinstance(ruta[-1], str):
            continue
        padre: Any = datos
        for paso in ruta[:-1]:
            try:
                padre = padre[paso]
            except (KeyError, IndexError, TypeError):
                padre = None
                break
        if not isinstance(padre, dict):
            continue
        campo, clase = ruta[-1], error["type"]
        valor = padre.get(campo)
        maximo = (error.get("ctx") or {}).get("max_length")
        if clase == "string_too_long" and isinstance(valor, str) and maximo:
            padre[campo] = valor.strip()[:maximo]
        elif clase == "too_long" and isinstance(valor, list) and maximo:
            padre[campo] = valor[:maximo]
        elif clase == "missing":
            relleno = relleno_de(ruta)
            if relleno is _SIN_RELLENO:
                continue
            padre[campo] = relleno
            rellenados.add(ruta)
        elif campo not in padre or ruta in rellenados:
            continue  # ya se rellenó y sigue sin valer: no hay más que hacer
        elif isinstance(valor, list | dict) and clase in ("too_short", "value_error"):
            continue
        else:
            del padre[campo]
        tocados.append(".".join(str(paso) for paso in ruta))
    return tocados


def _modelo_en_lectura(tipo: TipoComprobante, datos: dict) -> tuple[Comprobante, list[str]]:
    """El modelo en modo lectura y los campos que hubo que reparar para construirlo."""
    modelo = modelo_para(tipo)
    rellenos: list[str] = []
    rellenados: set[tuple] = set()
    for _ in range(_PASADAS_REPARAR):
        try:
            return modelo.model_validate(datos, context=CONTEXTO_LECTURA), rellenos
        except ValidationError as error:
            tocados = _reparar(datos, error.errors(), rellenados)
            if not tocados:
                raise
            rellenos += [campo for campo in tocados if campo not in rellenos]
    return modelo.model_validate(datos, context=CONTEXTO_LECTURA), rellenos


def _dict_a_modelo(crudo: dict, estricto: bool) -> tuple[Comprobante, list[str]]:
    tipo = TipoComprobante.desde_raiz(crudo.get("raiz") or "")
    try:
        datos = _CONVERSORES[tipo](crudo)
        if estricto:
            return modelo_para(tipo).model_validate(datos), []
        return _modelo_en_lectura(tipo, datos)
    except (AttributeError, KeyError, TypeError) as error:
        # Una estructura que no es la de un comprobante (una etiqueta con hijos donde va un
        # texto, por ejemplo): no hay dato suelto que reparar.
        raise ErrorLectura(f"El comprobante no tiene la estructura esperada: {error}") from None


def dict_a_modelo(crudo: dict, estricto: bool = False) -> Comprobante:
    """Modelo tipado a partir del dict crudo (modo lectura por defecto)."""
    return _dict_a_modelo(crudo, estricto)[0]


# --------------------------------------------------------------------------
# API principal
# --------------------------------------------------------------------------


@dataclass
class DocumentoLeido:
    """Resultado de :func:`leer_xml`.

    ``comprobante`` es el modelo tipado (en modo tolerante puede llevar rellenos, ver
    :func:`leer_xml`); ``crudo`` es el diccionario fiel al XML, sin completar nada;
    ``autorizacion`` existe solo si el XML venía envuelto en ``<autorizacion>`` (portal o
    web service); ``comprobante_xml`` es el XML interior tal cual, firma incluida.
    ``rellenos`` lista los campos del modelo cuyo dato del XML no valía y hubo que recortar,
    vaciar o cambiar por un valor neutro (``detalles.0.cantidad``); vacía si no hubo ninguno.
    """

    tipo: TipoComprobante
    version: str
    comprobante: Comprobante
    autorizacion: Autorizacion | None
    crudo: dict[str, Any]
    firmado: bool
    comprobante_xml: str = field(repr=False, default="")
    rellenos: list[str] = field(default_factory=list)

    @property
    def clave_acceso(self) -> str | None:
        return self.comprobante.clave_acceso

    @property
    def autorizado(self) -> bool:
        return self.autorizacion is not None and self.autorizacion.autorizado


def leer_xml(contenido: bytes | str, estricto: bool = False) -> DocumentoLeido:
    """Lee un comprobante en cualquiera de sus envoltorios y devuelve el modelo tipado.

    ``estricto=True`` aplica las reglas de emisión (útil para auditar un XML
    propio antes de enviarlo); por defecto se lee en modo tolerante.

    En modo tolerante, los campos obligatorios que falten en un XML ajeno se rellenan
    con valores neutros para que el modelo se construya: fecha de emisión
    ``2000-01-01`` (si tampoco se puede sacar de la clave de acceso), secuencial ``1``,
    ``000-000-000000000`` como número de documento modificado o sustento, ``2000``
    como ejercicio fiscal de dividendos y ``-`` en textos. Para distinguir un dato real
    de un relleno, consulte ``DocumentoLeido.crudo`` (el XML tal cual, sin completar).

    Tampoco bloquea un dato que está pero no vale. Un texto o una lista más largos de lo
    que admite el esquema se recortan; un monto que no es un número, un valor negativo
    donde no cabe o un código fuera de catálogo se descartan: el campo queda vacío si es
    opcional y con su valor neutro (``0``, ``-``, ``2000-01-01``...) si es obligatorio. Una
    cantidad o un precio con más de seis decimales se redondean a seis. Cada campo reparado
    queda anotado en ``DocumentoLeido.rellenos``. Lo que no es un dato suelto sigue siendo
    un error: un comprobante sin líneas (``ValidationError``) o con otra estructura
    (:class:`ErrorLectura`).
    """
    auth, comp = elementos(contenido)
    crudo = elemento_a_dict(comp)
    try:
        tipo = TipoComprobante.desde_raiz(crudo["raiz"])
    except ValueError as e:
        raise ErrorLectura(str(e)) from None
    modelo, rellenos = _dict_a_modelo(crudo, estricto)
    comprobante_xml = etree.tostring(comp, encoding="unicode")
    autorizacion = None
    if auth is not None:
        autorizacion = autorizacion_desde_elemento(auth, modelo.clave_acceso or "", comprobante_xml)
    firmado = comp.find(f".//{{{NS_DS}}}Signature") is not None
    return DocumentoLeido(
        tipo=tipo,
        version=crudo.get("version") or "",
        comprobante=modelo,
        autorizacion=autorizacion,
        crudo=crudo,
        firmado=firmado,
        comprobante_xml=comprobante_xml,
        rellenos=rellenos,
    )


def leer_archivo(ruta: str) -> DocumentoLeido:
    with open(ruta, "rb") as f:
        return leer_xml(f.read())


__all__ = [
    "DocumentoLeido",
    "ErrorLectura",
    "Factura",
    "GuiaRemision",
    "LiquidacionCompra",
    "NotaCredito",
    "NotaDebito",
    "Retencion",
    "autorizacion_desde_elemento",
    "dict_a_modelo",
    "elementos",
    "leer_archivo",
    "leer_xml",
    "limpiar_xml",
    "resolucion_en_info_adicional",
    "separar_envoltorio",
    "xml_a_dict",
]
