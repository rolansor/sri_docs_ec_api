"""Lo que la API sirve para el navegador: una web estática propia en /web y la página /docs."""

import pytest
from fastapi.testclient import TestClient

from sri_docs_ec_api.config import ErrorConfiguracion
from sri_docs_ec_api.main import crear_app


@pytest.fixture
def web(tmp_path):
    """Una web estática mínima, como la que alguien serviría con SRI_DOCS_EC_WEB_DIR."""
    carpeta = tmp_path / "web"
    carpeta.mkdir()
    (carpeta / "index.html").write_text("<!doctype html><title>Mi web</title>", encoding="utf-8")
    (carpeta / "app.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secreto.txt").write_text("no", encoding="utf-8")
    return carpeta


def test_se_sirve_en_web(config, web):
    config.web_dir = str(web)
    with TestClient(crear_app(config)) as http:
        r = http.get("/web/")
        assert r.status_code == 200 and "Mi web" in r.text
        assert http.get("/web/app.js").status_code == 200
        assert http.get("/web/no-existe.html").status_code == 404
        # Nada fuera de la carpeta.
        assert http.get("/web/../secreto.txt").status_code == 404
        # Las rutas de la API siguen intactas.
        assert http.get("/health").status_code == 200


def test_carpeta_inexistente(config, web):
    config.web_dir = str(web / "no-existe")
    with pytest.raises(ErrorConfiguracion):
        crear_app(config)


def test_sin_web_dir_no_hay_web(http):
    assert http.get("/web/").status_code == 404


def test_docs_en_espanol(http):
    """La página /docs lleva el traductor de Swagger y las secciones con descripción."""
    r = http.get("/docs")
    assert r.status_code == 200 and "Autorizaciones disponibles" in r.text
    assert "swagger-ui" in r.text
    etiquetas = {t["name"]: t["description"] for t in http.get("/openapi.json").json()["tags"]}
    assert "comprobantes" in etiquetas and "Emitir" in etiquetas["comprobantes"]
