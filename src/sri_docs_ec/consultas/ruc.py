"""Consulta pública de contribuyentes en SRI en Línea (RUC y establecimientos).

**No es un servicio oficial documentado**: son los endpoints REST que usa la propia
web de SRI en Línea (``sri-catastro-sujeto-servicio-internet``). Funcionan sin
credenciales, pero el SRI puede cambiarlos o restringirlos sin aviso. Por eso este
módulo:

- es opcional (``pip install sri-docs-ec[consultas]``, requiere ``httpx``);
- nunca participa en la emisión: solo sirve para autocompletar datos del
  receptor o del propio emisor y para comprobar que un RUC existe y está activo;
- envuelve cualquier fallo en :class:`ErrorConsulta` para que el llamador decida
  qué hacer (normalmente, seguir sin esos datos);
- cachea las respuestas en memoria un tiempo configurable.

Uso::

    from sri_docs_ec.consultas import consultar_ruc

    c = consultar_ruc("0992345678001")  # ponga uno que exista
    c.razon_social        # 'MI EMPRESA S.A.'
    c.activo              # True
    c.establecimientos[0].direccion
"""

from __future__ import annotations

import dataclasses
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from ..catalogos import RegimenRimpe
from ..validaciones.identificacion import ClaseIdentificacion, validar_identificacion

BASE_URL = "https://srienlinea.sri.gob.ec/sri-catastro-sujeto-servicio-internet/rest"
USER_AGENT = "Mozilla/5.0 (compatible; sri-docs-ec)"
TTL_DEFECTO = 6 * 3600


class ErrorConsulta(Exception):
    """El SRI no respondió, respondió algo inesperado o el RUC no es válido."""


class RucNoEncontrado(ErrorConsulta):
    """El RUC está bien formado pero el SRI no lo tiene registrado."""


@dataclass(frozen=True)
class Representante:
    identificacion: str
    nombre: str


@dataclass(frozen=True)
class Establecimiento:
    numero: str  # "001"
    nombre_comercial: str | None
    direccion: str | None
    estado: str | None  # ABIERTO / CERRADO
    tipo: str | None  # MAT, OFI, LOC...
    matriz: bool

    @property
    def abierto(self) -> bool:
        return (self.estado or "").upper() == "ABIERTO"


@dataclass(frozen=True)
class Contribuyente:
    ruc: str
    razon_social: str
    estado: str | None  # ACTIVO / SUSPENDIDO / PASIVO
    tipo: str | None  # PERSONA NATURAL / SOCIEDAD
    regimen: str | None  # GENERAL / RIMPE EMPRENDEDOR / RIMPE NEGOCIO POPULAR
    categoria: str | None
    actividad_principal: str | None
    # Lo que el SRI contesta con SI o NO. ``None``: la respuesta no lo trajo, y no es un «no».
    obligado_contabilidad: bool | None
    agente_retencion: bool | None
    contribuyente_especial: bool | None
    fantasma: bool | None
    transacciones_inexistentes: bool | None
    fecha_inicio_actividades: str | None
    fecha_cese: str | None
    fecha_reinicio_actividades: str | None
    fecha_actualizacion: str | None
    representantes: list[Representante] = field(default_factory=list)
    establecimientos: list[Establecimiento] = field(default_factory=list)

    @property
    def activo(self) -> bool:
        return (self.estado or "").upper() == "ACTIVO"

    @property
    def regimen_rimpe(self) -> RegimenRimpe | None:
        """Valor para ``Emisor.regimen_rimpe`` deducido del texto del régimen."""
        texto = (self.regimen or "").upper()
        if "POPULAR" in texto:
            return RegimenRimpe.NEGOCIO_POPULAR
        if "RIMPE" in texto or "EMPRENDEDOR" in texto:
            return RegimenRimpe.EMPRENDEDOR
        return None

    @property
    def matriz(self) -> Establecimiento | None:
        return next((e for e in self.establecimientos if e.matriz), None)

    def datos_emisor(self) -> dict[str, Any]:
        """Campos de :class:`~sri_docs_ec.Emisor` que se pueden rellenar desde la consulta.

        ``agente_retencion`` no se incluye: el XML exige el número de resolución, que
        el SRI no devuelve aquí. ``dir_matriz`` sale del establecimiento matriz si se
        consultaron los establecimientos. Lo que el SRI no dijo, no sale.
        """
        datos: dict[str, Any] = {
            "ruc": self.ruc,
            "razon_social": self.razon_social,
            "regimen_rimpe": self.regimen_rimpe,
            "regimen_general": (self.regimen or "").upper() == "GENERAL",
        }
        if self.obligado_contabilidad is not None:
            datos["obligado_contabilidad"] = self.obligado_contabilidad
        matriz = self.matriz
        if matriz:
            datos["nombre_comercial"] = matriz.nombre_comercial or None
            datos["dir_matriz"] = matriz.direccion
        return datos

    def a_dict(self) -> dict[str, Any]:
        datos = dataclasses.asdict(self)
        datos["activo"] = self.activo
        datos["regimen_rimpe"] = self.regimen_rimpe.value if self.regimen_rimpe else None
        return datos


def _si_no(valor: Any) -> bool | None:
    return {"SI": True, "NO": False}.get(str(valor or "").strip().upper())


def _texto(valor: Any) -> str | None:
    texto = str(valor).strip() if valor is not None else ""
    return texto or None


def _contribuyente(datos: dict[str, Any], establecimientos: list[Establecimiento]) -> Contribuyente:
    fechas = datos.get("informacionFechasContribuyente") or {}
    return Contribuyente(
        ruc=str(datos.get("numeroRuc") or ""),
        razon_social=str(datos.get("razonSocial") or "").strip(),
        estado=_texto(datos.get("estadoContribuyenteRuc")),
        tipo=_texto(datos.get("tipoContribuyente")),
        regimen=_texto(datos.get("regimen")),
        categoria=_texto(datos.get("categoria")),
        actividad_principal=_texto(datos.get("actividadEconomicaPrincipal")),
        obligado_contabilidad=_si_no(datos.get("obligadoLlevarContabilidad")),
        agente_retencion=_si_no(datos.get("agenteRetencion")),
        contribuyente_especial=_si_no(datos.get("contribuyenteEspecial")),
        fantasma=_si_no(datos.get("contribuyenteFantasma")),
        transacciones_inexistentes=_si_no(datos.get("transaccionesInexistente")),
        fecha_inicio_actividades=_texto(fechas.get("fechaInicioActividades")),
        fecha_cese=_texto(fechas.get("fechaCese")),
        fecha_reinicio_actividades=_texto(fechas.get("fechaReinicioActividades")),
        fecha_actualizacion=_texto(fechas.get("fechaActualizacion")),
        representantes=[
            Representante(str(r.get("identificacion") or ""), str(r.get("nombre") or "").strip())
            for r in datos.get("representantesLegales") or []
        ],
        establecimientos=establecimientos,
    )


def _establecimiento(datos: dict[str, Any]) -> Establecimiento:
    return Establecimiento(
        numero=str(datos.get("numeroEstablecimiento") or "").zfill(3),
        nombre_comercial=_texto(datos.get("nombreFantasiaComercial")),
        direccion=_texto(datos.get("direccionCompleta")),
        estado=_texto(datos.get("estado")),
        tipo=_texto(datos.get("tipoEstablecimiento")),
        matriz=_si_no(datos.get("matriz")) is True,
    )


def _ruc_normalizado(identificacion: str) -> str:
    """RUC de 13 dígitos; una cédula se convierte en RUC de persona natural (``+001``)."""
    doc = (identificacion or "").strip()
    resultado = validar_identificacion(doc)
    if not resultado.valida:
        raise ErrorConsulta(f"Identificación no válida: {resultado.mensaje}")
    if resultado.clase is ClaseIdentificacion.CEDULA:
        return doc + "001"
    if resultado.clase in (
        ClaseIdentificacion.RUC_NATURAL,
        ClaseIdentificacion.RUC_PRIVADO,
        ClaseIdentificacion.RUC_PUBLICO,
    ):
        return doc
    raise ErrorConsulta(f"No se puede consultar en el SRI: {resultado.clase.value}")


class ConsultaRUC:
    """Cliente con caché. ``cliente`` admite un ``httpx.Client`` propio (p. ej. con
    ``MockTransport`` en pruebas); si no se da, se crea uno al primer uso."""

    def __init__(
        self,
        timeout: float = 10.0,
        ttl: float = TTL_DEFECTO,
        base_url: str = BASE_URL,
        cliente: Any | None = None,
    ):
        self.timeout = timeout
        self.ttl = ttl
        self.base_url = base_url.rstrip("/")
        self._cliente = cliente
        self._cache: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    # -- transporte ---------------------------------------------------------------

    def _http(self) -> Any:
        if self._cliente is None:
            try:
                import httpx
            except ImportError as e:  # pragma: no cover
                raise ErrorConsulta(
                    "La consulta de RUC necesita httpx: pip install 'sri-docs-ec[consultas]'"
                ) from e
            self._cliente = httpx.Client(
                timeout=self.timeout,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            )
        return self._cliente

    def _get(self, ruta: str, **params: str) -> Any:
        """JSON de la respuesta; ``None`` si el SRI responde 204/404 (no existe)."""
        try:
            r = self._http().get(f"{self.base_url}/{ruta}", params=params)
        except Exception as e:  # noqa: BLE001 - cualquier fallo de red
            raise ErrorConsulta(f"No se pudo consultar al SRI: {type(e).__name__}: {e}") from e
        if r.status_code in (204, 404):
            return None
        if r.status_code != 200:
            raise ErrorConsulta(f"El SRI respondió HTTP {r.status_code} en {ruta}")
        if not r.content.strip():
            return None
        try:
            return r.json()
        except ValueError as e:
            raise ErrorConsulta(f"Respuesta no reconocida del SRI en {ruta}") from e

    def _cacheado(self, clave: str, calcular: Any) -> Any:
        ahora = time.monotonic()
        with self._lock:
            entrada = self._cache.get(clave)
            if entrada and entrada[0] > ahora:
                return entrada[1]
        valor = calcular()
        with self._lock:
            self._cache[clave] = (ahora + self.ttl, valor)
        return valor

    def limpiar_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    # -- consultas ----------------------------------------------------------------

    def existe(self, identificacion: str) -> bool:
        ruc = _ruc_normalizado(identificacion)
        return self._cacheado(
            f"existe:{ruc}",
            lambda: self._get("ConsolidadoContribuyente/existePorNumeroRuc", numeroRuc=ruc) is True,
        )

    def establecimientos(self, identificacion: str) -> list[Establecimiento]:
        ruc = _ruc_normalizado(identificacion)

        def calcular() -> list[Establecimiento]:
            datos = self._get("Establecimiento/consultarPorNumeroRuc", numeroRuc=ruc) or []
            return [_establecimiento(e) for e in datos if isinstance(e, dict)]

        return self._cacheado(f"estab:{ruc}", calcular)

    def consultar(self, identificacion: str, establecimientos: bool = True) -> Contribuyente:
        """Datos del contribuyente (y sus establecimientos). Acepta RUC o cédula.

        Lanza :class:`RucNoEncontrado` si no está registrado y :class:`ErrorConsulta`
        ante cualquier otro problema.
        """
        ruc = _ruc_normalizado(identificacion)

        def calcular() -> Contribuyente:
            datos = self._get("ConsolidadoContribuyente/obtenerPorNumerosRuc", ruc=ruc)
            if not datos:
                raise RucNoEncontrado(f"El RUC {ruc} no está registrado en el SRI")
            fila = datos[0] if isinstance(datos, list) else datos
            if not isinstance(fila, dict) or not fila.get("numeroRuc"):
                raise ErrorConsulta("Respuesta no reconocida del SRI (contribuyente)")
            return _contribuyente(fila, [])

        base = self._cacheado(f"ruc:{ruc}", calcular)
        if not establecimientos:
            return base
        return dataclasses.replace(base, establecimientos=self.establecimientos(ruc))


_defecto: ConsultaRUC | None = None
_lock = threading.Lock()


def _cliente_defecto() -> ConsultaRUC:
    global _defecto
    with _lock:
        if _defecto is None:
            _defecto = ConsultaRUC()
        return _defecto


def consultar_ruc(identificacion: str, establecimientos: bool = True) -> Contribuyente:
    """Atajo con un cliente compartido (caché de proceso)."""
    return _cliente_defecto().consultar(identificacion, establecimientos=establecimientos)
