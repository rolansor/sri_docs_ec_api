"""``Idempotency-Key``: repetir una petición no emite otro comprobante."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from sri_docs_ec.sri import SRINoDisponible
from sri_docs_ec_api.db import Comprobante

from .conftest import RUC, autorizacion, respuesta_autorizacion, respuesta_recepcion

LLAVE = {"Idempotency-Key": "pedido-1001"}


@pytest.fixture
def emitir(http, token, emisor_registrado, factura_json):
    """Emite la factura de ejemplo con esa llave y los cambios que se pidan."""

    def emitir(cabeceras=LLAVE, **cambios):
        return http.post(
            "/v1/comprobantes", json={**factura_json, **cambios}, headers={**token, **cabeceras}
        )

    return emitir


def test_la_misma_llave_devuelve_el_mismo(app, emitir, sri_autoriza):
    primera, segunda = emitir(), emitir()
    assert primera.status_code == segunda.status_code == 201
    assert primera.json() == segunda.json() and primera.json()["estado"] == "AUTORIZADO"
    assert "Idempotency-Replayed" not in primera.headers
    assert segunda.headers["Idempotency-Replayed"] == "true"
    assert len(sri_autoriza.llamadas) == 2  # el envío y la consulta de la primera, y nada más
    # Otra llave, o ninguna, es otra venta.
    otra = emitir({"Idempotency-Key": "pedido-1002"}, esperar=False)
    ninguna = emitir({}, esperar=False)
    assert [r.json()["numero"][-1] for r in (primera, otra, ninguna)] == ["1", "2", "3"]


def test_la_misma_llave_con_otros_datos_se_rechaza(emitir, factura_json):
    clave = emitir(esperar=False).json()["clave_acceso"]
    otro = {**factura_json["comprobante"], "fecha_emision": "2026-10-18"}
    r = emitir(comprobante=otro, esperar=False)
    assert r.status_code == 422 and clave in r.json()["detail"]
    # El orden de los campos y ``esperar`` no son datos del comprobante.
    al_reves = dict(reversed(factura_json["comprobante"].items()))
    assert emitir(comprobante=al_reves, esperar=False).json()["clave_acceso"] == clave


def test_la_que_falla_no_gasta_la_llave_ni_el_numero(emitir, factura_json):
    r = emitir(comprobante={**factura_json["comprobante"], "detalles": []}, esperar=False)
    assert r.status_code == 422
    r = emitir(esperar=False)
    assert r.status_code == 201 and r.json()["numero"] == "001-001-000000001"


def test_repetir_termina_lo_que_quedo_a_medias(emitir, sri):
    """Se cortó antes de enviarlo: la repetición lo envía, sin esperar al worker."""
    clave = emitir(esperar=False).json()["clave_acceso"]
    sri([SRINoDisponible("Error de red SRI: ReadTimeout")])
    c = emitir().json()
    assert (c["clave_acceso"], c["estado"], c["intentos_envio"]) == (clave, "FIRMADO", 1)
    # Ya tiene su próximo intento programado: insistir no golpea al SRI.
    falso = sri([respuesta_recepcion("RECIBIDA")])
    assert emitir().json()["intentos_envio"] == 1 and falso.llamadas == []


def test_diez_a_la_vez_con_la_misma_llave_emiten_uno(app, http, token, emitir):
    with ThreadPoolExecutor(max_workers=10) as pool:
        respuestas = list(pool.map(lambda _: emitir(esperar=False), range(10)))
    assert {r.status_code for r in respuestas} == {201}
    assert len({r.json()["clave_acceso"] for r in respuestas}) == 1
    assert sum("Idempotency-Replayed" not in r.headers for r in respuestas) == 1
    with app.state.sesiones() as sesion:
        assert sesion.query(Comprobante).count() == 1
    [contador] = http.get(f"/v1/emisores/{RUC}/secuenciales", headers=token).json()
    assert contador["ultimo"] == 1


def test_la_llave_es_de_cada_cliente(app, emitir, sri):
    """Dos integraciones pueden usar el mismo número de pedido."""
    from sri_docs_ec_api.db import Cliente

    clave = emitir(esperar=False).json()["clave_acceso"]
    with app.state.sesiones() as sesion:
        lector = sesion.query(Cliente).filter_by(client_id="cli_lector").one()
        fila = sesion.query(Comprobante).one()
        fila.cliente_id = lector.id  # como si lo hubiera emitido el otro
        fila.secuencial = 99
        sesion.commit()
    sri([respuesta_recepcion("RECIBIDA"), respuesta_autorizacion(autorizacion("AUTORIZADO"))])
    r = emitir()
    assert "Idempotency-Replayed" not in r.headers and r.json()["clave_acceso"] != clave


def test_una_llave_vacia_o_enorme_no_vale(emitir):
    assert emitir({"Idempotency-Key": ""}).status_code == 422
    assert emitir({"Idempotency-Key": "x" * 256}).status_code == 422
