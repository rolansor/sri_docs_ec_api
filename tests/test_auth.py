"""OAuth2 client credentials, API keys y scopes."""

import base64

from sri_docs_ec_api.auth import emitir_token

from .conftest import CLIENT_ID, CLIENT_SECRET


def test_token_y_scopes(http, cliente_api):
    r = http.post("/oauth/token", data=cliente_api)
    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["token_type"] == "bearer" and cuerpo["expires_in"] == 3600
    assert cuerpo["scope"] == "admin consultar emitir"

    r = http.post("/oauth/token", data={**cliente_api, "scope": "consultar"})
    assert r.json()["scope"] == "consultar"
    r = http.post("/oauth/token", data={**cliente_api, "scope": "volar"})
    assert r.status_code == 400
    r = http.post("/oauth/token", data={**cliente_api, "grant_type": "password"})
    assert r.status_code == 400


def test_credenciales_malas_y_basic(http, cliente_api):
    r = http.post("/oauth/token", data={"client_id": CLIENT_ID, "client_secret": "mala"})
    assert r.status_code == 401
    r = http.post("/oauth/token", data={})
    assert r.status_code == 400
    basic = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    r = http.post("/oauth/token", headers={"Authorization": f"Basic {basic}"})
    assert r.status_code == 200


def test_rutas_protegidas(http, cliente_api, token, token_lector):
    assert http.get("/v1/emisores").status_code == 401
    assert http.get("/v1/emisores", headers={"Authorization": "Bearer basura"}).status_code == 401
    assert http.get("/v1/emisores", headers={"Authorization": "Token x"}).status_code == 401
    assert http.get("/v1/emisores", headers=token).status_code == 200
    # API key: client_id.secret
    assert (
        http.get("/v1/emisores", headers={"X-API-Key": f"{CLIENT_ID}.{CLIENT_SECRET}"}).status_code
        == 200
    )
    assert http.get("/v1/emisores", headers={"X-API-Key": f"{CLIENT_ID}.mala"}).status_code == 401
    # Scope insuficiente
    r = http.post("/v1/emisores", json={}, headers=token_lector)
    assert r.status_code == 403 and "admin" in r.json()["detail"]


def test_token_expirado_y_cliente_inactivo(app, http, cliente_api):
    secreto = app.state.config.jwt_secret
    vencido, _ = emitir_token(secreto, CLIENT_ID, {"consultar"}, minutos=-1)
    r = http.get("/v1/emisores", headers={"Authorization": f"Bearer {vencido}"})
    assert r.status_code == 401 and "expir" in r.json()["detail"]
    fantasma, _ = emitir_token(secreto, "cli_inexistente", {"consultar"}, minutos=5)
    assert (
        http.get("/v1/emisores", headers={"Authorization": f"Bearer {fantasma}"}).status_code == 401
    )


def test_health_y_docs(http):
    r = http.get("/health")
    assert r.status_code == 200 and r.json()["estado"] == "ok" and r.json()["base_datos"] == "ok"
    assert http.get("/openapi.json").status_code == 200
    assert "clientCredentials" in http.get("/openapi.json").text


def test_verificacion_de_secretos_con_cache_y_tiempo_constante(app, cliente_api, monkeypatch):
    from sri_docs_ec_api.auth import dependencias

    llamadas = []
    original = dependencias.verificar_secreto
    monkeypatch.setattr(
        dependencias, "verificar_secreto", lambda s, a: llamadas.append(s) or original(s, a)
    )
    dependencias.olvidar_verificaciones()
    with app.state.sesiones() as sesion:
        assert dependencias.autenticar_cliente(sesion, CLIENT_ID, CLIENT_SECRET) is not None
        assert dependencias.autenticar_cliente(sesion, CLIENT_ID, CLIENT_SECRET) is not None
        assert len(llamadas) == 1  # el segundo acierto sale del caché
        assert dependencias.autenticar_cliente(sesion, CLIENT_ID, "mala") is None
        assert dependencias.autenticar_cliente(sesion, CLIENT_ID, "mala") is None
        assert len(llamadas) == 3  # los fallos no se recuerdan
        # Un client_id inexistente también pasa por PBKDF2 (mismo tiempo de respuesta).
        assert dependencias.autenticar_cliente(sesion, "cli_no_existe", "x") is None
        assert len(llamadas) == 4
