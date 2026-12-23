"""Corregir un rechazado, y qué se hace cuando el SRI no contesta en su plazo."""

from __future__ import annotations

import datetime as dt

import pytest

from sri_docs_ec.sri import SRINoDisponible
from sri_docs_ec_api import worker
from sri_docs_ec_api.db import Comprobante, ahora
from sri_docs_ec_api.servicios.emision import Emision

from .conftest import HACE_MUCHO, autorizacion, mensaje, respuesta_autorizacion, respuesta_recepcion

RECIBIDA = respuesta_recepcion("RECIBIDA")
AUTORIZADA = respuesta_autorizacion(autorizacion("AUTORIZADO"))
RECHAZO = autorizacion("NO AUTORIZADO", [mensaje("52", "ERROR EN DIFERENCIAS")])
UN_DIA = dt.timedelta(hours=24)


@pytest.fixture
def emitir(http, token, emisor_registrado, factura_json, sri):
    """Emite la factura de ejemplo y el SRI contesta eso."""

    def emitir(*respuestas) -> dict:
        sri(respuestas)
        r = http.post("/v1/comprobantes", json=factura_json, headers=token)
        assert r.status_code == 201, r.text
        return r.json()

    return emitir


@pytest.fixture
def pedir(http, token):
    """``pedir(clave, "reiniciar", cuerpo)``: un POST a esa acción del comprobante."""

    def pedir(clave: str, accion: str, cuerpo: dict | None = None):
        return http.post(f"/v1/comprobantes/{clave}/{accion}", json=cuerpo, headers=token)

    return pedir


def test_se_corrige_con_el_mismo_numero_y_la_misma_clave(emitir, pedir, sri, factura_json):
    c = emitir(RECIBIDA, respuesta_autorizacion(RECHAZO))
    assert c["estado"] == "NO_AUTORIZADO" and c["error"]["categoria"] == "rechazo"
    # Un rechazo también trae número y fecha: no son de una autorización.
    assert c["numero_autorizacion"] is None and c["fecha_autorizacion"] is None

    corregido = factura_json["comprobante"]
    corregido["comprador"]["razon_social"] = "JUANA PEREZ"
    corregido["detalles"][0]["impuestos"][0]["base_imponible"] = "21.00"
    corregido["detalles"][0]["descripcion"] = "OTRO PRODUCTO"
    falso = sri([RECIBIDA, AUTORIZADA])
    r = pedir(c["clave_acceso"], "reiniciar", {"comprobante": corregido, "esperar": True})
    assert r.status_code == 200, r.text
    c2 = r.json()
    assert c2["estado"] == "AUTORIZADO" and c2["receptor"]["nombre"] == "JUANA PEREZ"
    assert (c2["clave_acceso"], c2["numero"]) == (c["clave_acceso"], c["numero"])
    enviado = falso.llamadas[0][1]["xml"]
    assert b"OTRO PRODUCTO" in enviado and c["clave_acceso"].encode() in enviado


def test_el_rechazo_de_antes_no_es_la_respuesta_al_corregido(emitir, pedir, sri):
    clave = emitir(RECIBIDA, respuesta_autorizacion(RECHAZO))["clave_acceso"]
    # El SRI recibe el corregido y, mientras lo procesa, sigue devolviendo el rechazo de antes.
    viejo = respuesta_autorizacion(RECHAZO)
    sri([RECIBIDA, viejo, viejo])
    c = pedir(clave, "reiniciar", {"esperar": True}).json()
    assert c["estado"] == "ENVIADO" and c["error"]["categoria"] == "en_proceso"
    otro = autorizacion(
        "NO AUTORIZADO", RECHAZO.mensajes.mensaje, fecha="2026-10-17T11:30:00-05:00"
    )
    sri([respuesta_autorizacion(otro)])
    assert pedir(clave, "procesar").json()["estado"] == "NO_AUTORIZADO"


def test_al_corregir_el_numero_no_cambia(emitir, pedir, factura_json):
    clave = emitir(RECIBIDA, respuesta_autorizacion(RECHAZO))["clave_acceso"]
    cuerpo = factura_json["comprobante"]
    for otro in ({"secuencial": 2}, {"punto_emision": "002"}, {"establecimiento": 2}):
        r = pedir(clave, "reiniciar", {"comprobante": {**cuerpo, **otro}})
        assert r.status_code == 422 and "001-001-000000001" in r.json()["detail"], otro
    # Decir el que ya tiene, escrito de otra forma, sí vale. Y sin él, también.
    mismo = {**cuerpo, "secuencial": "1", "punto_emision": 1}
    assert pedir(clave, "reiniciar", {"comprobante": mismo}).status_code == 200
    # Con datos que no valen no se pierde lo que había.
    r = pedir(clave, "reiniciar", {"comprobante": {**cuerpo, "detalles": []}})
    assert r.status_code == 422 and r.json()["detail"][0]["campo"] == "detalles"


def test_con_otra_fecha_la_clave_cambia(http, token, emitir, pedir, factura_json):
    """La fecha va dentro de la clave: es lo que toca con un rechazo por fecha (65 y 67)."""
    c = emitir(respuesta_recepcion("DEVUELTA", [mensaje("65", "FECHA EMISION EXTEMPORANEA")]))
    cuerpo = {**factura_json["comprobante"], "fecha_emision": "2026-10-20"}
    c2 = pedir(c["clave_acceso"], "reiniciar", {"comprobante": cuerpo}).json()
    assert c2["clave_acceso"].startswith("20102026") and c2["numero"] == c["numero"]
    # Los ocho dígitos al azar son los mismos; el último, el verificador, se recalcula.
    assert c2["clave_acceso"][8:48] == c["clave_acceso"][8:48]
    r = http.get(f"/v1/comprobantes/{c['clave_acceso']}", headers=token)
    assert r.status_code == 404


def test_no_se_corrige_lo_que_quiza_ya_tiene_el_sri(emitir, pedir):
    caido = emitir(SRINoDisponible("Error de red SRI: ReadTimeout"))
    enviado = emitir(RECIBIDA, respuesta_autorizacion(), respuesta_autorizacion())
    autorizado = emitir(RECIBIDA, AUTORIZADA)
    assert [c["estado"] for c in (caido, enviado, autorizado)] == [
        "FIRMADO",
        "ENVIADO",
        "AUTORIZADO",
    ]
    for c in (caido, enviado, autorizado):
        assert pedir(c["clave_acceso"], "reiniciar").status_code == 409
        assert c["clave_acceso"]


def test_no_se_corrige_uno_que_se_corto_a_mitad_del_envio(
    http, token, emisor_registrado, factura_json, pedir, sri, cambiar
):
    """El proceso murió mientras hablaba con el SRI: nadie llegó a anotar si lo envió."""
    r = http.post("/v1/comprobantes", json={**factura_json, "esperar": False}, headers=token)
    clave = r.json()["clave_acceso"]
    cambiar(Comprobante, reservado_hasta=ahora() - dt.timedelta(seconds=1))
    r = pedir(clave, "reiniciar")
    assert r.status_code == 409 and "a medias" in r.json()["detail"]
    # Se sigue enviando tal cual, y el SRI dice que ya lo tenía.
    registrada = respuesta_recepcion("DEVUELTA", [mensaje("43", "CLAVE ACCESO REGISTRADA")])
    sri([registrada, AUTORIZADA])
    assert pedir(clave, "procesar").json()["estado"] == "AUTORIZADO"


def test_se_reinicia_con_el_emisor_de_hoy_y_el_ambiente_de_antes(
    http, token, emitir, pedir, sri, datos_emisor
):
    c = emitir(respuesta_recepcion("DEVUELTA", [mensaje("56", "ESTABLECIMIENTO CERRADO")]))
    nuevos = {**datos_emisor, "razon_social": "OTRO NOMBRE S.A.", "ambiente": "produccion"}
    assert http.post("/v1/emisores", json=nuevos, headers=token).json()["ambiente"] == "produccion"
    falso = sri([RECIBIDA, AUTORIZADA])
    c2 = pedir(c["clave_acceso"], "reiniciar", {"esperar": True}).json()
    assert c2["estado"] == "AUTORIZADO" and c2["ambiente"] == "pruebas"
    xml = falso.llamadas[0][1]["xml"]
    assert b"OTRO NOMBRE S.A." in xml and b"<ambiente>1</ambiente>" in xml


# -- el plazo ------------------------------------------------------------------------------------


def test_a_las_24_horas_se_deja_de_preguntar(
    http, token, config, emitir, pedir, sri, cambiar, entregas_webhook
):
    http.post("/v1/webhooks", json={"url": "https://cliente.example.com/hook"}, headers=token)
    sin_nada = respuesta_autorizacion()
    c = emitir(RECIBIDA, sin_nada, sin_nada)
    assert c["estado"] == "ENVIADO" and c["proximo_intento"] and entregas_webhook == []

    # El SRI responde y sigue sin decir nada, y su plazo ya pasó.
    cambiar(Comprobante, enviado=ahora() - UN_DIA, proximo_intento=HACE_MUCHO)
    sri([sin_nada, sin_nada])
    avisos: list[dict] = []
    assert worker.ejecutar(config, una_vez=True, enviar_webhook=anotar_en(avisos)) == 1
    c = http.get(f"/v1/comprobantes/{c['clave_acceso']}", headers=token).json()
    assert c["estado"] == "ENVIADO" and c["proximo_intento"] is None
    assert c["error"]["categoria"] == "sin_respuesta" and c["error"]["reintentable"]
    assert [a["X-SriDocs-Evento"] for a in avisos] == ["SIN_RESPUESTA"]
    # Ya no se le pregunta, ni se avisa otra vez.
    assert worker.ejecutar(config, una_vez=True, enviar_webhook=anotar_en(avisos)) == 0
    assert len(avisos) == 1

    # Pedirlo manda otra vez el mismo XML, y el plazo vuelve a contar.
    falso = sri([RECIBIDA, sin_nada, sin_nada])
    c2 = pedir(c["clave_acceso"], "procesar").json()
    assert falso.llamadas[0][0] == "validarComprobante"
    assert c2["estado"] == "ENVIADO" and c2["proximo_intento"] and c2["intentos_envio"] == 2


def anotar_en(avisos: list):
    return lambda url, cuerpo, cabeceras: avisos.append(cabeceras) or 200


def test_cuando_se_vuelve_a_preguntar(config):
    emision = Emision(None, config, None)

    def espera(hace: dt.timedelta, responde: bool = True) -> float | None:
        fila = Comprobante(estado="ENVIADO", enviado=ahora() - hace, intentos_envio=1)
        cuando = emision._cuando_le_toca(fila, responde)
        return cuando and round((cuando - ahora()).total_seconds(), -1)

    # Medio minuto al principio, después la mitad de lo que lleva y como mucho una hora.
    assert espera(dt.timedelta(seconds=5)) == 30
    assert espera(dt.timedelta(minutes=20)) == 600
    assert espera(dt.timedelta(hours=9)) == 3600
    # Nunca más allá del plazo; cumplido, solo se insiste si es el SRI quien no responde.
    assert espera(UN_DIA - dt.timedelta(minutes=10)) == 600
    assert espera(UN_DIA) is None and espera(3 * UN_DIA) is None
    assert espera(3 * UN_DIA, responde=False) == 3600
