"""Endpoints públicos: lectura de XML, RIDE, validaciones, catálogos y límite por IP."""

import threading
from pathlib import Path

from sri_docs_ec.xml import generar_xml
from sri_docs_ec_api.routers import lectura


def test_lectura_xml_multipart_y_crudo(http, factura, autorizacion_de):
    auth = autorizacion_de(factura)
    factura.generar_clave_acceso()
    auth = autorizacion_de(factura, comprobante_xml=generar_xml(factura).decode("utf-8"))
    xml = auth.xml_autorizado().encode("utf-8")

    r = http.post("/v1/lectura/xml", files={"archivo": ("f.xml", xml, "application/xml")})
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert (
        cuerpo["tipo"] == "01"
        and cuerpo["tipo_nombre"] == "Factura"
        and cuerpo["version"] == "2.1.0"
    )
    assert (
        cuerpo["autorizado"]
        and cuerpo["autorizacion"]["numero_autorizacion"] == factura.clave_acceso
    )
    assert cuerpo["comprobante"]["importe_total"] == "124.15"
    assert cuerpo["comprobante"]["comprador"]["razon_social"] == "JUAN PEREZ"

    r = http.post("/v1/lectura/xml", content=xml, headers={"Content-Type": "application/xml"})
    assert r.status_code == 200 and r.json()["clave_acceso"] == factura.clave_acceso

    r = http.post("/v1/lectura/xml/pdf", content=xml, headers={"Content-Type": "application/xml"})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert factura.clave_acceso in r.headers["content-disposition"]


def test_leer_no_frena_a_los_demas(http, factura, monkeypatch):
    """Leer y dibujar tardan: van en otro hilo, no en el que atiende todas las peticiones."""
    hilos: list[str] = []

    def anotando(funcion):
        def envuelta(*a, **k):
            hilos.append(threading.current_thread().name)
            return funcion(*a, **k)

        return envuelta

    for nombre in ("leer_xml", "generar_ride"):
        monkeypatch.setattr(lectura, nombre, anotando(getattr(lectura, nombre)))
    factura.generar_clave_acceso()
    xml = generar_xml(factura)
    assert http.post("/v1/lectura/xml", content=xml).status_code == 200
    assert http.post("/v1/lectura/xml/pdf", content=xml).status_code == 200
    assert len(hilos) == 3 and all("worker thread" in h for h in hilos)


def test_lectura_oficial_y_errores(http):
    xml = (Path(__file__).parent / "fixtures" / "comprobanteRetencion_2.0.0.xml").read_bytes()
    r = http.post("/v1/lectura/xml", content=xml)
    assert r.status_code == 200 and r.json()["tipo"] == "07" and not r.json()["autorizado"]
    assert r.json()["rellenos"] == []
    # Un dato que no vale no impide leer: se repara y la respuesta dice cuál fue.
    base = xml.split(b"<baseImponible>", 1)[1].split(b"</baseImponible>", 1)[0]
    raro = xml.replace(b"<baseImponible>" + base, b"<baseImponible>mucho", 1)
    r = http.post("/v1/lectura/xml", content=raro)
    assert r.status_code == 200 and len(r.json()["rellenos"]) == 1
    assert r.json()["rellenos"][0].endswith(".base_imponible")
    assert http.post("/v1/lectura/xml/pdf", content=raro).content.startswith(b"%PDF")
    assert http.post("/v1/lectura/xml", content=b"").status_code == 422
    assert http.post("/v1/lectura/xml", content=b"<html>no</html>").status_code == 422
    assert http.post("/v1/lectura/xml", content=b"x" * (5 * 1024 * 1024 + 1)).status_code == 413


def test_utilidades(http):
    r = http.get("/v1/utilidades/validar/0900000001")
    assert (
        r.json()["valida"]
        and r.json()["clase"] == "cedula"
        and r.json()["tipo_identificacion_sugerido"] == "05"
    )
    assert not http.get("/v1/utilidades/validar/0900000002").json()["valida"]
    clave = "0610202601099234567800120051000000008571234567817"
    r = http.get(f"/v1/utilidades/clave-acceso/{clave}")
    assert r.json()["valida"] and r.json()["partes"]["ruc_emisor"] == "0992345678001"
    assert r.json()["partes"]["tipo_comprobante_nombre"] == "Factura"
    assert not http.get("/v1/utilidades/clave-acceso/123").json()["valida"]


def test_catalogos(http):
    nombres = http.get("/v1/catalogos").json()
    assert "iva" in nombres and "retenciones-renta" in nombres
    for nombre in nombres:
        r = http.get(f"/v1/catalogos/{nombre}")
        assert r.status_code == 200 and isinstance(r.json(), list) and r.json(), nombre
    iva = {t["codigo"]: t for t in http.get("/v1/catalogos/iva").json()}
    assert iva["4"]["porcentaje"] == "15"
    assert http.get("/v1/catalogos/tipos-comprobante").json()[0] == {
        "codigo": "01", "nombre": "Factura", "version_vigente": "2.1.0", "raiz_xml": "factura",
    }  # fmt: skip
    assert http.get("/v1/catalogos/nada").status_code == 404


def test_limite_por_ip(app, http, token):
    app.state.limitador.por_minuto = 2
    app.state.limitador.reiniciar()
    assert http.get("/v1/catalogos").status_code == 200
    assert http.get("/v1/catalogos").status_code == 200
    r = http.get("/v1/catalogos")
    assert r.status_code == 429 and r.headers["Retry-After"] == "60"
    # Autenticado se cuenta aparte (por cliente).
    assert http.get("/v1/catalogos", headers=token).status_code == 200


def test_consulta_ruc(app, http):
    import httpx

    from sri_docs_ec.consultas import ConsultaRUC

    def responder(peticion: httpx.Request) -> httpx.Response:
        ruc = peticion.url.params.get("ruc") or peticion.url.params.get("numeroRuc")
        if ruc != "1760000070001":
            return httpx.Response(204)
        if peticion.url.path.endswith("obtenerPorNumerosRuc"):
            return httpx.Response(
                200,
                json=[
                    {
                        "numeroRuc": ruc,
                        "razonSocial": "EJEMPLO EP",
                        "estadoContribuyenteRuc": "ACTIVO",
                        "regimen": "GENERAL",
                        "obligadoLlevarContabilidad": "SI",
                    }
                ],
            )
        return httpx.Response(
            200,
            json=[{"numeroEstablecimiento": "001", "matriz": "SI", "estado": "ABIERTO"}],
        )

    app.state.consulta_ruc = ConsultaRUC(
        cliente=httpx.Client(transport=httpx.MockTransport(responder))
    )
    r = http.get("/v1/utilidades/ruc/1760000070001")
    assert r.status_code == 200, r.text
    assert r.json()["razon_social"] == "EJEMPLO EP" and r.json()["activo"]
    assert r.json()["establecimientos"][0]["numero"] == "001"
    r = http.get("/v1/utilidades/ruc/1760000070001?establecimientos=false")
    assert r.json()["establecimientos"] == []
    assert http.get("/v1/utilidades/ruc/0992345678001").status_code == 404
    assert http.get("/v1/utilidades/ruc/0900000002").status_code == 422

    def caido(_peticion):
        raise httpx.ConnectError("sin red")

    app.state.consulta_ruc = ConsultaRUC(cliente=httpx.Client(transport=httpx.MockTransport(caido)))
    assert http.get("/v1/utilidades/ruc/1760000070001").status_code == 502
