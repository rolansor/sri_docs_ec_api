"""Emisión: del JSON al comprobante guardado, pasando por el ``Pipeline`` de la librería.

La API guarda el ``Proceso`` de la librería campo a campo en la tabla ``comprobantes`` y lo
reconstruye para cada paso, así el worker y las rutas comparten exactamente la misma lógica.

Avanzar un comprobante tiene tres pasos, para que la base no quede tomada mientras el SRI contesta:
reservarlo, para que nadie más lo toque; hablar con el SRI, sin ninguna transacción abierta; y
guardar el resultado junto con sus avisos.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sri_docs_ec.catalogos import Ambiente, TipoComprobante
from sri_docs_ec.estados import Estado
from sri_docs_ec.firma import Firmador
from sri_docs_ec.modelos import Autorizacion, Comprobante, MensajeSRI, modelo_para
from sri_docs_ec.modelos.base import CONTEXTO_LECTURA
from sri_docs_ec.pipeline import Pipeline, Proceso
from sri_docs_ec.sri import ErrorSRI, SRINoDisponible
from sri_docs_ec.sri.autorizacion import PLAZO_RESPUESTA, SIN_RESPUESTA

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
ESPERA_MINIMA = 30.0  # segundos entre dos intentos del worker
MAX_CAIDAS = 3  # seguidas: con ellas el worker deja ese ambiente del SRI para la pasada siguiente
#: Evento del webhook cuando se cumple el plazo del SRI. No es un estado: sigue ``ENVIADO``.
EVENTO_SIN_RESPUESTA = "SIN_RESPUESTA"


class Emision:
    """Casos de uso de la emisión sobre una sesión de base de datos.

    Rutas y worker crean una instancia por petición o por pasada: ``crear`` (JSON → comprobante
    firmado, y enviado si ``esperar``), ``avanzar`` (enviar o preguntar), ``reiniciar`` (corregir
    un rechazado) y ``procesar_pendientes`` (una pasada del worker).
    """

    def __init__(self, sesion: Session, config: Config, cifrador: Cifrador):
        self.sesion = sesion
        self.config = config
        self.cifrador = cifrador
        #: Las entregas de webhook que se anotaron y falta mandar.
        self.avisos: list[int] = []

    # -- emitir y corregir -----------------------------------------------------------------------

    def crear(
        self, cliente_id: int, entrada: ComprobanteEntrada, llave: str | None = None
    ) -> tuple[ComprobanteFila, bool]:
        """Numera, firma y guarda; si ``esperar``, también envía. Devuelve ``(fila, repetida)``.

        ``llave`` identifica la petición: repetida con los mismos datos devuelve el comprobante que
        ya salió, en vez de emitir otro.
        """
        huella = _huella(entrada) if llave else None
        if llave and (previa := self._emitida_con(cliente_id, llave, huella)):
            return self._repetir(previa, entrada), True

        emisor = svc_emisores.obtener_emisor(self.sesion, cliente_id, entrada.emisor)
        firmador = svc_emisores.firmador_de(emisor, self.cifrador)
        tipo, ambiente = entrada.tipo, emisor.ambiente
        datos = dict(entrada.comprobante)
        estab = datos["establecimiento"] = _serie("establecimiento", datos.get("establecimiento"))
        pto = datos["punto_emision"] = _serie("punto_emision", datos.get("punto_emision"))
        # El siguiente de su punto de emisión, salvo que el cliente lo imponga.
        datos["secuencial"] = svc_emisores.siguiente_secuencial(
            self.sesion, emisor.id, ambiente, tipo.value, estab, pto,
            _secuencial(datos.get("secuencial")),
        )  # fmt: skip
        proceso = Proceso(comprobante=self._modelo(tipo, datos, emisor, ambiente))
        self._firmar(firmador, ambiente, proceso)

        fila = ComprobanteFila(
            cliente_id=cliente_id,
            emisor_id=emisor.id,
            ambiente=ambiente,
            tipo=tipo.value,
            establecimiento=estab,
            punto_emision=pto,
            secuencial=proceso.comprobante.secuencial,
            numero=proceso.comprobante.numero,
            clave_idempotencia=llave,
            huella_peticion=huella,
        )
        hasta = self._programar(fila, proceso, entrada.esperar)
        self.sesion.add(fila)
        try:
            self.sesion.commit()
        except IntegrityError as e:
            self.sesion.rollback()
            # Dos peticiones a la vez con la misma llave: la otra llegó antes.
            if llave and (previa := self._emitida_con(cliente_id, llave, huella)):
                return self._repetir(previa, entrada), True
            raise self._numero_repetido(fila) from e
        if hasta is not None:
            self._avanzar(fila, hasta)
        return fila, False

    def reiniciar(
        self,
        fila: ComprobanteFila,
        corregido: dict[str, Any] | None = None,
        esperar: bool = False,
    ) -> ComprobanteFila:
        """Vuelve a armar y a firmar un comprobante rechazado, o uno que nunca se envió.

        Toma los datos y el certificado que el emisor tiene ahora y, si llega, el cuerpo corregido.
        Conserva el número, el ambiente y la clave de acceso, como pide el SRI; la clave solo cambia
        si cambia la fecha de emisión, que va dentro de ella.
        """
        firmador = svc_emisores.firmador_de(fila.emisor, self.cifrador)
        self.sesion.refresh(fila, with_for_update=True)
        if fila.reservado_hasta is not None:  # vencida también: se cortó a mitad de un envío
            raise ErrorServicio(
                409,
                "El comprobante se está enviando, o el envío se cortó a medias, y puede que el SRI ya "
                "lo tenga. Repita en unos minutos, cuando se sepa qué contestó.",
            )
        proceso = self.proceso_de(fila)
        try:
            self._pipeline(None, fila.ambiente).reiniciar(proceso)
        except ValueError as e:
            raise ErrorServicio(409, str(e)) from e
        datos = _con_su_numero(fila, fila.modelo if corregido is None else corregido)
        proceso.comprobante = self._modelo(
            TipoComprobante(fila.tipo), datos, fila.emisor, fila.ambiente
        )
        self._firmar(firmador, fila.ambiente, proceso)
        fila.enviado = None
        hasta = self._programar(fila, proceso, esperar)
        self.sesion.commit()
        if hasta is not None:
            self._avanzar(fila, hasta)
        return fila

    def _modelo(
        self, tipo: TipoComprobante, datos: dict[str, Any], emisor: EmisorFila, ambiente: str
    ) -> Comprobante:
        datos = {k: v for k, v in datos.items() if k != "clave_acceso"}
        datos |= {"emisor": emisor.datos, "ambiente": ambiente}
        try:
            return modelo_para(tipo).model_validate(datos)
        except ValidationError as e:
            self.sesion.rollback()  # suelta el número que se había tomado
            detalle = [
                {"campo": ".".join(str(p) for p in error["loc"]), "mensaje": error["msg"]}
                for error in e.errors()
            ]
            raise ErrorServicio(422, detalle) from e

    def _firmar(self, firmador: Firmador, ambiente: str, proceso: Proceso) -> None:
        try:
            self._pipeline(firmador, ambiente).firmar(proceso)
        except ValueError as e:  # el XSD, la generación del XML o la firma
            self.sesion.rollback()
            raise ErrorServicio(422, f"El comprobante no pasa la validación: {e}") from e

    def _programar(
        self, fila: ComprobanteFila, proceso: Proceso, esperar: bool
    ) -> dt.datetime | None:
        """Pone en la fila lo recién firmado. Con ``esperar`` nace reservada para esta petición."""
        modelo = proceso.comprobante
        fila.fecha_emision = dt.datetime.combine(modelo.fecha_emision, dt.time())
        receptor = modelo.receptor
        fila.receptor_identificacion = receptor.identificacion if receptor else None
        fila.receptor_nombre = receptor.razon_social if receptor else None
        fila.receptor_email = receptor.email if receptor else None
        total = getattr(modelo, "importe_total", None)
        fila.importe_total = str(total) if total is not None else None
        self._guardar(fila, proceso)
        fila.proximo_intento = ahora()
        fila.reservado_hasta = self._vence_la_reserva() if esperar else None
        return fila.reservado_hasta

    # -- peticiones repetidas ----------------------------------------------------------------------

    def _emitida_con(
        self, cliente_id: int, llave: str, huella: str | None
    ) -> ComprobanteFila | None:
        """El comprobante que ya salió con esa llave. 422 si se había usado con otros datos."""
        fila = self.sesion.scalar(
            select(ComprobanteFila).where(
                ComprobanteFila.cliente_id == cliente_id,
                ComprobanteFila.clave_idempotencia == llave,
            )
        )
        if fila is not None and fila.huella_peticion != huella:
            raise ErrorServicio(
                422,
                f"Idempotency-Key {llave!r} ya se usó con otros datos: con ella salió el "
                f"comprobante {fila.numero} ({fila.clave_acceso}). Para emitir otro, use otra.",
            )
        return fila

    def _repetir(self, fila: ComprobanteFila, entrada: ComprobanteEntrada) -> ComprobanteFila:
        """Si a la primera petición no le dio tiempo de enviarlo y ya le toca, lo envía esta."""
        return self.avanzar(fila) if entrada.esperar else fila

    def _numero_repetido(self, fila: ComprobanteFila) -> ErrorServicio:
        """409 que dice cuál es el que ya tiene ese número, para poder consultarlo."""
        existente = self.sesion.scalar(
            select(ComprobanteFila).where(
                ComprobanteFila.emisor_id == fila.emisor_id,
                ComprobanteFila.ambiente == fila.ambiente,
                ComprobanteFila.tipo == fila.tipo,
                ComprobanteFila.numero == fila.numero,
            )
        )
        cual = f": {existente.clave_acceso}, {existente.estado}" if existente is not None else ""
        return ErrorServicio(
            409,
            f"Ya existe el comprobante {fila.numero} del tipo {fila.tipo} de este emisor{cual}.",
        )

    # -- proceso <-> fila ----------------------------------------------------------------------------

    def proceso_de(self, fila: ComprobanteFila) -> Proceso:
        modelo = modelo_para(fila.tipo).model_validate(fila.modelo, context=CONTEXTO_LECTURA)
        modelo.clave_acceso = fila.clave_acceso
        return Proceso(
            comprobante=modelo,
            estado=Estado(fila.estado),
            clave_acceso=fila.clave_acceso,
            xml_generado=fila.xml_generado,
            xml_firmado=fila.xml_firmado,
            autorizacion=Autorizacion.model_validate(fila.autorizacion)
            if fila.autorizacion
            else None,
            rechazo_anterior=dt.datetime.fromisoformat(fila.rechazo_anterior)
            if fila.rechazo_anterior
            else None,
            mensajes_sri=[MensajeSRI.model_validate(m) for m in (fila.mensajes or [])],
            ultimo_error=fila.ultimo_error or "",
            intentos_envio=fila.intentos_envio,
        )

    def _guardar(self, fila: ComprobanteFila, proceso: Proceso) -> None:
        fila.estado = proceso.estado.value
        fila.clave_acceso = proceso.clave_acceso
        fila.xml_generado = proceso.xml_generado
        fila.xml_firmado = proceso.xml_firmado
        fila.xml_autorizado = proceso.xml_autorizado
        fila.autorizacion = (
            proceso.autorizacion.model_dump(mode="json") if proceso.autorizacion else None
        )
        fila.rechazo_anterior = (
            proceso.rechazo_anterior.isoformat() if proceso.rechazo_anterior else None
        )
        fila.mensajes = [m.model_dump(mode="json") for m in proceso.mensajes_sri]
        fila.ultimo_error = proceso.ultimo_error
        fila.intentos_envio = proceso.intentos_envio
        fila.modelo = proceso.comprobante.model_dump(mode="json")

    def _pipeline(self, firmador: Firmador | None, ambiente: str) -> Pipeline:
        """Con el ambiente del comprobante: el del emisor puede haber cambiado desde que se firmó."""
        return Pipeline(
            firmador,
            Ambiente(ambiente),
            reintentos_autorizacion=self.config.reintentos_autorizacion,
            intervalo_autorizacion=self.config.intervalo_autorizacion,
            timeout=self.config.timeout_sri,
        )

    # -- avanzar ---------------------------------------------------------------------------------------

    def avanzar(self, fila: ComprobanteFila, forzar: bool = False) -> ComprobanteFila:
        """Sigue el ciclo desde donde quedó (enviar o preguntar) y guarda el resultado.

        Con ``forzar`` no espera a ``proximo_intento``. Si otro lo está enviando en este momento, lo
        deja como está.
        """
        hasta = self._reservar(fila, forzar)
        if hasta is not None:
            self._avanzar(fila, hasta)
        return fila

    def _vence_la_reserva(self) -> dt.datetime:
        return ahora() + dt.timedelta(seconds=self.config.reserva)

    def _reservar(self, fila: ComprobanteFila, forzar: bool = False) -> dt.datetime | None:
        """Hasta cuándo queda reservado, o ``None`` si no hay nada que hacer o lo tiene otro.

        Es un solo ``UPDATE`` con su condición: aunque lleguen a la vez la API, ``/procesar`` y
        varios workers, la base se lo da a uno.
        """
        momento, hasta = ahora(), self._vence_la_reserva()
        condiciones = [
            ComprobanteFila.id == fila.id,
            ComprobanteFila.estado.in_(ESTADOS_PENDIENTES),
            _sin_reservar(momento),
        ]
        if not forzar:
            condiciones.append(ComprobanteFila.proximo_intento <= momento)
        tomado = self.sesion.execute(
            update(ComprobanteFila)
            .where(*condiciones)
            .values(reservado_hasta=hasta)
            .execution_options(synchronize_session=False)
        )
        self.sesion.commit()
        self.sesion.refresh(fila)
        return hasta if tomado.rowcount == 1 else None

    def _avanzar(self, fila: ComprobanteFila, hasta: dt.datetime) -> bool:
        """Habla con el SRI y guarda. ``False`` si el SRI no respondió.

        No lanza: el comprobante ya está guardado, así que un fallo se anota y se reintenta.
        """
        try:
            proceso = self.proceso_de(fila)
            previo = proceso.estado
            if fila.sin_respuesta:  # pasó su plazo y lo pidieron: se manda otra vez el mismo XML
                proceso.estado = Estado.FIRMADO
                fila.enviado = None
            self.sesion.commit()  # suelta la conexión: el SRI puede tardar
            responde = self._hablar_con_el_sri(proceso, fila.ambiente)

            self.sesion.refresh(fila, with_for_update=True)
            if fila.reservado_hasta != hasta:
                self.sesion.rollback()  # se venció la reserva y otro siguió con él
                return responde
            self._guardar(fila, proceso)
            if proceso.estado is Estado.ENVIADO and fila.enviado is None:
                fila.enviado = ahora()
            fila.proximo_intento = self._cuando_le_toca(fila, responde)
            fila.reservado_hasta = None
            if fila.sin_respuesta:
                fila.ultimo_error = SIN_RESPUESTA
                self.avisos += svc_webhooks.anotar(self.sesion, fila, EVENTO_SIN_RESPUESTA)
            elif proceso.estado is not previo:
                self.avisos += svc_webhooks.anotar(self.sesion, fila, fila.estado)
            self.sesion.commit()
            return responde
        except Exception as e:  # noqa: BLE001 (una fila rota no detiene la cola ni da un 500)
            self._aplazar(fila, hasta, e)
            return True

    def _hablar_con_el_sri(self, proceso: Proceso, ambiente: str) -> bool:
        """``False`` si no respondió. Sin firmador: lo pendiente ya está firmado."""
        try:
            self._pipeline(None, ambiente).continuar(proceso)
        except SRINoDisponible:
            return False
        except ErrorSRI as e:  # por ejemplo, una respuesta que no se entiende
            logger.warning("Error del SRI con %s: %s", proceso.clave_acceso, e)
            proceso.ultimo_error = str(e)
        return True

    def _cuando_le_toca(self, fila: ComprobanteFila, responde: bool) -> dt.datetime | None:
        """Cuándo vuelve a intentarlo el worker, o ``None`` si ya no hay nada que hacer.

        A uno que el SRI recibió se le pregunta cada vez más espaciado y hasta su plazo de 24 horas.
        Cumplido, si el SRI responde y sigue sin decir nada, se deja: ahora decide una persona.
        """
        momento = ahora()
        if fila.estado == Estado.FIRMADO.value:  # no llegó al SRI
            return momento + self._espera(30.0 * 2 ** min(max(fila.intentos_envio - 1, 0), 20))
        if fila.estado != Estado.ENVIADO.value or fila.enviado is None:
            return None
        vence = fila.enviado + PLAZO_RESPUESTA
        proximo = momento + self._espera((momento - fila.enviado).total_seconds() / 2)
        if momento < vence:
            return min(proximo, vence)
        return None if responde else proximo

    def _espera(self, segundos: float) -> dt.timedelta:
        return dt.timedelta(
            seconds=min(max(segundos, ESPERA_MINIMA), self.config.worker_backoff_maximo)
        )

    def _aplazar(self, fila: ComprobanteFila, hasta: dt.datetime, error: Exception) -> None:
        """Algo que no se esperaba: queda anotado en el comprobante, con otro intento programado.

        La espera crece con lo que lleva creado: si es algo que no se arregla solo, deja de insistir
        cada medio minuto.
        """
        self.sesion.rollback()
        logger.error("Error inesperado con %s", fila.clave_acceso, exc_info=error)
        self.sesion.refresh(fila, with_for_update=True)
        if fila.reservado_hasta != hasta:
            self.sesion.rollback()  # ya lo tiene otro
            return
        if fila.estado == Estado.FIRMADO.value:
            fila.intentos_envio += 1  # el fallo pudo ser después de que el SRI lo recibiera
        fila.ultimo_error = f"{type(error).__name__}: {error}"
        fila.proximo_intento = ahora() + self._espera((ahora() - fila.creado).total_seconds() / 2)
        fila.reservado_hasta = None
        self.sesion.commit()

    # -- el worker ---------------------------------------------------------------------------------------

    def pendientes(self, ambiente: Ambiente, limite: int = 50) -> list[ComprobanteFila]:
        """Los comprobantes de ese ambiente a los que ya les toca, del más atrasado al más reciente."""
        momento = ahora()
        consulta = (
            select(ComprobanteFila)
            .where(
                ComprobanteFila.ambiente == ambiente.value,
                ComprobanteFila.estado.in_(ESTADOS_PENDIENTES),
                ComprobanteFila.proximo_intento <= momento,
                _sin_reservar(momento),
            )
            .order_by(ComprobanteFila.proximo_intento, ComprobanteFila.id)
            .limit(limite)
        )
        return list(self.sesion.scalars(consulta))

    def procesar_pendientes(self, limite: int = 50) -> int:
        """Una pasada del worker. Devuelve cuántos comprobantes tocó.

        Los dos ambientes del SRI son servidores distintos: se atienden por separado, producción
        primero. Si uno no responde varias veces seguidas se deja para la pasada siguiente, en vez de
        agotar la espera con cada comprobante.
        """
        tocados = 0
        for ambiente in (Ambiente.PRODUCCION, Ambiente.PRUEBAS):
            caidas = 0
            for fila in self.pendientes(ambiente, limite):
                hasta = self._reservar(fila)
                if hasta is None:
                    continue  # lo tomó otro worker o una petición
                tocados += 1
                caidas = 0 if self._avanzar(fila, hasta) else caidas + 1
                if caidas >= MAX_CAIDAS:
                    break
        return tocados


def _sin_reservar(momento: dt.datetime):
    return ComprobanteFila.reservado_hasta.is_(None) | (ComprobanteFila.reservado_hasta <= momento)


def _huella(entrada: ComprobanteEntrada) -> str:
    """Lo que se pidió emitir. Sin ``esperar``: al repetir puede cambiar y no es otro comprobante."""
    datos = {
        "tipo": entrada.tipo.value,
        "emisor": entrada.emisor,
        "comprobante": entrada.comprobante,
    }
    return hashlib.sha256(json.dumps(datos, sort_keys=True).encode("ascii")).hexdigest()


def _con_su_numero(fila: ComprobanteFila, datos: dict[str, Any]) -> dict[str, Any]:
    """``datos`` con el número del comprobante. 422 si traen otro: al corregir no cambia."""
    suyo = {
        "establecimiento": fila.establecimiento,
        "punto_emision": fila.punto_emision,
        "secuencial": fila.secuencial,
    }
    pedido = {campo: _serie(campo, datos.get(campo, suyo[campo])) for campo in list(suyo)[:2]}
    pedido["secuencial"] = _secuencial(datos.get("secuencial")) or fila.secuencial
    if pedido != suyo:
        raise ErrorServicio(
            422,
            f"Al corregir, el número no cambia: es {fila.numero}. "
            "Para usar otro, emita un comprobante nuevo.",
        )
    return {**datos, **suyo}


def _serie(campo: str, valor: Any) -> str:
    """Establecimiento o punto de emisión con sus tres dígitos; si falta, ``001``."""
    texto = "001" if valor is None else str(valor).strip()
    if not (texto.isascii() and texto.isdigit() and len(texto) <= 3 and int(texto)):
        mensaje = f"debe ser un número del 1 al 999 y llegó {valor!r}"
        raise ErrorServicio(422, [{"campo": campo, "mensaje": mensaje}])
    return texto.zfill(3)


def _secuencial(valor: Any) -> int | None:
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
