"""``/v1/emisores``: RUC, certificado, logo, correo y secuenciales (scope ``admin``)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import ClienteAutenticado, obtener_sesion, requiere_admin, requiere_consultar
from ..db import Emisor as EmisorFila
from ..esquemas import (
    CertificadoSalida,
    CorreoEntrada,
    EmisorEntrada,
    EmisorSalida,
    SecuencialSalida,
    nombre_ambiente,
)
from ..servicios import emisores as svc
from ..subidas import leer_archivo

router = APIRouter(prefix="/v1/emisores", tags=["emisores"])

MAX_LOGO = 2 * 1024 * 1024
# Un .p12 con su cadena de certificados pesa unos pocos KB; 256 KB deja margen de sobra.
MAX_P12 = 256 * 1024


@router.post(
    "",
    response_model=EmisorSalida,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar (o actualizar) una empresa emisora",
)
def crear_emisor(
    entrada: EmisorEntrada,
    request: Request,
    cliente: ClienteAutenticado = Depends(requiere_admin),
    sesion: Session = Depends(obtener_sesion),
) -> EmisorSalida:
    fila, _creado = svc.crear_o_actualizar_emisor(
        sesion, cliente.id, entrada, request.app.state.config.ambiente_defecto
    )
    return EmisorSalida.desde_fila(fila)


@router.get("", response_model=list[EmisorSalida], summary="Listar mis empresas emisoras")
def listar_emisores(
    cliente: ClienteAutenticado = Depends(requiere_consultar),
    sesion: Session = Depends(obtener_sesion),
) -> list[EmisorSalida]:
    filas = sesion.scalars(
        select(EmisorFila).where(EmisorFila.cliente_id == cliente.id).order_by(EmisorFila.ruc)
    )
    return [EmisorSalida.desde_fila(f) for f in filas]


@router.get("/{ruc}", response_model=EmisorSalida, summary="Ver una empresa emisora")
def obtener_emisor(
    ruc: str,
    cliente: ClienteAutenticado = Depends(requiere_consultar),
    sesion: Session = Depends(obtener_sesion),
) -> EmisorSalida:
    return EmisorSalida.desde_fila(svc.obtener_emisor(sesion, cliente.id, ruc))


@router.put(
    "/{ruc}/certificado",
    response_model=CertificadoSalida,
    summary="Subir el certificado de firma (.p12) y su clave (se guardan cifrados)",
)
async def subir_certificado(
    ruc: str,
    request: Request,
    archivo: UploadFile = File(description="Archivo .p12 / .pfx"),
    clave: str = Form(description="Contraseña del certificado"),
    cliente: ClienteAutenticado = Depends(requiere_admin),
    sesion: Session = Depends(obtener_sesion),
) -> CertificadoSalida:
    contenido = await leer_archivo(archivo, MAX_P12, "El certificado", request)

    def guardar() -> CertificadoSalida:
        fila = svc.obtener_emisor(sesion, cliente.id, ruc)
        svc.cargar_certificado(sesion, fila, contenido, clave, request.app.state.cifrador)
        return CertificadoSalida.desde_fila(fila)

    return await run_in_threadpool(guardar)


@router.get(
    "/{ruc}/certificado",
    response_model=CertificadoSalida,
    summary="Ver el estado y la vigencia del certificado",
)
def ver_certificado(
    ruc: str,
    cliente: ClienteAutenticado = Depends(requiere_consultar),
    sesion: Session = Depends(obtener_sesion),
) -> CertificadoSalida:
    return CertificadoSalida.desde_fila(svc.obtener_emisor(sesion, cliente.id, ruc))


@router.put(
    "/{ruc}/logo",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Logo para el RIDE (PNG/JPG, máx. 2 MB)",
)
async def subir_logo(
    ruc: str,
    request: Request,
    archivo: UploadFile = File(),
    cliente: ClienteAutenticado = Depends(requiere_admin),
    sesion: Session = Depends(obtener_sesion),
) -> None:
    contenido = await leer_archivo(archivo, MAX_LOGO, "El logo", request)

    def guardar() -> None:
        svc.guardar_logo(sesion, svc.obtener_emisor(sesion, cliente.id, ruc), contenido)

    await run_in_threadpool(guardar)


@router.delete(
    "/{ruc}/logo",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Quitar el logo (el RIDE volverá a mostrar el nombre en su lugar)",
)
def quitar_logo(
    ruc: str,
    cliente: ClienteAutenticado = Depends(requiere_admin),
    sesion: Session = Depends(obtener_sesion),
) -> None:
    svc.guardar_logo(sesion, svc.obtener_emisor(sesion, cliente.id, ruc), None)


@router.put(
    "/{ruc}/correo",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Configurar el correo con el que se envían los comprobantes",
)
def configurar_correo(
    ruc: str,
    entrada: CorreoEntrada,
    request: Request,
    cliente: ClienteAutenticado = Depends(requiere_admin),
    sesion: Session = Depends(obtener_sesion),
) -> None:
    fila = svc.obtener_emisor(sesion, cliente.id, ruc)
    estado = request.app.state
    svc.guardar_correo(sesion, fila, entrada, estado.cifrador, estado.config.destinos_internos)


@router.get(
    "/{ruc}/secuenciales",
    response_model=list[SecuencialSalida],
    summary="Último secuencial por ambiente, tipo y punto de emisión",
)
def secuenciales(
    ruc: str,
    cliente: ClienteAutenticado = Depends(requiere_consultar),
    sesion: Session = Depends(obtener_sesion),
) -> list[SecuencialSalida]:
    fila = svc.obtener_emisor(sesion, cliente.id, ruc)
    return [
        SecuencialSalida(
            ambiente=nombre_ambiente(s.ambiente),
            tipo=s.tipo,
            establecimiento=s.establecimiento,
            punto_emision=s.punto_emision,
            ultimo=s.ultimo,
        )
        for s in svc.secuenciales_de(sesion, fila.id)
    ]
