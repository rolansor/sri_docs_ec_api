"""Quién envía qué: la reserva de un comprobante y las pasadas del worker."""

from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pytest

from sri_docs_ec.sri import SRINoDisponible
from sri_docs_ec_api import worker
from sri_docs_ec_api.db import Comprobante, ahora

from .conftest import HACE_MUCHO, RUC, autorizacion, respuesta_autorizacion, respuesta_recepcion

RECIBIDA = respuesta_recepcion("RECIBIDA")
AUTORIZADA = respuesta_autorizacion(autorizacion("AUTORIZADO"))
CAIDO = SRINoDisponible("Error de red SRI: ReadTimeout")
EN_UN_RATO = dt.timedelta(minutes=5)


@pytest.fixture
def firmar(http, token, emisor_registrado, factura_json):
    """Emite sin esperar, y deja que le toque ya al worker."""

    def firmar(veces: int = 1) -> list[str]:
        cuerpo = {**factura_json, "esperar": False}
        respuestas = [
            http.post("/v1/comprobantes", json=cuerpo, headers=token) for _ in range(veces)
        ]
        return [r.json()["clave_acceso"] for r in respuestas]

    return firmar


@pytest.fixture
def ver(http, token):
    return lambda clave: http.get(f"/v1/comprobantes/{clave}", headers=token).json()


def pasada(config) -> int:
    return worker.ejecutar(config, una_vez=True, enviar_webhook=lambda *_: 200)


def test_lo_recien_firmado_le_toca_al_worker(config, firmar, ver, sri):
    [clave] = firmar()
    sri([RECIBIDA, AUTORIZADA])
    assert pasada(config) == 1 and ver(clave)["estado"] == "AUTORIZADO"


def test_con_el_sri_caido_deja_el_resto_para_despues(
    http, token, config, firmar, ver, sri, datos_emisor
):
    """Producción y pruebas son servidores distintos: que uno esté caído no frena al otro."""
    de_pruebas = firmar(2)
    http.post("/v1/emisores", json={**datos_emisor, "ambiente": "produccion"}, headers=token)
    de_produccion = firmar(5)
    falso = sri([CAIDO, CAIDO, CAIDO, RECIBIDA, AUTORIZADA, RECIBIDA, AUTORIZADA])
    assert pasada(config) == 5  # tres de producción, y ahí para; los dos de pruebas
    assert falso.respuestas == []
    assert [ver(c)["estado"] for c in de_pruebas] == ["AUTORIZADO"] * 2
    assert [ver(c)["intentos_envio"] for c in de_produccion] == [1, 1, 1, 0, 0]


def test_lo_que_otro_esta_enviando_no_se_toca(http, token, config, firmar, ver, sri, cambiar):
    [clave] = firmar()
    cambiar(Comprobante, reservado_hasta=ahora() + EN_UN_RATO)
    falso = sri([RECIBIDA, AUTORIZADA])
    assert pasada(config) == 0
    r = http.post(f"/v1/comprobantes/{clave}/procesar", headers=token)
    assert r.status_code == 200 and r.json()["estado"] == "FIRMADO"
    r = http.post(f"/v1/comprobantes/{clave}/reiniciar", headers=token)
    assert r.status_code == 409 and "enviando" in r.json()["detail"]
    assert falso.llamadas == []
    # Quien lo tenía murió: al vencer la reserva lo toma el siguiente.
    cambiar(Comprobante, reservado_hasta=HACE_MUCHO)
    assert pasada(config) == 1 and ver(clave)["estado"] == "AUTORIZADO"


def test_varios_a_la_vez_lo_envian_una_sola_vez(app, http, token, config, firmar, sri):
    claves = firmar(3)
    falso = sri([RECIBIDA, AUTORIZADA] * 3)
    falso_llamar = falso.llamar

    def llamar(operacion, **k):  # cada quien recibe la respuesta de lo que preguntó
        falso.respuestas.sort(
            key=lambda r: hasattr(r, "autorizaciones") is (operacion == "validarComprobante")
        )
        return falso_llamar(operacion, **k)

    falso.llamar = llamar
    with ThreadPoolExecutor(max_workers=6) as pool:
        un_worker = (worker.una_pasada, config, app.state.sesiones, app.state.cifrador)
        tareas = [pool.submit(*un_worker, lambda *_: 200) for _ in range(3)]
        tareas += [
            pool.submit(http.post, f"/v1/comprobantes/{c}/procesar", headers=token) for c in claves
        ]
        for tarea in tareas:
            tarea.result()
    enviados = [k for operacion, k in falso.llamadas if operacion == "validarComprobante"]
    assert len(enviados) == 3 and len({k["xml"] for k in enviados}) == 3


def test_quien_pierde_la_reserva_no_pisa_al_que_siguio(app, http, token, firmar, ver, sri):
    [clave] = firmar()
    falso = sri([RECIBIDA, AUTORIZADA])
    llamar = falso.llamar

    def mientras_tanto(operacion, **k):  # se venció la reserva y otro ya lo está enviando
        with app.state.sesiones() as sesion:
            fila = sesion.query(Comprobante).one()
            fila.reservado_hasta, fila.intentos_envio = ahora() + EN_UN_RATO, 7
            sesion.commit()
        return llamar(operacion, **k)

    falso.llamar = mientras_tanto
    r = http.post(f"/v1/comprobantes/{clave}/procesar", headers=token)
    assert r.status_code == 200, r.text
    assert ver(clave)["estado"] == "FIRMADO" and ver(clave)["intentos_envio"] == 7


def test_un_fallo_tardio_tampoco_pisa_al_que_siguio(app, http, token, firmar, ver, sri):
    [clave] = firmar()

    def falla(*_, **__):  # se venció la reserva, otro ya lo está enviando, y este se cae
        with app.state.sesiones() as sesion:
            sesion.query(Comprobante).one().reservado_hasta = suya = ahora() + EN_UN_RATO
            sesion.commit()
        reservas.append(suya)
        raise KeyError("algo que nadie esperaba")

    reservas: list = []
    sri([]).llamar = falla
    assert http.post(f"/v1/comprobantes/{clave}/procesar", headers=token).status_code == 200
    assert ver(clave)["intentos_envio"] == 0 and ver(clave)["error"] is None
    with app.state.sesiones() as sesion:
        assert [sesion.query(Comprobante).one().reservado_hasta] == reservas


def test_un_fallo_raro_no_pierde_el_comprobante(http, token, emisor_registrado, factura_json, sri):
    """Ya está firmado y numerado: un 500 haría creer que no existe."""
    sri([KeyError("algo que nadie esperaba")])
    r = http.post("/v1/comprobantes", json=factura_json, headers=token)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["estado"] == "FIRMADO" and c["proximo_intento"] and "KeyError" in c["error"]["detalle"]
    # Pudo fallar después de que el SRI lo recibiera: no se deja corregir a ciegas.
    r = http.post(f"/v1/comprobantes/{c['clave_acceso']}/reiniciar", headers=token)
    assert r.status_code == 409 and c["intentos_envio"] == 1


def test_lo_firmado_se_envia_aunque_el_certificado_ya_no_este(app, config, firmar, ver, sri):
    from sri_docs_ec_api.db import Emisor

    [clave] = firmar()
    with app.state.sesiones() as sesion:
        emisor = sesion.query(Emisor).filter_by(ruc=RUC).one()
        emisor.p12 = emisor.p12_clave = None
        sesion.commit()
    sri([RECIBIDA, AUTORIZADA])
    assert pasada(config) == 1 and ver(clave)["estado"] == "AUTORIZADO"
