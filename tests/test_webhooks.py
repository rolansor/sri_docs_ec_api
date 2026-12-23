"""Webhooks: la URL debe ser pública (sin SSRF hacia la red interna) y no se siguen redirecciones."""

import pytest

from sri_docs_ec_api.redes import comprobar_destino_publico, comprobar_url_externa
from sri_docs_ec_api.servicios.webhooks import enviar_http


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/hook",
        "http://127.0.0.1/hook",
        "http://[::1]/hook",
        "http://10.0.0.5/hook",
        "http://192.168.1.10:8080/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://db:5432/",
        "http://api.internal/hook",
        "ftp://cliente.example.com/hook",
        "https://usuario:clave@cliente.example.com/hook",
        "cliente.example.com/hook",
    ],
)
def test_url_interna_rechazada(http, token, url):
    r = http.post("/v1/webhooks", json={"url": url}, headers=token)
    assert r.status_code == 422, r.text
    with pytest.raises(ValueError):
        comprobar_url_externa(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://cliente.example.com/hook",
        "http://8.8.8.8/hook",
        "https://mi-sistema.com.ec:8443/sri",
    ],
)
def test_url_publica_aceptada(url):
    assert comprobar_url_externa(f"  {url} ") == url


def test_enviar_http_no_conecta_a_la_red_interna():
    with pytest.raises(ValueError, match="interna"):
        enviar_http("http://127.0.0.1:9/hook", b"{}", {})
    with pytest.raises(ValueError, match="interna"):
        comprobar_destino_publico("http://[::1]/hook")


def test_baja_de_webhook_sale_del_listado_y_conserva_entregas(http, token):
    wh = http.post("/v1/webhooks", json={"url": "https://cliente.example.com/hook"}, headers=token)
    id_webhook = wh.json()["id"]
    assert [w["id"] for w in http.get("/v1/webhooks", headers=token).json()] == [id_webhook]
    assert http.delete(f"/v1/webhooks/{id_webhook}", headers=token).status_code == 204
    assert http.get("/v1/webhooks", headers=token).json() == []
    assert http.get(f"/v1/webhooks/{id_webhook}/entregas", headers=token).status_code == 200
    assert http.delete("/v1/webhooks/999", headers=token).status_code == 404


def test_secreto_guardado_cifrado_y_firma_valida(app, http, token):
    from sri_docs_ec_api.db import Webhook
    from sri_docs_ec_api.servicios.webhooks import secreto_en_claro

    r = http.post("/v1/webhooks", json={"url": "https://cliente.example.com/hook"}, headers=token)
    secreto = r.json()["secreto"]
    with app.state.sesiones() as sesion:
        fila = sesion.get(Webhook, r.json()["id"])
        assert fila.secreto != secreto and fila.secreto.startswith("gAAAA")
        assert secreto_en_claro(fila.secreto, app.state.cifrador) == secreto
    # Un secreto propio que parezca un token Fernet no se admite.
    r = http.post(
        "/v1/webhooks",
        json={"url": "https://cliente.example.com/hook", "secreto": "gAAAAAxxxxxxxxxxxxxx"},
        headers=token,
    )
    assert r.status_code == 422


def test_entregas_fallidas_se_reintentan(
    app, config, http, token, emisor_registrado, factura_json, sri
):
    import datetime as dt

    from sri_docs_ec.sri import SRINoDisponible
    from sri_docs_ec_api import worker
    from sri_docs_ec_api.db import Comprobante, EntregaWebhook
    from sri_docs_ec_api.servicios.webhooks import MAX_INTENTOS

    from .conftest import autorizacion, respuesta_autorizacion, respuesta_recepcion

    wh = http.post("/v1/webhooks", json={"url": "https://cliente.example.com/hook"}, headers=token)
    sri([SRINoDisponible("Error de red SRI: ReadTimeout")])
    clave = http.post("/v1/comprobantes", json=factura_json, headers=token).json()["clave_acceso"]
    with app.state.sesiones() as sesion:
        sesion.query(Comprobante).one().proximo_intento = None
        sesion.commit()

    # El servidor del cliente responde 500 al autorizarse: la entrega queda programada.
    sri([respuesta_recepcion("RECIBIDA"), respuesta_autorizacion(autorizacion("AUTORIZADO"))])
    assert worker.ejecutar(config, una_vez=True, enviar_webhook=lambda u, c, h: 500) == 1
    entregas = http.get(f"/v1/webhooks/{wh.json()['id']}/entregas", headers=token).json()
    assert len(entregas) == 1
    assert entregas[0]["estado_http"] == 500 and entregas[0]["intentos"] == 1
    assert entregas[0]["proximo_intento"] is not None
    assert http.get(f"/v1/comprobantes/{clave}", headers=token).json()["estado"] == "AUTORIZADO"

    # Aún no vence: el worker no la toca. Vencida: la reintenta y esta vez llega.
    recibidas = []
    worker.ejecutar(config, una_vez=True, enviar_webhook=lambda u, c, h: recibidas.append(h) or 200)
    assert recibidas == []
    with app.state.sesiones() as sesion:
        entrega = sesion.query(EntregaWebhook).one()
        entrega.proximo_intento = dt.datetime(2000, 1, 1)
        sesion.commit()
    worker.ejecutar(config, una_vez=True, enviar_webhook=lambda u, c, h: recibidas.append(h) or 200)
    assert len(recibidas) == 1 and recibidas[0]["X-SriDocs-Intento"] == "2"
    entregas = http.get(f"/v1/webhooks/{wh.json()['id']}/entregas", headers=token).json()
    assert entregas[0]["estado_http"] == 200 and entregas[0]["error"] == ""
    assert entregas[0]["intentos"] == 2 and entregas[0]["proximo_intento"] is None

    # Tras agotar los intentos deja de programarse.
    with app.state.sesiones() as sesion:
        entrega = sesion.query(EntregaWebhook).one()
        entrega.intentos = MAX_INTENTOS - 1
        entrega.proximo_intento = dt.datetime(2000, 1, 1)
        sesion.commit()
    worker.ejecutar(config, una_vez=True, enviar_webhook=lambda u, c, h: 503)
    entregas = http.get(f"/v1/webhooks/{wh.json()['id']}/entregas", headers=token).json()
    assert entregas[0]["intentos"] == MAX_INTENTOS and entregas[0]["proximo_intento"] is None
