"""``/v1/webhooks``: URLs a notificar cuando un comprobante cambia de estado (scope ``admin``)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import ClienteAutenticado, generar_secreto, obtener_sesion, requiere_admin
from ..db import EntregaWebhook, Webhook
from ..esquemas import EntregaSalida, WebhookEntrada, WebhookSalida
from ..redes import comprobar_url_externa
from ..servicios import ErrorServicio
from ..servicios.webhooks import cifrar_secreto

router = APIRouter(prefix="/v1/webhooks", tags=["webhooks"])


def _webhook(sesion: Session, cliente: ClienteAutenticado, id_webhook: int) -> Webhook:
    fila = sesion.scalar(
        select(Webhook).where(Webhook.id == id_webhook, Webhook.cliente_id == cliente.id)
    )
    if fila is None:
        raise ErrorServicio(404, f"No existe el webhook {id_webhook}.")
    return fila


@router.post(
    "",
    response_model=WebhookSalida,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar un aviso automático (webhook) a su sistema",
    description=(
        "Se hace un POST JSON a la URL con las cabeceras `X-SriDocs-Evento`, `X-SriDocs-Entrega`, "
        "`X-SriDocs-Intento` y `X-SriDocs-Firma` (`sha256=<HMAC-SHA256 del cuerpo con el "
        "secreto>`). El secreto solo se devuelve en esta respuesta; se guarda cifrado. Si su "
        "servidor no responde 2xx, o no se puede conectar, el worker reintenta a los 1, 5, 30 y "
        "120 minutos. Las redirecciones no se siguen y también cuentan como fallo."
    ),
)
def crear(
    entrada: WebhookEntrada,
    request: Request,
    cliente: ClienteAutenticado = Depends(requiere_admin),
    sesion: Session = Depends(obtener_sesion),
) -> WebhookSalida:
    try:
        url = comprobar_url_externa(entrada.url, request.app.state.config.destinos_internos)
    except ValueError as e:
        raise ErrorServicio(422, [{"campo": "url", "mensaje": str(e)}]) from e
    secreto = entrada.secreto or generar_secreto(24)
    fila = Webhook(
        cliente_id=cliente.id,
        url=url,
        secreto=cifrar_secreto(secreto, request.app.state.cifrador),
        eventos=" ".join(entrada.eventos),
    )
    sesion.add(fila)
    sesion.commit()
    sesion.refresh(fila)
    return WebhookSalida.desde_fila(fila, secreto)


@router.get("", response_model=list[WebhookSalida], summary="Listar mis webhooks activos")
def listar(
    cliente: ClienteAutenticado = Depends(requiere_admin),
    sesion: Session = Depends(obtener_sesion),
) -> list[WebhookSalida]:
    filas = sesion.scalars(
        select(Webhook)
        .where(Webhook.cliente_id == cliente.id, Webhook.activo.is_(True))
        .order_by(Webhook.id)
    )
    return [WebhookSalida.desde_fila(f) for f in filas]


@router.delete(
    "/{id_webhook}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Dar de baja un webhook",
    description=(
        "Deja de recibir avisos y desaparece del listado. Sus entregas anteriores se "
        "conservan y siguen consultables en `/v1/webhooks/{id}/entregas`."
    ),
)
def eliminar(
    id_webhook: int,
    cliente: ClienteAutenticado = Depends(requiere_admin),
    sesion: Session = Depends(obtener_sesion),
) -> None:
    fila = _webhook(sesion, cliente, id_webhook)
    fila.activo = False
    sesion.commit()


@router.get(
    "/{id_webhook}/entregas",
    response_model=list[EntregaSalida],
    summary="Últimos 100 avisos enviados",
)
def entregas(
    id_webhook: int,
    cliente: ClienteAutenticado = Depends(requiere_admin),
    sesion: Session = Depends(obtener_sesion),
) -> list[EntregaSalida]:
    fila = _webhook(sesion, cliente, id_webhook)
    filas = sesion.scalars(
        select(EntregaWebhook)
        .where(EntregaWebhook.webhook_id == fila.id)
        .order_by(EntregaWebhook.id.desc())
        .limit(100)
    )
    return [EntregaSalida.desde_fila(e) for e in filas]
