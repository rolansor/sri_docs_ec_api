"""Consola ``sri-docs-ec``: servir la API, correr el worker, iniciar la BD y crear clientes.

::

    sri-docs-ec clave-maestra                  # genera SRI_DOCS_EC_MASTER_KEY
    sri-docs-ec init-db                        # crea las tablas / aplica migraciones (alias: migrar)
    sri-docs-ec nueva-migracion --mensaje "x"  # desarrollo: tras cambiar db/modelos.py
    sri-docs-ec crear-cliente --nombre "Mi integración" --scopes "admin emitir consultar"
    sri-docs-ec rotar-clave-maestra --nueva=X  # recifra lo guardado con una clave nueva
    sri-docs-ec api --host 0.0.0.0 --port 8000
    sri-docs-ec worker
    sri-docs-ec openapi --salida docs/openapi.json
"""

from __future__ import annotations

import argparse
import logging
import sys

from .config import Config, cargar_dotenv


def _config(args: argparse.Namespace) -> Config:
    cargar_dotenv(args.env)
    return Config.desde_entorno().preparar()


def cmd_clave_maestra(_args: argparse.Namespace) -> int:
    from .auth import Cifrador

    print(f"SRI_DOCS_EC_MASTER_KEY={Cifrador.generar_clave()}")
    return 0


def cmd_init_db(args: argparse.Namespace) -> int:
    from .db import crear_engine, url_segura
    from .migraciones import migrar, revision_actual

    config = _config(args)
    engine = crear_engine(config.database_url)
    antes = revision_actual(engine)
    despues = migrar(engine)
    donde = url_segura(config.database_url)
    if antes == despues:
        print(f"Base de datos al día (revisión {despues}) en {donde}")
    else:
        print(f"Base de datos migrada de {antes or 'vacía'} a {despues} en {donde}")
    return 0


def cmd_nueva_migracion(args: argparse.Namespace) -> int:
    """Para desarrollo: tras cambiar db/modelos.py, genera la migración comparando con la BD."""
    from .db import crear_engine
    from .migraciones import migrar, nueva_migracion

    config = _config(args)
    migrar(crear_engine(config.database_url))  # la comparación parte de una base al día
    scripts = nueva_migracion(config.database_url, args.mensaje, rev_id=args.rev_id)
    for script in scripts if isinstance(scripts, list) else [scripts]:
        if script is not None:
            print(f"Migración generada: {script.path}  (revísela antes de confirmarla)")
    return 0


def cmd_openapi(args: argparse.Namespace) -> int:
    """Esquema OpenAPI sin tocar la base de datos (la app no arranca su ciclo de vida)."""
    import json

    # Al importar main se construye la app del módulo con el entorno real: silenciar sus avisos.
    logging.getLogger("sri_docs_ec_api.config").setLevel(logging.ERROR)
    from .main import crear_app

    config = Config(database_url="sqlite://", jwt_secret="x" * 32)
    esquema = json.dumps(crear_app(config).openapi(), ensure_ascii=False, indent=2) + "\n"
    if args.salida == "-":
        sys.stdout.write(esquema)
    else:
        with open(args.salida, "w", encoding="utf-8", newline="\n") as f:
            f.write(esquema)
        print(f"OpenAPI escrito en {args.salida}")
    return 0


def cmd_crear_cliente(args: argparse.Namespace) -> int:
    from .auth import generar_client_id, generar_secreto, hash_secreto
    from .db import Cliente, crear_engine, fabrica_sesiones, preparar_bd

    config = _config(args)
    engine = crear_engine(config.database_url)
    preparar_bd(engine)
    client_id = args.client_id or generar_client_id()
    secreto = generar_secreto()
    with fabrica_sesiones(engine)() as sesion:
        sesion.add(
            Cliente(
                client_id=client_id,
                secreto_hash=hash_secreto(secreto),
                nombre=args.nombre,
                scopes=" ".join(args.scopes.split()),
            )
        )
        sesion.commit()
    print("Cliente creado. Guarde el secreto: no se puede volver a consultar.")
    print(f"  client_id:     {client_id}")
    print(f"  client_secret: {secreto}")
    print(f"  scopes:        {args.scopes}")
    print(f"  X-API-Key:     {client_id}.{secreto}")
    return 0


def cmd_rotar_clave_maestra(args: argparse.Namespace) -> int:
    """Recifra certificados, contraseñas de correo y secretos de webhook con una clave nueva."""
    import os

    from .auth import Cifrador
    from .config import PREFIJO
    from .db import crear_engine, fabrica_sesiones, url_segura
    from .migraciones import revision_actual, revision_cabecera
    from .servicios.rotacion import rotar_clave_maestra

    def error(mensaje: str) -> int:
        print(f"Error: {mensaje}", file=sys.stderr)
        return 1

    config = _config(args)
    variable_nueva = f"{PREFIJO}MASTER_KEY_NUEVA"
    nueva = args.nueva or os.environ.get(variable_nueva, "")
    if not config.master_key:
        return error(f"{PREFIJO}MASTER_KEY no está definida: no hay clave actual que rotar.")
    if not nueva:
        return error(
            f"falta la clave nueva: pásela con --nueva o en la variable {variable_nueva} "
            "(genérela con `sri-docs-ec clave-maestra`)."
        )
    if nueva == config.master_key:
        return error("la clave nueva es igual a la actual.")
    cifradores = []
    for nombre, clave in (("actual", config.master_key), ("nueva", nueva)):
        try:
            cifradores.append(Cifrador(clave))
        except ValueError:
            return error(
                f"la clave {nombre} no es una clave Fernet válida "
                "(genérela con `sri-docs-ec clave-maestra`)."
            )
    actual, nuevo = cifradores

    engine = crear_engine(config.database_url)
    # No se migra aquí: rotar (y más aún simular) no debe cambiar el esquema por sorpresa.
    if revision_actual(engine) != revision_cabecera():
        return error("la base de datos no está al día: ejecute antes `sri-docs-ec migrar`.")
    with fabrica_sesiones(engine)() as sesion:
        r = rotar_clave_maestra(sesion, actual, nuevo)
        if r.ilegibles and not args.forzar:
            sesion.rollback()
            print(
                "No se rotó nada: hay valores que no abren con la clave actual ni con la nueva.",
                file=sys.stderr,
            )
            for ilegible in r.ilegibles:
                print(f"  - {ilegible}", file=sys.stderr)
            print(
                "Vuelva a cargarlos por la API y repita, o use --forzar para rotar el resto y "
                "dejarlos como están. Un webhook ilegible no se arregla dándolo de baja: "
                "registre uno nuevo y rote con --forzar.",
                file=sys.stderr,
            )
            return 1
        if args.simular:
            sesion.rollback()
        else:
            sesion.commit()

    donde = url_segura(config.database_url)
    print(
        f"Simulación (no se guardó nada) en {donde}"
        if args.simular
        else f"Clave maestra rotada en {donde}"
    )
    print(f"  certificados recifrados:          {r.certificados}")
    print(f"  contraseñas de correo recifradas: {r.correos}")
    print(f"  secretos de webhook recifrados:   {r.webhooks}")
    if r.ya_rotados:
        print(f"  ya estaban con la clave nueva:    {r.ya_rotados}")
    for ilegible in r.ilegibles:
        print(f"  sin tocar (no se pudo descifrar): {ilegible}")
    if not args.simular:
        print(
            f"Ahora ponga la clave nueva en {PREFIJO}MASTER_KEY (.env) y arranque la API y el "
            "worker. Conserve la anterior hasta comprobar que todo emite."
        )
    return 0


def cmd_api(args: argparse.Namespace) -> int:
    import uvicorn

    cargar_dotenv(args.env)
    uvicorn.run(
        "sri_docs_ec_api.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    from .worker import ejecutar

    config = _config(args)
    n = ejecutar(config, una_vez=args.una_vez)
    if args.una_vez:
        print(f"Procesados {n} comprobantes pendientes")
    return 0


def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sri-docs-ec",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--env", default=".env", help="archivo .env a cargar (por defecto ./.env)")
    sub = p.add_subparsers(dest="comando", required=True)

    sub.add_parser("clave-maestra", help="generar una clave Fernet para la BD").set_defaults(
        fn=cmd_clave_maestra
    )
    sub.add_parser(
        "init-db", help="crear las tablas y aplicar las migraciones pendientes (Alembic)"
    ).set_defaults(fn=cmd_init_db)
    sub.add_parser("migrar", help="igual que init-db: poner la base de datos al día").set_defaults(
        fn=cmd_init_db
    )

    n = sub.add_parser(
        "nueva-migracion",
        help="(desarrollo) generar una migración a partir de los cambios en db/modelos.py",
    )
    n.add_argument("--mensaje", required=True, help="qué cambia, p. ej. 'correo_enviado_en'")
    n.add_argument("--rev-id", default=None, help="identificador fijo, p. ej. 0002")
    n.set_defaults(fn=cmd_nueva_migracion)

    c = sub.add_parser("crear-cliente", help="crear credenciales de un integrador")
    c.add_argument("--nombre", required=True)
    c.add_argument("--scopes", default="admin emitir consultar")
    c.add_argument("--client-id", default=None)
    c.set_defaults(fn=cmd_crear_cliente)

    r = sub.add_parser(
        "rotar-clave-maestra",
        help="recifrar certificados, correos y webhooks con una clave maestra nueva",
    )
    r.add_argument(
        "--nueva",
        default=None,
        help="clave nueva, como --nueva=CLAVE: puede empezar con un guion (o la variable"
        " SRI_DOCS_EC_MASTER_KEY_NUEVA, que no queda en el historial)",
    )
    r.add_argument("--simular", action="store_true", help="comprobar sin guardar nada")
    r.add_argument(
        "--forzar",
        action="store_true",
        help="rotar aunque haya valores que no abren con ninguna de las dos claves",
    )
    r.set_defaults(fn=cmd_rotar_clave_maestra)

    a = sub.add_parser("api", help="servir la API con uvicorn")
    a.add_argument("--host", default="127.0.0.1")
    a.add_argument("--port", type=int, default=8000)
    a.add_argument("--reload", action="store_true")
    a.set_defaults(fn=cmd_api)

    w = sub.add_parser("worker", help="procesar pendientes (reintentos y autorizaciones)")
    w.add_argument("--una-vez", action="store_true", help="una sola pasada y salir")
    w.set_defaults(fn=cmd_worker)

    o = sub.add_parser("openapi", help="exportar el esquema OpenAPI (JSON) de la API")
    o.add_argument("--salida", default="-", help="archivo destino; '-' para la salida estándar")
    o.set_defaults(fn=cmd_openapi)
    return p


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    args = construir_parser().parse_args(sys.argv[1:] if argv is None else argv)
    return int(args.fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
