"""``/v1/comprobantes``: emitir, consultar, XML, PDF, correo, reproceso."""

from __future__ import annotations

import datetime as dt

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    Query,
    Request,
    Response,
    status,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sri_docs_ec.catalogos import Ambiente
from sri_docs_ec.ride import generar_ride

from ..auth import ClienteAutenticado, obtener_sesion, requiere_consultar, requiere_emitir
from ..db import Comprobante as ComprobanteFila
from ..db import Emisor as EmisorFila
from ..esquemas import (
    AmbienteSRI,
    ComprobanteEntrada,
    ComprobanteSalida,
    CorreoEnvioEntrada,
    CorreoEnvioSalida,
    ListaComprobantes,
    ReinicioEntrada,
)
from ..servicios import ErrorServicio
from ..servicios import correo as svc_correo
from ..servicios import webhooks as svc_webhooks
from ..servicios.emision import Emision

router = APIRouter(prefix="/v1/comprobantes", tags=["comprobantes"])


def _emision(request: Request, sesion: Session) -> Emision:
    return Emision(sesion, request.app.state.config, request.app.state.cifrador)


def _responder(
    request: Request, tareas: BackgroundTasks, emision: Emision, fila: ComprobanteFila
) -> ComprobanteSalida:
    """El comprobante, y sus avisos para después de contestar: el servidor que los recibe puede
    tardar, y quien emite no tiene por qué esperarlo."""
    salida = ComprobanteSalida.desde_fila(fila)
    emision.sesion.commit()  # devuelve la conexión: los avisos abren la suya
    if emision.avisos:
        estado = request.app.state
        tareas.add_task(
            svc_webhooks.entregar,
            estado.sesiones,
            emision.avisos,
            estado.cifrador,
            estado.enviar_webhook,
        )
    return salida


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
        "DEVUELTO o NO_AUTORIZADO (con el detalle del error).\n\n"
        "Mande siempre `Idempotency-Key`: si se corta la conexión, repita la misma petición con la "
        "misma llave y recibirá el comprobante que ya salió, no otro."
    ),
)
def emitir(
    entrada: ComprobanteEntrada,
    request: Request,
    response: Response,
    tareas: BackgroundTasks,
    cliente: ClienteAutenticado = Depends(requiere_emitir),
    sesion: Session = Depends(obtener_sesion),
    llave: str | None = Header(
        None,
        alias="Idempotency-Key",
        min_length=1,
        max_length=255,
        description="Una por cada venta, elegida por usted: su número de pedido o un UUID. Repetida "
        "con los mismos datos devuelve el mismo comprobante, con la cabecera "
        "`Idempotency-Replayed: true`; con otros datos, 422",
    ),
) -> ComprobanteSalida:
    emision = _emision(request, sesion)
    fila, repetida = emision.crear(cliente.id, entrada, llave)
    if repetida:
        response.headers["Idempotency-Replayed"] = "true"
    return _responder(request, tareas, emision, fila)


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
    ambiente: AmbienteSRI | None = Query(None, description="El del SRI con el que se emitió"),
    numero: str | None = Query(None, description="Completo: 001-001-000000123"),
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
    if ambiente:
        condiciones.append(ComprobanteFila.ambiente == Ambiente.desde_texto(ambiente).value)
    if numero:
        condiciones.append(ComprobanteFila.numero == numero.strip())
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
        .order_by(ComprobanteFila.creado.desc(), ComprobanteFila.id.desc())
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
    description=(
        "Sin esperar al worker. Si el SRI no respondió en 24 horas, manda otra vez el mismo XML y "
        "el plazo vuelve a contar. No hace nada con uno que ya terminó, ni con uno que se está "
        "enviando en ese momento."
    ),
)
def procesar(
    clave: str,
    request: Request,
    tareas: BackgroundTasks,
    cliente: ClienteAutenticado = Depends(requiere_emitir),
    sesion: Session = Depends(obtener_sesion),
) -> ComprobanteSalida:
    emision = _emision(request, sesion)
    fila = emision.avanzar(_fila(sesion, cliente, clave), forzar=True)
    return _responder(request, tareas, emision, fila)


@router.post(
    "/{clave}/reiniciar",
    response_model=ComprobanteSalida,
    summary="Tras un DEVUELTO o NO_AUTORIZADO: corregir y volver a enviar",
    description=(
        "Vuelve a armarlo y a firmarlo, con el cuerpo corregido que usted mande (o con el guardado, "
        "si lo que falló fue el certificado o los datos del emisor). Conserva el número, el ambiente "
        "y la clave de acceso, como pide el SRI; la clave solo cambia si cambia la fecha de emisión. "
        "Queda FIRMADO y lo envía el worker, o ahora mismo con `esperar`.\n\n"
        "409 si está autorizado, si el SRI todavía puede contestar o si se envió y no hubo "
        "respuesta: puede que ya lo tenga."
    ),
)
def reiniciar(
    clave: str,
    request: Request,
    tareas: BackgroundTasks,
    entrada: ReinicioEntrada | None = None,
    cliente: ClienteAutenticado = Depends(requiere_emitir),
    sesion: Session = Depends(obtener_sesion),
) -> ComprobanteSalida:
    emision = _emision(request, sesion)
    entrada = entrada or ReinicioEntrada()
    fila = emision.reiniciar(_fila(sesion, cliente, clave), entrada.comprobante, entrada.esperar)
    return _responder(request, tareas, emision, fila)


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
