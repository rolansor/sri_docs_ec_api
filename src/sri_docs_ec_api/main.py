"""Aplicación FastAPI. ``crear_app()`` para servir o para probar con ``TestClient``.

Documentación interactiva en ``/docs`` (Swagger) y ``/redoc``; esquema en ``/openapi.json``.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from sri_docs_ec.consultas import ConsultaRUC
from sri_docs_ec.correo import TransporteMemoria

from . import __version__
from .auth import Cifrador, Limitador
from .config import Config, ErrorConfiguracion
from .db import crear_engine, fabrica_sesiones, preparar_bd, url_segura
from .redes import enviar_http
from .routers import ROUTERS
from .servicios import ErrorServicio
from .servicios.webhooks import EnviarHTTP

logger = logging.getLogger(__name__)

DESCRIPCION = """
## ¿Qué es esto?

Un servicio que **emite y consulta comprobantes electrónicos del SRI (Ecuador)**:
facturas, liquidaciones de compra, notas de crédito y débito, guías de remisión y
comprobantes de retención. Usted le manda los datos de la venta y el servicio se
encarga del resto: arma el documento en el formato oficial, lo firma con su
certificado, lo envía al SRI, espera la autorización y le entrega el XML autorizado y
el PDF (RIDE) para el cliente.

Esta página es un catálogo de todo lo que el servicio sabe hacer, y permite probarlo
desde el navegador.

## ¿Cómo se usa?

1. **Pulse "Autorizar"** (arriba a la derecha) y escriba el usuario y la clave de la API
   que le entregaron (`client_id` y `client_secret`). Marque todos los permisos y pulse
   *Autorizar*. Sin este paso solo funcionan las operaciones públicas.
2. **Registre su empresa** (sección *emisores*): RUC, razón social y dirección. Luego
   suba su certificado de firma electrónica (el archivo `.p12`) con su clave.
   Se guarda cifrado; solo hay que hacerlo una vez.
3. **Emita** (sección *comprobantes*): mande los datos de la factura y recibirá el
   estado. `AUTORIZADO` significa que el SRI la aceptó. Desde ahí puede descargar el
   XML y el PDF y enviárselos por correo a su cliente.

En cada operación, pulse **"Probar"**, rellene los datos y pulse **"Ejecutar"**.

## Permisos (lo que puede hacer cada usuario de la API)

- `admin`: administrar empresas, certificados y avisos automáticos (webhooks).
- `emitir`: emitir comprobantes y enviarlos por correo.
- `consultar`: ver comprobantes, descargar XML/PDF y usar las utilidades.

## Operaciones públicas (sin usuario ni clave, con un límite de uso por minuto)

Leer un XML y verlo en limpio o como PDF, validar cédulas y RUC, descomponer claves de
acceso, consultar un RUC en el SRI y ver las tablas oficiales (IVA, formas de pago...).

*Dato técnico*: la autenticación es OAuth2 *client credentials* (`POST /oauth/token`
→ `Authorization: Bearer <token>`) o la cabecera `X-API-Key: <client_id>.<client_secret>`.
"""

ETIQUETAS = [
    {"name": "salud", "description": "¿Está funcionando el servicio? (y, si se pide, ¿responde el SRI?)"},
    {"name": "autenticación", "description": "Obtener la llave temporal (token) con el usuario y la clave de la API."},
    {"name": "emisores", "description": "Las empresas o personas que emiten comprobantes: datos del RUC, certificado de firma, logo y correo de envío."},
    {"name": "comprobantes", "description": "Emitir facturas y demás documentos, ver su estado, descargar el XML y el PDF, enviarlos por correo, y corregir y reenviar un rechazado."},
    {"name": "webhooks", "description": "Avisos automáticos a su sistema cuando un comprobante cambia de estado (por ejemplo, cuando el SRI lo autoriza)."},
    {"name": "lectura (público)", "description": "Suba cualquier XML de comprobante electrónico y obténgalo en limpio (JSON) o como PDF (RIDE)."},
    {"name": "utilidades (público)", "description": "Validar cédula/RUC, descomponer una clave de acceso, consultar un RUC en el SRI y ver las tablas oficiales."},
]  # fmt: skip

_RECURSOS = Path(__file__).parent / "recursos"


def _pagina_docs(app: FastAPI) -> HTMLResponse:
    """Swagger UI con sus textos fijos traducidos al español (ver recursos/swagger_es.js)."""
    base = get_swagger_ui_html(
        openapi_url=app.openapi_url or "/openapi.json",
        title=f"{app.title} · documentación",
        swagger_ui_parameters={
            "defaultModelsExpandDepth": -1,  # ocultar el bloque técnico de esquemas al final
            "docExpansion": "list",
            "displayRequestDuration": True,
            "tryItOutEnabled": False,
        },
    )
    traductor = (_RECURSOS / "swagger_es.js").read_text(encoding="utf-8")
    html = base.body.decode("utf-8").replace("</body>", f"<script>{traductor}</script></body>")
    return HTMLResponse(html)


def crear_app(config: Config | None = None, enviar_webhook: EnviarHTTP | None = None) -> FastAPI:
    config = (config or Config.desde_entorno()).preparar()

    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI):
        preparar_bd(app.state.engine)
        logger.info(
            "sri-docs-ec API %s lista (BD: %s)", __version__, url_segura(config.database_url)
        )
        yield
        app.state.engine.dispose()

    app = FastAPI(
        title=config.titulo,
        version=__version__,
        description=DESCRIPCION,
        openapi_tags=ETIQUETAS,
        lifespan=ciclo_de_vida,
        license_info={"name": "MIT"},
        docs_url=None,  # se sirve abajo, traducido
    )

    @app.get("/docs", include_in_schema=False)
    async def _docs() -> HTMLResponse:
        return _pagina_docs(app)

    app.state.config = config
    app.state.engine = crear_engine(config.database_url)
    app.state.sesiones = fabrica_sesiones(app.state.engine)
    app.state.cifrador = Cifrador(config.master_key)
    app.state.limitador = Limitador(config.limite_publico_por_minuto)
    app.state.limitador_fallos = Limitador(config.limite_fallos_por_minuto)
    app.state.enviar_webhook = enviar_webhook or partial(
        enviar_http, permitidos=config.destinos_internos
    )
    # Transporte "memoria" compartido: lo que se "envía" queda aquí (pruebas y simulación).
    app.state.correo_memoria = TransporteMemoria(maximo=100)
    # Consulta de RUC en SRI en Línea con caché de proceso (las pruebas la sustituyen).
    app.state.consulta_ruc = ConsultaRUC(timeout=config.timeout_sri)

    if config.cors_origenes:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=config.cors_origenes,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.exception_handler(ErrorServicio)
    async def _error_servicio(_request: Request, exc: ErrorServicio) -> JSONResponse:
        return JSONResponse(status_code=exc.codigo, content={"detail": exc.detalle})

    for router in ROUTERS:
        app.include_router(router)

    if config.web_dir:
        # Una web estática propia en /web, en el mismo origen: sin CORS.
        if not Path(config.web_dir).is_dir():
            raise ErrorConfiguracion(f"SRI_DOCS_EC_WEB_DIR no es una carpeta: {config.web_dir}")
        app.mount("/web", StaticFiles(directory=config.web_dir, html=True), name="web")
    return app


app = crear_app()
