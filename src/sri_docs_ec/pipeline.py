"""Ciclo de vida completo de un comprobante, en pasos idempotentes.

::

    BORRADOR -> GENERADO -> FIRMADO -> ENVIADO -> AUTORIZADO
                                         |-> DEVUELTO        (recepción rechazó)
                                         |-> NO_AUTORIZADO   (autorización rechazó)

Uso::

    pipeline = Pipeline(Firmador("firma.p12", "clave"), ambiente="pruebas")
    proceso = pipeline.emitir(factura)          # todo el ciclo
    proceso.estado, proceso.autorizacion, proceso.xml_autorizado

    # o paso a paso, reanudable desde donde quedó:
    proceso = pipeline.generar(factura)
    proceso = pipeline.firmar(proceso)
    proceso = pipeline.enviar(proceso)
    proceso = pipeline.autorizar(proceso)

Reglas (probadas en producción):

- Cada paso comprueba el estado y no rehace lo ya hecho.
- Si el SRI contesta 43 (clave registrada) o 70 (en procesamiento) en la
  recepción, el comprobante pasa a ENVIADO: ya está en el SRI y lo que
  corresponde es consultar, nunca rehacer la clave.
- Un DEVUELTO se puede reintentar con ``reiniciar``: vuelve a BORRADOR con una
  clave nueva (el SRI no acepta dos envíos distintos con la misma clave).
- La librería no persiste nada: :class:`Proceso` es serializable
  (``model_dump``) para que la API o el integrador lo guarden.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializeAsAny,
    ValidationInfo,
    model_validator,
)

from sri_docs_ec.catalogos.comprobantes import Ambiente, TipoComprobante
from sri_docs_ec.estados import Estado, EstadoAutorizacion, TransicionInvalida
from sri_docs_ec.firma import Firmador
from sri_docs_ec.modelos import Autorizacion, Comprobante, MensajeSRI, modelo_para
from sri_docs_ec.sri import (
    ErrorSRI,
    RegistroEnvio,
    SRIDevolvio,
    SRINoAutorizado,
    SRISinAutorizacion,
    clasificar_error,
    consultar_autorizacion,
    describir_mensajes,
    enviar_recepcion,
)
from sri_docs_ec.validaciones.clave_acceso import descomponer_clave_acceso
from sri_docs_ec.xml import ErrorXSD, generar_xml, validar_xsd


class Proceso(BaseModel):
    """Estado de un comprobante a lo largo del ciclo. Serializable.

    ``Proceso.model_validate(proceso.model_dump())`` (o ``model_validate_json`` sobre
    ``model_dump_json()``) devuelve un proceso equivalente: ``tipo`` guarda el tipo del
    comprobante para reconstruir la clase concreta (:class:`Factura`, :class:`Retencion`...).
    Al rehidratar datos guardados conviene pasar ``context={"estricto": False}``.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    # SerializeAsAny: sin él model_dump() solo volcaría los campos de la clase base.
    comprobante: SerializeAsAny[Comprobante]
    # Se completa solo a partir del comprobante; al deserializar dice qué clase construir.
    tipo: TipoComprobante | None = None
    estado: Estado = Estado.BORRADOR
    clave_acceso: str | None = None
    xml_generado: bytes | None = None
    xml_firmado: bytes | None = None
    autorizacion: Autorizacion | None = None
    mensajes_sri: list[MensajeSRI] = Field(default_factory=list)
    ultimo_error: str = ""
    intentos_envio: int = 0
    envios: list[RegistroEnvio] = Field(default_factory=list)
    actualizado: dt.datetime = Field(default_factory=lambda: dt.datetime.now(dt.UTC))

    @model_validator(mode="before")
    @classmethod
    def _comprobante_concreto(cls, datos: Any, info: ValidationInfo) -> Any:
        """Construye la subclase correcta de :class:`Comprobante` al deserializar."""
        if not isinstance(datos, dict):
            return datos
        comprobante = datos.get("comprobante")
        if isinstance(comprobante, Comprobante):
            return {**datos, "tipo": comprobante.tipo}
        if isinstance(comprobante, dict):
            tipo = datos.get("tipo") or comprobante.get("tipo")
            if tipo is None:
                raise ValueError("Falta 'tipo' para reconstruir el comprobante")
            campos = {k: v for k, v in comprobante.items() if k != "tipo"}
            modelo = modelo_para(tipo).model_validate(campos, context=info.context)
            return {**datos, "comprobante": modelo, "tipo": modelo.tipo}
        return datos

    @property
    def xml_autorizado(self) -> str | None:
        """XML con envoltorio ``<autorizacion>`` cuando está AUTORIZADO."""
        return self.autorizacion.xml_autorizado() if self.autorizacion else None

    @property
    def numero_autorizacion(self) -> str | None:
        return self.autorizacion.numero_autorizacion if self.autorizacion else None

    @property
    def error(self):
        return clasificar_error(self.ultimo_error) if self.ultimo_error else None

    def _ir_a(self, estado: Estado, error: str = "") -> Proceso:
        """Cambia de estado respetando ``TRANSICIONES_PERMITIDAS`` (quedarse es válido)."""
        if estado is not self.estado and not self.estado.puede_pasar_a(estado):
            raise TransicionInvalida(self.estado, estado)
        self.estado = estado
        self.ultimo_error = error
        self.actualizado = dt.datetime.now(dt.UTC)
        return self


OnEstado = Callable[[Proceso], None]
DEVOLUCION_CONFIRMADA = "El SRI no tiene registrado este comprobante: la devolución fue real."


class Pipeline:
    """Ejecuta los pasos del ciclo sobre un :class:`Proceso` con un firmador y un ambiente.

    ``on_estado`` se llama en cada cambio de estado y ``on_envio`` con la bitácora de
    cada llamada SOAP (``RegistroEnvio``). ``reintentos_autorizacion`` e
    ``intervalo_autorizacion`` gobiernan el polling de ``autorizar``; ``dormir``
    sustituye a ``time.sleep`` en pruebas. Nunca lanza por rechazos del SRI (son
    estados); solo propaga los errores de red (:class:`SRINoDisponible`) para reintentar.
    """

    def __init__(
        self,
        firmador: Firmador,
        ambiente: Ambiente | str = Ambiente.PRUEBAS,
        on_envio: Callable[[RegistroEnvio], None] | None = None,
        on_estado: OnEstado | None = None,
        reintentos_autorizacion: int = 10,
        intervalo_autorizacion: float = 2.0,
        timeout: int = 30,
        dormir: Callable[[float], None] | None = None,
    ):
        self.firmador = firmador
        self.ambiente = Ambiente.desde_texto(ambiente)
        self._on_envio_externo = on_envio
        self.on_estado = on_estado
        self.reintentos_autorizacion = reintentos_autorizacion
        self.intervalo_autorizacion = intervalo_autorizacion
        self.timeout = timeout
        self.dormir = dormir

    # -- utilidades -----------------------------------------------------------

    def _bitacora(self, proceso: Proceso) -> Callable[[RegistroEnvio], None]:
        def registrar(envio: RegistroEnvio) -> None:
            proceso.envios.append(envio)
            if self._on_envio_externo is not None:
                self._on_envio_externo(envio)

        return registrar

    def _notificar(self, proceso: Proceso) -> Proceso:
        if self.on_estado is not None:
            self.on_estado(proceso)
        return proceso

    def _comprobar_ambiente(self, proceso: Proceso) -> None:
        """El ambiente va dentro de la clave y del XML firmado: debe ser el del pipeline."""
        if proceso.clave_acceso:
            de_clave = descomponer_clave_acceso(proceso.clave_acceso).ambiente
            if de_clave is not self.ambiente:
                raise ValueError(
                    f"El comprobante se firmó para ambiente {de_clave.nombre} y el pipeline está en "
                    f"{self.ambiente.nombre}. Reinicie el proceso para regenerar la clave."
                )

    # -- pasos ------------------------------------------------------------------

    def generar(
        self, comprobante: Comprobante | Proceso, codigo_numerico: str | None = None
    ) -> Proceso:
        """BORRADOR -> GENERADO: clave de acceso, XML y validación XSD."""
        proceso = (
            comprobante if isinstance(comprobante, Proceso) else Proceso(comprobante=comprobante)
        )
        if proceso.estado is not Estado.BORRADOR:
            return proceso
        doc = proceso.comprobante
        doc.ambiente = self.ambiente
        if not doc.clave_acceso:
            doc.generar_clave_acceso(codigo_numerico)
        proceso.clave_acceso = doc.clave_acceso
        self._comprobar_ambiente(proceso)
        try:
            xml = generar_xml(doc)
            validar_xsd(xml, exigir=True)
        except (ErrorXSD, ValueError) as e:
            proceso._ir_a(Estado.BORRADOR, str(e))
            self._notificar(proceso)
            raise
        proceso.xml_generado = xml
        proceso.xml_firmado = None
        return self._notificar(proceso._ir_a(Estado.GENERADO))

    def firmar(self, proceso: Proceso) -> Proceso:
        """GENERADO -> FIRMADO."""
        if proceso.estado is Estado.BORRADOR:
            proceso = self.generar(proceso)
        if proceso.estado is not Estado.GENERADO:
            return proceso
        try:
            proceso.xml_firmado = self.firmador.firmar(proceso.xml_generado)
        except ValueError as e:
            proceso._ir_a(Estado.GENERADO, str(e))
            self._notificar(proceso)
            raise
        return self._notificar(proceso._ir_a(Estado.FIRMADO))

    def enviar(self, proceso: Proceso, reenviar: bool = False) -> Proceso:
        """FIRMADO -> ENVIADO (o DEVUELTO). Con ``reenviar`` vuelve a mandar un ENVIADO tal cual.

        Devuelve el proceso también cuando el SRI devuelve: el estado y
        ``ultimo_error`` lo cuentan. Los errores de red (SRINoDisponible)
        se propagan: el comprobante queda FIRMADO y se puede reintentar.
        """
        if proceso.estado in (Estado.BORRADOR, Estado.GENERADO):
            proceso = self.firmar(proceso)
        if proceso.estado is Estado.ENVIADO and not reenviar:
            return proceso
        if proceso.estado not in (Estado.FIRMADO, Estado.ENVIADO):
            return proceso
        self._comprobar_ambiente(proceso)
        proceso.intentos_envio += 1
        try:
            respuesta = enviar_recepcion(
                proceso.xml_firmado,
                self.ambiente,
                clave_acceso=proceso.clave_acceso or "",
                on_envio=self._bitacora(proceso),
                timeout=self.timeout,
            )
        except SRIDevolvio as e:
            proceso.mensajes_sri = e.mensajes_sri
            return self._notificar(
                proceso._ir_a(Estado.DEVUELTO, describir_mensajes(e.mensajes_sri))
            )
        except ErrorSRI as e:
            proceso.ultimo_error = str(e)
            self._notificar(proceso)
            raise
        proceso.mensajes_sri = respuesta.mensajes
        nota = describir_mensajes(respuesta.mensajes) if respuesta.ya_registrada else ""
        return self._notificar(proceso._ir_a(Estado.ENVIADO, nota))

    def autorizar(
        self, proceso: Proceso, reintentos: int | None = None, intervalo: float | None = None
    ) -> Proceso:
        """ENVIADO -> AUTORIZADO (o NO_AUTORIZADO). Sin resultado aún, sigue ENVIADO.

        Un DEVUELTO con clave también se puede consultar: si el SRI en realidad
        lo tiene (43), vuelve AUTORIZADO.
        """
        if proceso.estado is Estado.AUTORIZADO:
            return proceso
        if proceso.estado not in (Estado.ENVIADO, Estado.DEVUELTO) or not proceso.clave_acceso:
            return proceso
        extra: dict[str, Any] = {}
        if self.dormir is not None:
            extra["dormir"] = self.dormir
        try:
            autorizacion = consultar_autorizacion(
                proceso.clave_acceso,
                self.ambiente,
                reintentos=self.reintentos_autorizacion if reintentos is None else reintentos,
                intervalo=self.intervalo_autorizacion if intervalo is None else intervalo,
                on_envio=self._bitacora(proceso),
                timeout=self.timeout,
                **extra,
            )
        except SRINoAutorizado as e:
            proceso.mensajes_sri = e.mensajes_sri
            proceso.autorizacion = Autorizacion(
                estado=EstadoAutorizacion.NO_AUTORIZADO,
                clave_acceso=proceso.clave_acceso,
                mensajes=e.mensajes_sri,
            )
            return self._notificar(
                proceso._ir_a(Estado.NO_AUTORIZADO, describir_mensajes(e.mensajes_sri))
            )
        except SRISinAutorizacion as e:
            if proceso.estado is Estado.DEVUELTO:
                if not proceso.ultimo_error.startswith(DEVOLUCION_CONFIRMADA):
                    proceso.ultimo_error = f"{DEVOLUCION_CONFIRMADA} {proceso.ultimo_error}".strip()
            else:
                proceso.ultimo_error = str(e)
            return self._notificar(proceso)
        except ErrorSRI as e:
            proceso.ultimo_error = str(e)
            self._notificar(proceso)
            raise
        proceso.autorizacion = autorizacion
        proceso.mensajes_sri = autorizacion.mensajes
        return self._notificar(proceso._ir_a(Estado.AUTORIZADO))

    def emitir(self, comprobante: Comprobante | Proceso) -> Proceso:
        """Todo el ciclo desde el estado actual. Los errores de red se propagan."""
        proceso = (
            comprobante if isinstance(comprobante, Proceso) else Proceso(comprobante=comprobante)
        )
        proceso = self.enviar(proceso)
        if proceso.estado is Estado.ENVIADO:
            proceso = self.autorizar(proceso)
        return proceso

    def continuar(self, proceso: Proceso) -> Proceso:
        """Sigue desde donde quedó sin rehacer nada (para colas de pendientes)."""
        return self.emitir(proceso)

    def reiniciar(self, proceso: Proceso) -> Proceso:
        """DEVUELTO / NO_AUTORIZADO -> BORRADOR con clave de acceso nueva."""
        if proceso.estado not in (
            Estado.DEVUELTO,
            Estado.NO_AUTORIZADO,
            Estado.BORRADOR,
            Estado.GENERADO,
            Estado.FIRMADO,
        ):
            raise ValueError(f"No se puede reiniciar un comprobante en estado {proceso.estado}")
        proceso.comprobante.clave_acceso = None
        proceso.clave_acceso = None
        proceso.xml_generado = None
        proceso.xml_firmado = None
        proceso.autorizacion = None
        proceso.mensajes_sri = []
        return self._notificar(proceso._ir_a(Estado.BORRADOR))
