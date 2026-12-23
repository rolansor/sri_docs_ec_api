"""Consola sri-docs-ec: clave maestra, init-db, crear-cliente y worker."""

import json

from sri_docs_ec.sri.soap import TIMEOUT_CONEXION
from sri_docs_ec_api.auth import Cifrador, verificar_secreto
from sri_docs_ec_api.cli import main
from sri_docs_ec_api.config import Config, cargar_dotenv
from sri_docs_ec_api.db import Cliente, crear_engine, fabrica_sesiones


def test_clave_maestra(capsys):
    assert main(["clave-maestra"]) == 0
    linea = capsys.readouterr().out.strip()
    assert linea.startswith("SRI_DOCS_EC_MASTER_KEY=")
    assert Cifrador(linea.split("=", 1)[1]).disponible


def test_init_db_crear_cliente_y_worker(tmp_path, capsys, monkeypatch):
    env = tmp_path / ".env"
    url = f"sqlite:///{(tmp_path / 'cli.sqlite3').as_posix()}"
    env.write_text(f"SRI_DOCS_EC_DATABASE_URL={url}\nSRI_DOCS_EC_JWT_SECRET=x\n", encoding="utf-8")
    monkeypatch.delenv("SRI_DOCS_EC_DATABASE_URL", raising=False)

    assert main(["--env", str(env), "init-db"]) == 0
    assert (
        main(["--env", str(env), "crear-cliente", "--nombre", "Prueba", "--scopes", "consultar"])
        == 0
    )
    salida = capsys.readouterr().out
    client_id = next(ln.split()[-1] for ln in salida.splitlines() if "client_id:" in ln)
    secreto = next(ln.split()[-1] for ln in salida.splitlines() if "client_secret:" in ln)
    with fabrica_sesiones(crear_engine(url))() as sesion:
        fila = sesion.query(Cliente).one()
        assert fila.client_id == client_id and fila.scopes == "consultar"
        assert verificar_secreto(secreto, fila.secreto_hash)

    assert main(["--env", str(env), "worker", "--una-vez"]) == 0
    assert "Procesados 0" in capsys.readouterr().out


def test_config_desde_entorno(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "SRI_DOCS_EC_TOKEN_MINUTOS=5\nSRI_DOCS_EC_CORS_ORIGENES=https://a.com, https://b.com\n# comentario\n",
        encoding="utf-8",
    )
    valores = cargar_dotenv(env)
    assert valores["SRI_DOCS_EC_TOKEN_MINUTOS"] == "5"
    config = Config.desde_entorno(
        {
            "SRI_DOCS_EC_TOKEN_MINUTOS": "5",
            "SRI_DOCS_EC_CORS_ORIGENES": "https://a.com, https://b.com",
        }
    )
    assert config.token_minutos == 5 and config.cors_origenes == ["https://a.com", "https://b.com"]
    assert config.preparar().jwt_secret  # se genera uno temporal
    assert config.destinos_internos == () and config.limite_fallos_por_minuto == 10
    config = Config.desde_entorno({"SRI_DOCS_EC_DESTINOS_INTERNOS": "ERP, 10.0.0.5"})
    assert config.destinos_internos == ("erp", "10.0.0.5")
    # La reserva dura más de lo que puede tardar un envío con todas sus consultas.
    peor = (TIMEOUT_CONEXION + config.timeout_sri) * (config.reintentos_autorizacion + 1)
    assert config.reserva > peor + config.intervalo_autorizacion * config.reintentos_autorizacion


def test_openapi(tmp_path, capsys):
    assert main(["openapi"]) == 0
    esquema = json.loads(capsys.readouterr().out)
    assert "/v1/comprobantes" in esquema["paths"] and esquema["info"]["title"]
    destino = tmp_path / "openapi.json"
    assert main(["openapi", "--salida", str(destino)]) == 0
    assert json.loads(destino.read_text(encoding="utf-8"))["paths"] == esquema["paths"]


def test_url_segura_oculta_la_contrasena():
    from sri_docs_ec_api.db import url_segura

    assert (
        url_segura("postgresql+psycopg://sri:secreto@db:5432/sri")
        == "postgresql+psycopg://sri:***@db:5432/sri"
    )
    assert url_segura("sqlite:///x.sqlite3") == "sqlite:///x.sqlite3"
    assert "secreto" not in url_segura("no es una url://sri:secreto@")


def test_openapi_json_al_dia(tmp_path, capsys):
    """docs/openapi.json se regenera con `sri-docs-ec openapi --salida <ruta>`."""
    import json
    from pathlib import Path

    salida = tmp_path / "openapi.json"
    assert main(["openapi", "--salida", str(salida)]) == 0
    generado = json.loads(salida.read_text(encoding="utf-8"))
    ruta_publicada = Path(__file__).parents[1] / "docs" / "openapi.json"
    publicado = json.loads(ruta_publicada.read_text(encoding="utf-8"))
    assert generado == publicado, (
        "docs/openapi.json está desactualizado: ejecute "
        "`sri-docs-ec openapi --salida docs/openapi.json`"
    )


def test_config_numerica_mal_escrita_da_error_claro():
    import pytest

    from sri_docs_ec_api.config import ErrorConfiguracion

    with pytest.raises(ErrorConfiguracion, match="SRI_DOCS_EC_TOKEN_MINUTOS"):
        Config.desde_entorno({"SRI_DOCS_EC_TOKEN_MINUTOS": "sesenta"})
    config = Config.desde_entorno({"SRI_DOCS_EC_WORKER_BACKOFF_MAXIMO": "600"})
    assert config.worker_backoff_maximo == 600.0
