"""Emisión: del JSON al comprobante persistido, pasando por el ``Pipeline`` de la librería.

La API guarda el ``Proceso`` de la librería campo a campo en la tabla
``comprobantes`` y lo reconstruye para cada paso, así el worker y las rutas
comparten exactamente la misma lógica.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.orm import Session

from sri_docs_ec.catalogos import Ambiente, TipoComprobante
from sri_docs_ec.estados import Estado
from sri_docs_ec.firma import ErrorFirma
from sri_docs_ec.modelos import Autorizacion, Comprobante, MensajeSRI, modelo_para
from sri_docs_ec.modelos.base import CONTEXTO_LECTURA
from sri_docs_ec.pipeline import Pipeline, Proceso
from sri_docs_ec.sri import ErrorSRI, SRINoDisponible
from sri_docs_ec.xml import ErrorXSD
from sri_docs_ec.xml.generar import ErrorGeneracion

from ..auth import Cifrador
from ..config import Config
from ..db import Comprobante as ComprobanteFila
from ..db import Emisor as EmisorFila
from ..db import ahora
from ..esquemas import ComprobanteEntrada
from . import emisores as svc_emisores
from . import webhooks as svc_webhooks
from .errores import ErrorServicio

logger = logging.getLogger(__name__)

ESTADOS_PENDIENTES = (Estado.FIRMADO.value, Estado.ENVIADO.value)
ESTADOS_FINALES = (Estado.AUTORIZADO.value, Estado.NO_AUTORIZADO.value, Estado.DEVUELTO.value)
ESPERA_EN_PROCESO = 30.0  # segundos antes de volver a consultar un ENVIADO sin resultado
# Reserva de una fila que la propia petición va a procesar en línea: el worker no la toma.
RESERVA_EN_LINEA = 120.0


def _detalle_validacion(e: ValidationError) -> list[dict[str, Any]]:
    return [
        {"campo": ".".join(str(p) for p in err["loc"]), "mensaje": err["msg"]} for err in e.errors()
    ]


class Emision:
    """Casos de uso de la emisión sobre una sesión de base de datos.

    Rutas y worker crean una instancia por petición o por pasada: ``crear`` (JSON →
    fila FIRMADA, y procesada en línea si ``esperar``), ``procesar`` (enviar/autorizar
    con el ``Pipeline``), ``reiniciar`` (clave nueva tras un rechazo) y
    ``procesar_pendientes`` (una pasada del worker).
    """

    def __init__(
        self,
        sesion: Session,
        config: Config,
        cifrador: Cifrador,
        enviar_webhook: Callable[..., int] | None = None,
    ):
        self.sesion = sesion
        self.config = config
        self.cifrador = cifrador
        self.enviar_webhook = enviar_webhook

    # -- construcción -------------------------------------------------------

    def construir_modelo(
        self, tipo: TipoComprobante, datos: dict[str, Any], emisor: EmisorFila
    ) -> Comprobante:
        datos = dict(datos)
        datos.pop("emisor", None)
        datos.pop("clave_acceso", None)
        datos["emisor"] = emisor.datos
        datos["ambiente"] = emisor.ambiente
        datos.setdefault("establecimiento", "001")
        datos.setdefault("punto_emision", "001")
        try:
            return modelo_para(tipo).model_validate(datos)
        except ValidationError as e:
            raise ErrorServicio(422, _detalle_validacion(e)) from e

    def crear(self, cliente_id: int, entrada: ComprobanteEntrada) -> ComprobanteFila:
        emisor = svc_emisores.obtener_emisor(self.sesion, cliente_id, entrada.emisor)
        firmador = svc_emisores.firmador_de(emisor, self.cifrador)

        datos = dict(entrada.comprobante)
        # Secuencial: el siguiente del punto de emisión, salvo que el cliente lo imponga.
        tipo = entrada.tipo
        estab = _serie(datos.get("establecimiento", "001"))
        pto = _serie(datos.get("punto_emision", "001"))
        propuesto = _secuencial_propuesto(datos.get("secuencial"))
        datos["establecimiento"], datos["punto_emision"] = estab, pto
        datos["secuencial"] = svc_emisores.siguiente_secuencial(
            self.sesion, emisor.id, tipo.value, estab, pto, propuesto
        )
        modelo = self.construir_modelo(tipo, datos, emisor)

        pipeline = self._pipeline(firmador, emisor)
        proceso = Proceso(comprobante=modelo)
        try:
            pipeline.firmar(proceso)
        except (ErrorXSD, ErrorGeneracion, ValueError) as e:
            self.sesion.rollback()
            raise ErrorServicio(422, f"El comprobante no pasa la validación: {e}") from e
        except ErrorFirma as e:
            self.sesion.rollback()
            raise ErrorServicio(500, f"No se pudo firmar: {e}") from e

        fila = ComprobanteFila(
            cliente_id=cliente_id,
            emisor_id=emisor.id,
            tipo=tipo.value,
            establecimiento=estab,
            punto_emision=pto,
            secuencial=modelo.secuencial,
            numero=modelo.numero,
            clave_acceso=proceso.clave_acceso or "",
            estado=proceso.estado.value,
            fecha_emision=dt.datetime.combine(modelo.fecha_emision, dt.time()),
            modelo=modelo.model_dump(mode="json"),
        )
        receptor = modelo.receptor
        if receptor is not None:
            fila.receptor_identificacion = receptor.identificacion
            fila.receptor_nombre = receptor.razon_social
            fila.receptor_email = receptor.email
        total = getattr(modelo, "importe_total", None)
        fila.importe_total = str(total) if total is not None else None
        self.guardar(fila, proceso)
        if entrada.esperar:
            # Reservada hasta que esta petición termine de procesarla: si el worker pasara
            # entre el commit y procesar(), los dos enviarían la misma clave al SRI.
            fila.proximo_intento = ahora() + dt.timedelta(seconds=RESERVA_EN_LINEA)
        self.sesion.add(fila)
        try:
            self.sesion.commit()
        except IntegrityError as e:
            self.sesion.rollback()
            raise ErrorServicio(
                409,
                f"Ya existe el comprobante {modelo.numero} del tipo {tipo.value} para este emisor.",
            ) from e
        self.sesion.refresh(fila)
        if entrada.esperar:
            self.procesar(fila)
        return fila

    # -- proceso <-> fila ----------------------------------------------------

    def proceso_de(self, fila: ComprobanteFila) -> Proceso:
        modelo = modelo_para(fila.tipo).model_validate(fila.modelo, context=CONTEXTO_LECTURA)
        modelo.clave_acceso = fila.clave_acceso or None
        return Proceso(
            comprobante=modelo,
            estado=Estado(fila.estado),
            clave_acceso=fila.clave_acceso or None,
            xml_generado=fila.xml_generado,
            xml_firmado=fila.xml_firmado,
            autorizacion=Autorizacion.model_validate(fila.autorizacion)
            if fila.autorizacion
            else None,
            mensajes_sri=[MensajeSRI.model_validate(m) for m in (fila.mensajes or [])],
            ultimo_error=fila.ultimo_error or "",
            intentos_envio=fila.intentos_envio,
        )

    def guardar(self, fila: ComprobanteFila, proceso: Proceso) -> None:
        fila.estado = proceso.estado.value
        fila.clave_acceso = proceso.clave_acceso or fila.clave_acceso
        fila.xml_generado = proceso.xml_generado
        fila.xml_firmado = proceso.xml_firmado
        fila.xml_autorizado = proceso.xml_autorizado
        fila.autorizacion = (
            proceso.autorizacion.model_dump(mode="json") if proceso.autorizacion else None
        )
        fila.mensajes = [m.model_dump(mode="json") for m in proceso.mensajes_sri]
        fila.ultimo_error = proceso.ultimo_error
        fila.intentos_envio = proceso.intentos_envio
        fila.modelo = proceso.comprobante.model_dump(mode="json")

    def _pipeline(self, firmador, emisor: EmisorFila) -> Pipeline:
        return Pipeline(
            firmador,
            Ambiente(emisor.ambiente),
            reintentos_autorizacion=self.config.reintentos_autorizacion,
            intervalo_autorizacion=self.config.intervalo_autorizacion,
            timeout=self.config.timeout_sri,
        )

    # -- avance -------------------------------------------------------------------

    def _bloquear(self, fila: ComprobanteFila, saltar_bloqueadas: bool = False) -> bool:
        """Recarga la fila con ``SELECT ... FOR UPDATE`` (PostgreSQL) hasta el próximo commit.

        Así la API en línea, ``/procesar`` y uno o varios workers no avanzan el mismo
        comprobante a la vez (doble envío al SRI, doble webhook, "gana el último").
        Con ``saltar_bloqueadas`` no espera: devuelve ``False`` si otro la tiene.
        En SQLite no hay bloqueo de fila; su candado de escritor hace el trabajo.
        """
        try:
            self.sesion.refresh(
                fila, with_for_update={"skip_locked": True} if saltar_bloqueadas else True
            )
        except InvalidRequestError:
            return False
        return True

    def procesar(self, fila: ComprobanteFila, _bloqueada: bool = False) -> ComprobanteFila:
        """Sigue el ciclo desde el estado actual (enviar y/o autorizar) y persiste.

        Los errores de red no se propagan: el comprobante queda con
        ``proximo_intento`` para que el worker lo reintente con backoff.
        """
        if fila.estado not in ESTADOS_PENDIENTES:
            return fila
        if not _bloqueada:
            self._bloquear(fila)
            if fila.estado not in ESTADOS_PENDIENTES:  # otro proceso lo terminó mientras tanto
                return fila
        emisor = fila.emisor
        firmador = svc_emisores.firmador_de(emisor, self.cifrador)
        pipeline = self._pipeline(firmador, emisor)
        proceso = self.proceso_de(fila)
        estado_previo = fila.estado
        try:
            pipeline.continuar(proceso)
            espera = ESPERA_EN_PROCESO if proceso.estado is Estado.ENVIADO else None
        except SRINoDisponible:
            espera = min(
                30.0 * 2 ** max(proceso.intentos_envio - 1, 0), self.config.worker_backoff_maximo
            )
        except ErrorSRI as e:  # respuesta inválida u otro error del cliente: también se reintenta
            logger.warning("Error SRI con %s: %s", fila.clave_acceso, e)
            proceso.ultimo_error = str(e)
            espera = ESPERA_EN_PROCESO
        self.guardar(fila, proceso)
        fila.proximo_intento = (
            ahora() + dt.timedelta(seconds=espera) if espera is not None else None
        )
        self.sesion.commit()
        if fila.estado != estado_previo:
            self._notificar(fila)
        return fila

    def reiniciar(self, fila: ComprobanteFila) -> ComprobanteFila:
        """DEVUELTO / NO_AUTORIZADO -> clave nueva, XML regenerado y firmado otra vez."""
        emisor = fila.emisor
        firmador = svc_emisores.firmador_de(emisor, self.cifrador)
        pipeline = self._pipeline(firmador, emisor)
        self._bloquear(fila)  # que el worker no esté enviando la clave vieja a la vez
        proceso = self.proceso_de(fila)
        try:
            pipeline.reiniciar(proceso)
        except ValueError as e:
            raise ErrorServicio(409, str(e)) from e
        try:
            pipeline.firmar(proceso)
        except (ErrorXSD, ErrorGeneracion, ValueError) as e:
            self.sesion.rollback()
            raise ErrorServicio(422, f"El comprobante no pasa la validación: {e}") from e
        except ErrorFirma as e:
            self.sesion.rollback()
            raise ErrorServicio(500, f"No se pudo firmar: {e}") from e
        self.guardar(fila, proceso)
        fila.proximo_intento = None
        self.sesion.commit()
        return fila

    def pendientes(self, limite: int = 50) -> list[ComprobanteFila]:
        consulta = (
            select(ComprobanteFila)
            .where(
                ComprobanteFila.estado.in_(ESTADOS_PENDIENTES),
                (ComprobanteFila.proximo_intento.is_(None))
                | (ComprobanteFila.proximo_intento <= ahora()),
            )
            .order_by(ComprobanteFila.actualizado)
            .limit(limite)
        )
        return list(self.sesion.scalars(consulta))

    def procesar_pendientes(self, limite: int = 50) -> int:
        """Una pasada del worker. Devuelve cuántos comprobantes tocó.

        Un fallo en un comprobante nunca detiene a los demás: la fila queda con
        ``ultimo_error`` y un ``proximo_intento`` futuro y la pasada sigue. Si no fuera
        así, una fila que siempre falla saldría la primera en cada pasada y bloquearía
        la cola entera.
        """
        tocadas = 0
        for fila in self.pendientes(limite):
            if not self._bloquear(fila, saltar_bloqueadas=True):
                continue  # otro worker (o una petición) la tiene en este momento
            vencida = fila.proximo_intento is None or fila.proximo_intento <= ahora()
            if fila.estado not in ESTADOS_PENDIENTES or not vencida:
                continue  # la procesó o la reservó otro entre la consulta y el candado
            tocadas += 1
            try:
                self.procesar(fila, _bloqueada=True)
            except Exception as e:  # noqa: BLE001 (una fila rota no bloquea la cola)
                self._aplazar(fila, e)
        return tocadas

    def _aplazar(self, fila: ComprobanteFila, error: Exception) -> None:
        """Deja la fila con el error y una espera antes del siguiente intento."""
        self.sesion.rollback()
        if isinstance(error, ErrorServicio):  # p. ej. certificado retirado: no cambia solo
            logger.error("No se pudo procesar %s: %s", fila.clave_acceso, error)
            espera = self.config.worker_backoff_maximo
        else:
            logger.exception("Error inesperado procesando %s", fila.clave_acceso)
            espera = min(
                ESPERA_EN_PROCESO * 2 ** max(fila.intentos_envio, 0),
                self.config.worker_backoff_maximo,
            )
        fila.ultimo_error = str(error)
        fila.proximo_intento = ahora() + dt.timedelta(seconds=espera)
        self.sesion.commit()

    # -- webhooks ---------------------------------------------------------------

    def _notificar(self, fila: ComprobanteFila) -> None:
        try:
            svc_webhooks.notificar(
                self.sesion, fila, fila.estado, self.enviar_webhook, self.cifrador
            )
        except Exception:  # noqa: BLE001 (un webhook roto no afecta a la emisión)
            logger.exception("Fallo notificando webhooks de %s", fila.clave_acceso)


def _serie(valor: Any) -> str:
    if isinstance(valor, int):
        return f"{valor:03d}"
    return str(valor).strip().zfill(3)


def _secuencial_propuesto(valor: Any) -> int | None:
    """``None`` (o vacío) = lo asigna la API; si viene, debe ser un entero de 1 a 999999999."""
    if valor is None or valor == "":
        return None
    try:
        numero = int(str(valor).strip())
    except ValueError:
        raise ErrorServicio(
            422, f"secuencial no válido: {valor!r} (entero de 1 a 999999999)"
        ) from None
    if not 1 <= numero <= 999_999_999:
        raise ErrorServicio(422, f"secuencial fuera de rango: {numero} (de 1 a 999999999)")
    return numero
