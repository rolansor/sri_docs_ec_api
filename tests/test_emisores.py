"""Emisores: datos, certificado cifrado, logo, correo y secuenciales."""

import pytest

from sri_docs_ec_api.db import Emisor

from .conftest import CLAVE_P12, RUC


def test_crear_listar_actualizar(http, token, datos_emisor):
    r = http.post("/v1/emisores", json=datos_emisor, headers=token)
    assert r.status_code == 201, r.text
    cuerpo = r.json()
    assert cuerpo["ruc"] == RUC and cuerpo["ambiente"] == "pruebas"
    assert cuerpo["certificado"] == {"cargado": False, "resumen": None}
    assert cuerpo["datos"]["razon_social"] == "EMPRESA DE PRUEBA S.A."

    datos_emisor["razon_social"] = "NUEVO NOMBRE S.A."
    datos_emisor["ambiente"] = "produccion"
    r = http.post("/v1/emisores", json=datos_emisor, headers=token)
    assert (
        r.json()["datos"]["razon_social"] == "NUEVO NOMBRE S.A."
        and r.json()["ambiente"] == "produccion"
    )
    assert len(http.get("/v1/emisores", headers=token).json()) == 1
    assert http.get(f"/v1/emisores/{RUC}", headers=token).json()["ruc"] == RUC
    assert http.get("/v1/emisores/0000000000001", headers=token).status_code == 404


def test_emisor_invalido(http, token, datos_emisor):
    datos_emisor["ruc"] = "123"
    assert http.post("/v1/emisores", json=datos_emisor, headers=token).status_code == 422


def test_certificado(app, http, token, datos_emisor, p12_prueba):
    http.post("/v1/emisores", json=datos_emisor, headers=token)
    with open(p12_prueba, "rb") as f:
        r = http.put(
            f"/v1/emisores/{RUC}/certificado",
            files={"archivo": ("firma.p12", f, "application/octet-stream")},
            data={"clave": "clave-incorrecta"},
            headers=token,
        )
    assert r.status_code == 400 and "certificado" in r.json()["detail"].lower()

    with open(p12_prueba, "rb") as f:
        r = http.put(
            f"/v1/emisores/{RUC}/certificado",
            files={"archivo": ("firma.p12", f, "application/octet-stream")},
            data={"clave": CLAVE_P12},
            headers=token,
        )
    assert r.status_code == 200, r.text
    resumen = r.json()["resumen"]
    assert r.json()["cargado"] and resumen["vigente"] and "ENTIDAD DE PRUEBA" in resumen["emisor"]
    assert http.get(f"/v1/emisores/{RUC}/certificado", headers=token).json()["cargado"]

    # En la base de datos el .p12 y la clave están cifrados.
    with app.state.sesiones() as sesion:
        fila = sesion.query(Emisor).one()
        assert fila.p12 != p12_prueba.read_bytes() and fila.p12.startswith(b"gAAAA")
        assert CLAVE_P12 not in (fila.p12_clave or "")


def test_certificado_vencido(
    app, http, token, emisor_registrado, factura_json, p12_vencido, cambiar
):
    with open(p12_vencido, "rb") as f:
        r = http.put(
            f"/v1/emisores/{RUC}/certificado",
            files={"archivo": ("firma.p12", f)},
            data={"clave": CLAVE_P12},
            headers=token,
        )
    assert r.status_code == 422 and "no sirve hoy" in r.json()["detail"]

    # El que se subió vigente vence solo: al emitir se dice, y no se gasta el número.
    cambiar(
        Emisor,
        p12=app.state.cifrador.cifrar(p12_vencido.read_bytes()),
        certificado={
            "titular": "X",
            "valido_desde": "2025-01-01T00:00:00+00:00",
            "valido_hasta": "2026-01-01T00:00:00+00:00",
            "vigente": True,
            "dias_para_vencer": 200,
        },
    )
    r = http.post("/v1/comprobantes", json=factura_json, headers=token)
    assert r.status_code == 409 and "no está vigente" in r.json()["detail"]
    assert http.get(f"/v1/emisores/{RUC}/secuenciales", headers=token).json() == []
    # La vigencia es la de hoy, no la del día en que se subió.
    for resumen in (
        http.get(f"/v1/emisores/{RUC}/certificado", headers=token).json()["resumen"],
        http.get(f"/v1/emisores/{RUC}", headers=token).json()["certificado"]["resumen"],
    ):
        assert resumen["vigente"] is False and resumen["dias_para_vencer"] < 0


def test_pruebas_y_produccion_llevan_cada_una_su_numeracion(
    http, token, emisor_registrado, factura_json, datos_emisor
):
    def emitir() -> str:
        r = http.post("/v1/comprobantes", json={**factura_json, "esperar": False}, headers=token)
        assert r.status_code == 201, r.text
        return r.json()["numero"][-1], r.json()["ambiente"]

    assert [emitir(), emitir()] == [("1", "pruebas"), ("2", "pruebas")]
    http.post("/v1/emisores", json={**datos_emisor, "ambiente": "produccion"}, headers=token)
    assert emitir() == ("1", "produccion")
    contadores = http.get(f"/v1/emisores/{RUC}/secuenciales", headers=token).json()
    assert [(c["ambiente"], c["ultimo"]) for c in contadores] == [("pruebas", 2), ("produccion", 1)]
    lista = http.get("/v1/comprobantes", headers=token, params={"ambiente": "pruebas"}).json()
    assert lista["total"] == 2


@pytest.mark.parametrize(
    "cambio, dice",
    [
        ({"host": "localhost"}, "red interna"),
        ({"host": "10.0.0.5"}, "red interna"),
        ({"puerto": 0}, "greater than"),
        ({"plantilla_asunto": "{numero} de {nadie}"}, "nadie"),
        ({"plantilla_cuerpo": "Total {total"}, "llave"),
    ],
)
def test_el_correo_se_revisa_al_guardarlo(http, token, emisor_registrado, cambio, dice):
    bueno = {"transporte": "smtp", "remitente": "yo@empresa.com", "host": "smtp.x.com"}
    r = http.put(f"/v1/emisores/{RUC}/correo", json={**bueno, **cambio}, headers=token)
    assert r.status_code == 422 and dice in r.text


def test_sin_clave_maestra(config, token, datos_emisor, p12_prueba):
    from fastapi.testclient import TestClient

    from sri_docs_ec_api.main import crear_app

    config.master_key = None
    app = crear_app(config)
    with TestClient(app) as http:
        from sri_docs_ec_api.auth import hash_secreto
        from sri_docs_ec_api.db import Cliente

        with app.state.sesiones() as sesion:
            sesion.add(
                Cliente(client_id="c", secreto_hash=hash_secreto("s"), nombre="x", scopes="admin")
            )
            sesion.commit()
        cab = {"X-API-Key": "c.s"}
        http.post("/v1/emisores", json=datos_emisor, headers=cab)
        with open(p12_prueba, "rb") as f:
            r = http.put(
                f"/v1/emisores/{RUC}/certificado",
                files={"archivo": ("firma.p12", f)},
                data={"clave": CLAVE_P12},
                headers=cab,
            )
        assert r.status_code == 503 and "MASTER_KEY" in r.json()["detail"]


def test_logo_y_correo(http, token, emisor_registrado):
    r = http.put(
        f"/v1/emisores/{RUC}/logo", files={"archivo": ("logo.png", b"\x89PNG...")}, headers=token
    )
    assert r.status_code == 204
    assert http.get(f"/v1/emisores/{RUC}", headers=token).json()["logo"] is True
    assert http.delete(f"/v1/emisores/{RUC}/logo", headers=token).status_code == 204
    assert http.get(f"/v1/emisores/{RUC}", headers=token).json()["logo"] is False
    grande = b"x" * (2 * 1024 * 1024 + 1)
    assert (
        http.put(
            f"/v1/emisores/{RUC}/logo", files={"archivo": ("l.png", grande)}, headers=token
        ).status_code
        == 413
    )

    r = http.put(
        f"/v1/emisores/{RUC}/correo",
        json={"transporte": "smtp", "remitente": "yo@empresa.com"},
        headers=token,
    )
    assert r.status_code == 422 and "host" in r.json()["detail"]
    r = http.put(
        f"/v1/emisores/{RUC}/correo",
        json={
            "transporte": "smtp",
            "remitente": "yo@empresa.com",
            "host": "smtp.x.com",
            "usuario": "u",
            "clave": "p",
        },
        headers=token,
    )
    assert r.status_code == 204
    assert http.get(f"/v1/emisores/{RUC}", headers=token).json()["correo_configurado"] is True
    assert http.get(f"/v1/emisores/{RUC}/secuenciales", headers=token).json() == []


def test_actualizar_sin_ambiente_lo_conserva(http, token, datos_emisor):
    datos_emisor["ambiente"] = "produccion"
    r = http.post("/v1/emisores", json=datos_emisor, headers=token)
    assert r.json()["ambiente"] == "produccion"
    datos_emisor.pop("ambiente")
    datos_emisor["razon_social"] = "OTRO NOMBRE S.A."
    r = http.post("/v1/emisores", json=datos_emisor, headers=token)
    assert r.json()["ambiente"] == "produccion"
    assert r.json()["datos"]["razon_social"] == "OTRO NOMBRE S.A."


def test_subidas_demasiado_grandes(http, token, datos_emisor):
    http.post("/v1/emisores", json=datos_emisor, headers=token)
    grande = b"x" * (256 * 1024 + 1)
    r = http.put(
        f"/v1/emisores/{RUC}/certificado",
        files={"archivo": ("firma.p12", grande, "application/octet-stream")},
        data={"clave": "x"},
        headers=token,
    )
    assert r.status_code == 413 and "256 KB" in r.json()["detail"]
    logo = b"x" * (2 * 1024 * 1024 + 1)
    r = http.put(
        f"/v1/emisores/{RUC}/logo",
        files={"archivo": ("logo.png", logo, "image/png")},
        headers=token,
    )
    assert r.status_code == 413 and "2 MB" in r.json()["detail"]


def test_un_ruc_pertenece_a_un_solo_cliente(app, http, token, datos_emisor):
    from sri_docs_ec_api.auth import hash_secreto
    from sri_docs_ec_api.db import Cliente

    assert http.post("/v1/emisores", json=datos_emisor, headers=token).status_code == 201
    with app.state.sesiones() as sesion:
        sesion.add(
            Cliente(
                client_id="cli_otro",
                secreto_hash=hash_secreto("secreto-del-otro-cliente"),
                nombre="Otro integrador",
                scopes="admin emitir consultar",
            )
        )
        sesion.commit()
    otro = http.post(
        "/oauth/token", data={"client_id": "cli_otro", "client_secret": "secreto-del-otro-cliente"}
    ).json()
    cabeceras = {"Authorization": f"Bearer {otro['access_token']}"}
    r = http.post("/v1/emisores", json=datos_emisor, headers=cabeceras)
    assert r.status_code == 409 and "otro cliente" in r.json()["detail"]
    # El dueño sí puede seguir actualizándolo.
    assert http.post("/v1/emisores", json=datos_emisor, headers=token).status_code == 201
