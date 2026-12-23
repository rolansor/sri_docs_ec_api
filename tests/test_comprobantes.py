"""Emisión con el SRI simulado: estados, XML, PDF, secuenciales, reintentos, worker, webhooks y correo."""

from __future__ import annotations

import json
import socket

from sri_docs_ec.sri import SRINoDisponible
from sri_docs_ec_api import worker
from sri_docs_ec_api.db import Comprobante, Emisor
from sri_docs_ec_api.servicios.webhooks import verificar_firma

from .conftest import (
    HACE_MUCHO,
    RUC,
    autorizacion,
    mensaje,
    respuesta_autorizacion,
    respuesta_recepcion,
)


def test_emitir_autorizado(http, token, emisor_registrado, factura_json, sri_autoriza):
    r = http.post("/v1/comprobantes", json=factura_json, headers=token)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["estado"] == "AUTORIZADO"
    assert c["numero"] == "001-001-000000001" and len(c["clave_acceso"]) == 49
    assert c["numero_autorizacion"] == "1" * 49 and c["fecha_autorizacion"]
    assert c["receptor"] == {
        "identificacion": "0900000001",
        "nombre": "JUAN PEREZ",
        "email": "juan@example.com",
    }
    assert c["importe_total"] == "24.15" and c["error"] is None and c["emisor"] == RUC
    clave = c["clave_acceso"]
    assert c["enlaces"]["pdf"] == f"/v1/comprobantes/{clave}/pdf"

    r = http.get(f"/v1/comprobantes/{clave}", headers=token)
    assert r.status_code == 200 and r.json()["estado"] == "AUTORIZADO"

    r = http.get(f"/v1/comprobantes/{clave}/xml", headers=token)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    assert b"<autorizacion>" in r.content and r.headers["X-SriDocs-Estado"] == "AUTORIZADO"

    r = http.get(f"/v1/comprobantes/{clave}/pdf", headers=token)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")

    assert http.get("/v1/comprobantes/" + "9" * 49, headers=token).status_code == 404
    # Lo que llegó al SRI es el XML firmado.
    assert b"ds:Signature" in sri_autoriza.llamadas[0][1]["xml"]


def test_secuenciales_automaticos_y_duplicados(http, token, emisor_registrado, factura_json, sri):
    def autoriza():
        sri([respuesta_recepcion("RECIBIDA"), respuesta_autorizacion(autorizacion("AUTORIZADO"))])

    autoriza()
    assert (
        http.post("/v1/comprobantes", json=factura_json, headers=token)
        .json()["numero"]
        .endswith("000000001")
    )
    autoriza()
    assert (
        http.post("/v1/comprobantes", json=factura_json, headers=token)
        .json()["numero"]
        .endswith("000000002")
    )
    # El cliente impone un secuencial mayor: el contador salta.
    factura_json["comprobante"]["secuencial"] = 10
    autoriza()
    assert (
        http.post("/v1/comprobantes", json=factura_json, headers=token)
        .json()["numero"]
        .endswith("000000010")
    )
    autoriza()
    r = http.post("/v1/comprobantes", json=factura_json, headers=token)
    # El 409 dice cuál es el que ya lo tiene: se encuentra también por su número.
    r_numero = http.get("/v1/comprobantes", headers=token, params={"numero": "001-001-000000010"})
    [existente] = r_numero.json()["items"]
    assert r.status_code == 409 and "000000010" in r.json()["detail"]
    assert existente["clave_acceso"] in r.json()["detail"]
    del factura_json["comprobante"]["secuencial"]
    autoriza()
    assert (
        http.post("/v1/comprobantes", json=factura_json, headers=token)
        .json()["numero"]
        .endswith("000000011")
    )
    sec = http.get(f"/v1/emisores/{RUC}/secuenciales", headers=token).json()
    serie = {"tipo": "01", "establecimiento": "001", "punto_emision": "001"}
    assert sec == [{"ambiente": "pruebas", **serie, "ultimo": 11}]

    r = http.get(
        "/v1/comprobantes",
        headers=token,
        params={"estado": "AUTORIZADO", "tipo": "01", "emisor": RUC},
    )
    assert r.json()["total"] == 4 and len(r.json()["items"]) == 4
    assert (
        http.get("/v1/comprobantes", headers=token, params={"desde": "2027-01-01"}).json()["total"]
        == 0
    )
    assert (
        http.get("/v1/comprobantes", headers=token, params={"por_pagina": 2, "pagina": 2})
        .json()["items"][0]["numero"]
        .endswith("000000002")
    )


def test_errores_de_entrada(http, token, emisor_registrado, factura_json, datos_emisor):
    r = http.post(
        "/v1/comprobantes", json={**factura_json, "emisor": "0000000000001"}, headers=token
    )
    assert r.status_code == 404
    sin_detalles = {**factura_json, "comprobante": {**factura_json["comprobante"], "detalles": []}}
    r = http.post("/v1/comprobantes", json=sin_detalles, headers=token)
    assert r.status_code == 422 and r.json()["detail"][0]["campo"] == "detalles"
    r = http.post("/v1/comprobantes", json={**factura_json, "tipo": "02"}, headers=token)
    assert r.status_code == 422
    for malo in ("0", "1000", "A01", "-1", "1.5", "²", [1], True):
        comprobante = {**factura_json["comprobante"], "establecimiento": malo}
        r = http.post(
            "/v1/comprobantes", json={**factura_json, "comprobante": comprobante}, headers=token
        )
        assert r.status_code == 422, malo
        assert r.json()["detail"][0]["campo"] == "establecimiento"
    # Emisor sin certificado
    otro = {**datos_emisor, "ruc": "1790012345001"}
    http.post("/v1/emisores", json=otro, headers=token)
    r = http.post(
        "/v1/comprobantes", json={**factura_json, "emisor": "1790012345001"}, headers=token
    )
    assert r.status_code == 409 and "certificado" in r.json()["detail"]


def test_sri_caido_reintento_y_worker(
    cambiar, config, http, token, emisor_registrado, factura_json, sri, entregas_webhook
):
    wh = http.post("/v1/webhooks", json={"url": "https://cliente.example.com/hook"}, headers=token)
    assert wh.status_code == 201 and wh.json()["secreto"]
    secreto = wh.json()["secreto"]

    sri([SRINoDisponible("Error de red SRI: ReadTimeout")])
    r = http.post("/v1/comprobantes", json=factura_json, headers=token)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["estado"] == "FIRMADO" and c["intentos_envio"] == 1 and c["proximo_intento"]
    assert c["error"]["categoria"] == "sri_caido" and c["error"]["reintentable"]
    clave = c["clave_acceso"]
    assert entregas_webhook == []

    # El worker no lo toca hasta que venza proximo_intento...
    assert worker.ejecutar(config, una_vez=True) == 0
    cambiar(Comprobante, proximo_intento=HACE_MUCHO)
    # ...y cuando vence, lo envía y autoriza, notificando al webhook.
    sri([respuesta_recepcion("RECIBIDA"), respuesta_autorizacion(autorizacion("AUTORIZADO"))])
    entregas: list = []
    assert (
        worker.ejecutar(
            config, una_vez=True, enviar_webhook=lambda u, c, h: entregas.append((u, c, h)) or 200
        )
        == 1
    )
    assert http.get(f"/v1/comprobantes/{clave}", headers=token).json()["estado"] == "AUTORIZADO"
    [(url, cuerpo, cabeceras)] = entregas
    assert url == "https://cliente.example.com/hook"
    assert cabeceras["X-SriDocs-Evento"] == "AUTORIZADO"
    assert verificar_firma(secreto, cuerpo, cabeceras["X-SriDocs-Firma"])
    assert not verificar_firma("otro", cuerpo, cabeceras["X-SriDocs-Firma"])
    datos = json.loads(cuerpo)
    assert (
        datos["comprobante"]["clave_acceso"] == clave
        and datos["comprobante"]["estado"] == "AUTORIZADO"
    )
    entregas_api = http.get(f"/v1/webhooks/{wh.json()['id']}/entregas", headers=token).json()
    assert entregas_api[0]["estado_http"] == 200 and entregas_api[0]["evento"] == "AUTORIZADO"


def test_en_proceso_luego_procesar(http, token, emisor_registrado, factura_json, sri):
    sri([respuesta_recepcion("RECIBIDA"), respuesta_autorizacion(), respuesta_autorizacion()])
    c = http.post("/v1/comprobantes", json=factura_json, headers=token).json()
    assert c["estado"] == "ENVIADO" and c["error"]["categoria"] == "en_proceso"
    sri([respuesta_autorizacion(autorizacion("AUTORIZADO"))])
    r = http.post(f"/v1/comprobantes/{c['clave_acceso']}/procesar", headers=token)
    assert r.status_code == 200 and r.json()["estado"] == "AUTORIZADO"
    # Idempotente: volver a procesar no cambia nada ni llama al SRI.
    assert (
        http.post(f"/v1/comprobantes/{c['clave_acceso']}/procesar", headers=token).json()["estado"]
        == "AUTORIZADO"
    )


def test_devuelto_y_reiniciar(http, token, emisor_registrado, factura_json, sri, entregas_webhook):
    http.post(
        "/v1/webhooks",
        json={"url": "https://x.example.com/h", "eventos": ["DEVUELTO"]},
        headers=token,
    )
    sri([respuesta_recepcion("DEVUELTA", [mensaje("39", "FIRMA INVALIDA")])])
    c = http.post("/v1/comprobantes", json=factura_json, headers=token).json()
    assert c["estado"] == "DEVUELTO" and c["mensajes"][0]["identificador"] == "39"
    assert c["error"]["categoria"] == "rechazo" and not c["error"]["reintentable"]
    assert len(entregas_webhook) == 1 and entregas_webhook[0][2]["X-SriDocs-Evento"] == "DEVUELTO"

    # Se reenvía con el mismo número y la misma clave, como pide el SRI.
    r = http.post(f"/v1/comprobantes/{c['clave_acceso']}/reiniciar", headers=token)
    assert r.status_code == 200, r.text
    c2 = r.json()
    assert c2["estado"] == "FIRMADO" and c2["error"] is None and c2["intentos_envio"] == 0
    assert (c2["clave_acceso"], c2["numero"]) == (c["clave_acceso"], c["numero"])
    sri([respuesta_recepcion("RECIBIDA"), respuesta_autorizacion(autorizacion("AUTORIZADO"))])
    assert (
        http.post(f"/v1/comprobantes/{c2['clave_acceso']}/procesar", headers=token).json()["estado"]
        == "AUTORIZADO"
    )
    # Un AUTORIZADO no se reinicia.
    assert (
        http.post(f"/v1/comprobantes/{c2['clave_acceso']}/reiniciar", headers=token).status_code
        == 409
    )


def test_sin_esperar(http, token, emisor_registrado, factura_json, sri):
    c = http.post("/v1/comprobantes", json={**factura_json, "esperar": False}, headers=token).json()
    assert c["estado"] == "FIRMADO" and c["intentos_envio"] == 0 and c["proximo_intento"]
    r = http.get(f"/v1/comprobantes/{c['clave_acceso']}/xml", headers=token)
    assert b"ds:Signature" in r.content and "firmado" in r.headers["content-disposition"]
    # El PDF sale como vista previa.
    assert http.get(f"/v1/comprobantes/{c['clave_acceso']}/pdf", headers=token).status_code == 200


def test_correo(app, http, token, emisor_registrado, factura_json, sri_autoriza):
    c = http.post("/v1/comprobantes", json=factura_json, headers=token).json()
    clave = c["clave_acceso"]
    r = http.post(f"/v1/comprobantes/{clave}/correo", headers=token)
    assert r.status_code == 409 and "correo configurado" in r.json()["detail"]
    http.put(
        f"/v1/emisores/{RUC}/correo",
        json={
            "transporte": "memoria",
            "remitente": "Empresa <facturacion@empresa.com>",
            "plantilla_asunto": "[{ruc}] {tipo} {numero}",
            "excluidos": ["noreply@empresa.com"],
        },
        headers=token,
    )
    r = http.post(f"/v1/comprobantes/{clave}/correo", headers=token)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "destinatarios": ["juan@example.com"],
        "asunto": f"[{RUC}] FACTURA 001-001-000000001",
        "adjuntos": [f"{clave}.xml", f"{clave}.pdf"],
    }
    assert len(app.state.correo_memoria.enviados) == 1
    assert http.get(f"/v1/comprobantes/{clave}", headers=token).json()["correo_enviado"] is True
    r = http.post(
        f"/v1/comprobantes/{clave}/correo",
        json={"destinatarios": ["noreply@empresa.com"]},
        headers=token,
    )
    assert r.status_code == 422 and "excluidos" in r.json()["detail"]
    r = http.post(
        f"/v1/comprobantes/{clave}/correo",
        json={"destinatarios": ["otro@x.com"], "cc": ["c@x.com"]},
        headers=token,
    )
    assert r.json()["destinatarios"] == ["otro@x.com"]


def test_el_correo_no_sale_a_la_red_interna(
    app, http, token, emisor_registrado, factura_json, sri_autoriza, cambiar, monkeypatch
):
    clave = http.post("/v1/comprobantes", json=factura_json, headers=token).json()["clave_acceso"]
    correo = {"transporte": "smtp", "remitente": "yo@empresa.com", "host": "smtp.empresa.com"}
    r = http.put(f"/v1/emisores/{RUC}/correo", json=correo, headers=token)
    assert r.status_code == 204, r.text
    # El nombre parecía público, y al resolverlo lleva a la red interna.
    interna = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.9", 587))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: interna)
    r = http.post(f"/v1/comprobantes/{clave}/correo", headers=token)
    assert r.status_code == 502 and "interna" in r.json()["detail"]
    # Una plantilla mala guardada antes de que se revisaran.
    cambiar(
        Emisor, correo={"transporte": "memoria", "remitente": "y@x.com", "plantilla_asunto": "{x}"}
    )
    r = http.post(f"/v1/comprobantes/{clave}/correo", headers=token)
    assert r.status_code == 422 and "{x}" in r.json()["detail"]
    assert app.state.correo_memoria.enviados == []


def test_aislamiento_entre_clientes(
    http, token, token_lector, emisor_registrado, factura_json, sri_autoriza
):
    c = http.post("/v1/comprobantes", json=factura_json, headers=token).json()
    assert (
        http.get(f"/v1/comprobantes/{c['clave_acceso']}", headers=token_lector).status_code == 404
    )
    assert http.get("/v1/comprobantes", headers=token_lector).json()["total"] == 0
    assert http.get("/v1/emisores", headers=token_lector).json() == []


def test_secuenciales_concurrentes(http, token, emisor_registrado, factura_json):
    """Diez emisiones simultáneas del mismo punto de emisión reciben números distintos y seguidos."""
    from concurrent.futures import ThreadPoolExecutor

    cuerpo = {**factura_json, "esperar": False}

    def emitir(_i):
        r = http.post("/v1/comprobantes", json=cuerpo, headers=token)
        assert r.status_code == 201, r.text
        return int(r.json()["numero"].split("-")[-1])

    with ThreadPoolExecutor(max_workers=10) as pool:
        numeros = sorted(pool.map(emitir, range(10)))
    assert numeros == list(range(1, 11))
    sec = http.get(f"/v1/emisores/{RUC}/secuenciales", headers=token).json()
    assert sec[0]["ultimo"] == 10


def test_worker_no_se_atasca_con_una_fila_rota(
    app, config, http, token, emisor_registrado, factura_json, sri
):
    """Una fila que lanza algo distinto de ErrorServicio se aplaza y la pasada sigue con las demás."""
    caido = SRINoDisponible("Error de red SRI: ReadTimeout")
    sri([caido, caido])
    primera = http.post("/v1/comprobantes", json=factura_json, headers=token).json()["clave_acceso"]
    segunda = http.post("/v1/comprobantes", json=factura_json, headers=token).json()["clave_acceso"]
    with app.state.sesiones() as sesion:
        for fila in sesion.query(Comprobante).order_by(Comprobante.id):
            fila.proximo_intento = HACE_MUCHO
            if fila.clave_acceso == primera:
                fila.modelo = {"detalles": []}  # ya no se puede reconstruir: ValidationError
        sesion.commit()

    sri([respuesta_recepcion("RECIBIDA"), respuesta_autorizacion(autorizacion("AUTORIZADO"))])
    assert worker.ejecutar(config, una_vez=True) == 2
    rota = http.get(f"/v1/comprobantes/{primera}", headers=token).json()
    sana = http.get(f"/v1/comprobantes/{segunda}", headers=token).json()
    assert sana["estado"] == "AUTORIZADO"
    assert rota["estado"] == "FIRMADO" and rota["proximo_intento"]
    assert "validation" in rota["error"]["detalle"].lower()
    # Mientras no venza la espera, el worker no vuelve a tocarla.
    assert worker.ejecutar(config, una_vez=True) == 0
