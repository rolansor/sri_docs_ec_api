"""Configuración de la API desde variables de entorno ``SRI_DOCS_EC_*`` (o un ``.env``).

Nada aquí depende de FastAPI: el worker y la CLI usan la misma configuración.
"""

from __future__ import annotations

import logging
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from sri_docs_ec.sri.soap import TIMEOUT_CONEXION

logger = logging.getLogger(__name__)

PREFIJO = "SRI_DOCS_EC_"


class ErrorConfiguracion(RuntimeError):
    pass


def cargar_dotenv(ruta: str | Path = ".env") -> dict[str, str]:
    """Lee un ``.env`` sencillo (``CLAVE=valor``, comentarios con ``#``) sin pisar el entorno."""
    archivo = Path(ruta)
    valores: dict[str, str] = {}
    if not archivo.is_file():
        return valores
    for linea in archivo.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        valores[clave.strip()] = valor.strip().strip("'\"")
    for clave, valor in valores.items():
        os.environ.setdefault(clave, valor)
    return valores


@dataclass
class Config:
    # PostgreSQL por defecto (docker compose lo levanta). SQLite sirve para pruebas y demos:
    # sqlite:///./sri_docs_ec.sqlite3
    database_url: str = "postgresql+psycopg://sri:sri@localhost:5432/sri"
    # Clave Fernet (base64 de 32 bytes) para cifrar en la BD los .p12 con sus claves, las
    # contraseñas de correo y los secretos de webhook.
    master_key: str | None = None
    jwt_secret: str = ""
    ambiente_defecto: str = "pruebas"
    token_minutos: int = 60
    # Peticiones por minuto en los endpoints públicos (lectura, utilidades, catálogos): por IP,
    # o por cliente si la petición trae credenciales.
    limite_publico_por_minuto: int = 60
    # Intentos con credenciales malas por minuto y por IP. Cada uno gasta 0,3 s de procesador.
    limite_fallos_por_minuto: int = 10
    # Servidores de la red interna a los que sí se puede enviar correo o webhooks.
    destinos_internos: tuple[str, ...] = ()
    # Consultas de autorización que hace la API en línea antes de dejar el resto al worker.
    reintentos_autorizacion: int = 3
    intervalo_autorizacion: float = 1.0
    timeout_sri: int = 30
    cors_origenes: list[str] = field(default_factory=list)
    # Carpeta con una web estática propia para servirla en /web desde la API (mismo origen).
    # Vacío: no se sirve nada (la web puede vivir en cualquier servidor estático con CORS).
    web_dir: str = ""
    titulo: str = "sri-docs-ec API"
    # Segundos entre pasadas del worker y tope del backoff cuando el SRI no responde.
    worker_intervalo: float = 10.0
    worker_backoff_maximo: float = 3600.0

    @property
    def reserva(self) -> float:
        """Segundos que un comprobante queda reservado para quien lo está enviando al SRI.

        Más de lo que puede tardar en el peor caso (un envío y todas las consultas agotando la
        espera), para que nadie más lo tome; y si quien lo tenía muere, al vencer se libera.
        """
        llamada = TIMEOUT_CONEXION + self.timeout_sri
        consultas = self.reintentos_autorizacion * (llamada + self.intervalo_autorizacion)
        return llamada + consultas + 60

    @classmethod
    def desde_entorno(cls, entorno: Mapping[str, str] | None = None) -> Config:
        env = os.environ if entorno is None else entorno

        def leer(nombre: str, defecto: str) -> str:
            return env.get(PREFIJO + nombre, defecto)

        def numero(nombre: str, defecto: int | float):
            """Entero o decimal según el defecto; un valor mal escrito da un error claro."""
            crudo = leer(nombre, str(defecto))
            try:
                return int(crudo) if isinstance(defecto, int) else float(crudo)
            except ValueError:
                raise ErrorConfiguracion(
                    f"{PREFIJO}{nombre} debe ser un número; vale {crudo!r}"
                ) from None

        def lista(nombre: str) -> list[str]:
            return [v.strip() for v in leer(nombre, "").split(",") if v.strip()]

        return cls(
            database_url=leer("DATABASE_URL", cls.database_url),
            master_key=leer("MASTER_KEY", "") or None,
            jwt_secret=leer("JWT_SECRET", ""),
            ambiente_defecto=leer("AMBIENTE_DEFECTO", cls.ambiente_defecto),
            token_minutos=numero("TOKEN_MINUTOS", cls.token_minutos),
            limite_publico_por_minuto=numero(
                "LIMITE_PUBLICO_POR_MINUTO", cls.limite_publico_por_minuto
            ),
            limite_fallos_por_minuto=numero(
                "LIMITE_FALLOS_POR_MINUTO", cls.limite_fallos_por_minuto
            ),
            destinos_internos=tuple(d.lower() for d in lista("DESTINOS_INTERNOS")),
            reintentos_autorizacion=numero("REINTENTOS_AUTORIZACION", cls.reintentos_autorizacion),
            intervalo_autorizacion=numero("INTERVALO_AUTORIZACION", cls.intervalo_autorizacion),
            timeout_sri=numero("TIMEOUT_SRI", cls.timeout_sri),
            cors_origenes=lista("CORS_ORIGENES"),
            web_dir=leer("WEB_DIR", ""),
            worker_intervalo=numero("WORKER_INTERVALO", cls.worker_intervalo),
            worker_backoff_maximo=numero("WORKER_BACKOFF_MAXIMO", cls.worker_backoff_maximo),
        )

    def preparar(self) -> Config:
        """Completa lo que falte y avisa de lo inseguro. Devuelve ``self``."""
        if not self.jwt_secret:
            self.jwt_secret = secrets.token_urlsafe(48)
            logger.warning(
                "SRI_DOCS_EC_JWT_SECRET no está definido: se generó uno temporal y los tokens "
                "dejarán de valer al reiniciar."
            )
        elif len(self.jwt_secret.encode("utf-8")) < 32:
            logger.warning(
                "SRI_DOCS_EC_JWT_SECRET tiene menos de 32 bytes; use uno más largo (RFC 7518)."
            )
        if not self.master_key:
            logger.warning(
                "SRI_DOCS_EC_MASTER_KEY no está definido: no se podrán guardar certificados."
            )
        return self
