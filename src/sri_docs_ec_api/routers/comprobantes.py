"""``/v1/comprobantes``: emitir, consultar, XML, PDF, correo, reproceso."""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sri_docs_ec.ride import generar_ride

from ..auth import ClienteAutenticado, obtener_sesion, requiere_consultar, requiere_emitir
from ..db import Comprobante as ComprobanteFila
from ..db import Emisor as EmisorFila
from ..esquemas import (
    ComprobanteEntrada,
    ComprobanteSalida,
    CorreoEnvioEntrada,
    CorreoEnvioSalida,
    ListaComprobantes,
)
from ..servicios import ErrorServicio
from ..servicios import correo as svc_correo
from ..servicios.emision import Emision

router = APIRouter(prefix="/v1/comprobantes", tags=["comprobantes"])


def _emision(request: Request, sesion: Session) -> Emision:
    estado = request.app.state
    return Emision(sesion, estado.config, estado.cifrador, estado.enviar_webhook)


def _fila(sesion: Session, cliente: ClienteAutenticado, clave: str) -> ComprobanteFila:
    fila = sesion.scalar(
        select(ComprobanteFila).where(
            ComprobanteFila.cliente_id == cliente.id, ComprobanteFila.clave_acceso == clave
        )
    )
    if fila is None:
        raise ErrorServicio(404, f"No existe el comprobante {clave}.")
    return fila


@router.post(
    "",
    response_model=ComprobanteSalida,
    status_code=status.HTTP_201_CREATED,
    summary="Emitir un comprobante",
    description=(
        "Genera la clave de acceso y el XML, lo valida contra el XSD, lo firma y, con `esperar=true`, "
        "lo envía al SRI y consulta la autorización. Responde el estado alcanzado: AUTORIZADO, "
        "ENVIADO (el worker sigue consultando), FIRMADO (SRI no disponible, se reintenta), "
        "DEVUELTO o NO_AUTORIZADO (con el detalle del error)."
    ),
)
def emitir(
    entrada: ComprobanteEntrada,
    request: Request,
    cliente: ClienteAutenticado = Depends(requiere_emitir),
    sesion: Session = Depends(obtener_sesion),
) -> ComprobanteSalida:
    fila = _emision(request, sesion).crear(cliente.id, entrada)
    return ComprobanteSalida.desde_fila(fila)


@router.get(
    "", response_model=ListaComprobantes, summary="Listar mis comprobantes (con filtros y páginas)"
)
def listar(
    cliente: ClienteAutenticado = Depends(requiere_consultar),
    sesion: Session = Depends(obtener_sesion),
    estado: str | None = Query(
        None, description="AUTORIZADO, ENVIADO, FIRMADO, DEVUELTO, NO_AUTORIZADO"
    ),
    tipo: str | None = Query(None, description="01, 03, 04, 05, 06, 07"),
    emisor: str | None = Query(None, description="RUC"),
    desde: dt.date | None = Query(None, description="Fecha de emisión mínima"),
    hasta: dt.date | None = Query(None, description="Fecha de emisión máxima"),
    pagina: int = Query(1, ge=1),
    por_pagina: int = Query(50, ge=1, le=500),
) -> ListaComprobantes:
    condiciones = [ComprobanteFila.cliente_id == cliente.id]
    if estado:
        condiciones.append(ComprobanteFila.estado == estado.upper())
    if tipo:
        condiciones.append(ComprobanteFila.tipo == tipo)
    if emisor:
        condiciones.append(ComprobanteFila.emisor.has(EmisorFila.ruc == emisor))
    if desde:
        condiciones.append(ComprobanteFila.fecha_emision >= dt.datetime.combine(desde, dt.time()))
    if hasta:
        condiciones.append(ComprobanteFila.fecha_emision <= dt.datetime.combine(hasta, dt.time.max))
    total = (
        sesion.scalar(select(func.count()).select_from(ComprobanteFila).where(*condiciones)) or 0
    )
    filas = sesion.scalars(
        select(ComprobanteFila)
        .where(*condiciones)
        .order_by(ComprobanteFila.creado.desc())
        .offset((pagina - 1) * por_pagina)
        .limit(por_pagina)
    )
    return ListaComprobantes(
        total=total, pagina=pagina, por_pagina=por_pagina,
        items=[ComprobanteSalida.desde_fila(f) for f in filas],
    )  # fmt: skip


@router.get("/{clave}", response_model=ComprobanteSalida, summary="Ver el estado de un comprobante")
def consultar(
    clave: str,
    cliente: ClienteAutenticado = Depends(requiere_consultar),
    sesion: Session = Depends(obtener_sesion),
) -> ComprobanteSalida:
    return ComprobanteSalida.desde_fila(_fila(sesion, cliente, clave))


@router.get(
    "/{clave}/xml", summary="Descargar el XML (autorizado, o firmado si el SRI aún no lo autorizó)"
)
def xml(
    clave: str,
    cliente: ClienteAutenticado = Depends(requiere_consultar),
    sesion: Session = Depends(obtener_sesion),
) -> Response:
    fila = _fila(sesion, cliente, clave)
    if fila.xml_autorizado:
        contenido: bytes = fila.xml_autorizado.encode("utf-8")
        sufijo = ""
    elif fila.xml_firmado:
        contenido, sufijo = fila.xml_firmado, "_firmado"
    else:
        contenido, sufijo = fila.xml_generado or b"", "_generado"
    return Response(
        contenido,
        media_type="application/xml",
        headers={
            "Content-Disposition": f'attachment; filename="{clave}{sufijo}.xml"',
            "X-SriDocs-Estado": fila.estado,
        },
    )


@router.get("/{clave}/pdf", summary="Descargar el PDF (RIDE) para entregar al cliente")
def pdf(
    clave: str,
    request: Request,
    cliente: ClienteAutenticado = Depends(requiere_consultar),
    sesion: Session = Depends(obtener_sesion),
) -> Response:
    fila = _fila(sesion, cliente, clave)
    proceso = _emision(request, sesion).proceso_de(fila)
    contenido = generar_ride(proceso, logo=fila.emisor.logo)
    return Response(
        contenido,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{clave}.pdf"',
            "X-SriDocs-Estado": fila.estado,
        },
    )


@router.post(
    "/{clave}/procesar",
    response_model=ComprobanteSalida,
    summary="Reintentar ahora el envío o la consulta de autorización",
)
def procesar(
    clave: str,
    request: Request,
    cliente: ClienteAutenticado = Depends(requiere_emitir),
    sesion: Session = Depends(obtener_sesion),
) -> ComprobanteSalida:
    fila = _fila(sesion, cliente, clave)
    fila.proximo_intento = None
    return ComprobanteSalida.desde_fila(_emision(request, sesion).procesar(fila))


@router.post(
    "/{clave}/reiniciar",
    response_model=ComprobanteSalida,
    summary="Tras un DEVUELTO o NO_AUTORIZADO: clave nueva, XML regenerado y firmado",
    description=(
        "Úselo después de cambiar el certificado o el ambiente del emisor. Conserva el número "
        "y los datos guardados del comprobante y del emisor; solo cambia la clave de acceso y "
        "vuelve a firmar. Si el error está en los datos, emita un comprobante nuevo. Luego "
        "llame a /procesar o deje al worker."
    ),
)
def reiniciar(
    clave: str,
    request: Request,
    cliente: ClienteAutenticado = Depends(requiere_emitir),
    sesion: Session = Depends(obtener_sesion),
) -> ComprobanteSalida:
    fila = _fila(sesion, cliente, clave)
    return ComprobanteSalida.desde_fila(_emision(request, sesion).reiniciar(fila))


@router.post(
    "/{clave}/correo",
    response_model=CorreoEnvioSalida,
    summary="Enviar el XML y el PDF al cliente por correo",
)
def correo(
    clave: str,
    request: Request,
    entrada: CorreoEnvioEntrada | None = None,
    cliente: ClienteAutenticado = Depends(requiere_emitir),
    sesion: Session = Depends(obtener_sesion),
) -> CorreoEnvioSalida:
    fila = _fila(sesion, cliente, clave)
    if fila.estado != "AUTORIZADO":
        raise ErrorServicio(
            409, f"El comprobante está {fila.estado}; solo se envían los AUTORIZADOS."
        )
    estado = request.app.state
    return svc_correo.enviar(
        sesion,
        _emision(request, sesion),
        fila,
        entrada or CorreoEnvioEntrada(),
        estado.cifrador,
        memoria=estado.correo_memoria,
    )
