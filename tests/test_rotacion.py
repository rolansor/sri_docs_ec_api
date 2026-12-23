"""Rotación de la clave maestra: servicio (`rotar_clave_maestra`) y comando de consola."""

from __future__ import annotations

import pytest

from sri_docs_ec_api.auth import Cifrador, ErrorCifrado
from sri_docs_ec_api.cli import main
from sri_docs_ec_api.db import Cliente, Emisor, Webhook, crear_engine, fabrica_sesiones, preparar_bd
from sri_docs_ec_api.servicios.rotacion import rotar_clave_maestra
from sri_docs_ec_api.servicios.webhooks import verificar_firma

from .conftest import CLAVE_P12, CLIENT_ID, RUC


def test_rotar_y_seguir_emitiendo(
    app, http, token, emisor_registrado, factura_json, sri_autoriza, entregas_webhook, p12_prueba
):
    r = http.put(
        f"/v1/emisores/{RUC}/correo",
        json={
            "transporte": "smtp",
            "remitente": "yo@empresa.com",
            "host": "smtp.x.com",
            "usuario": "u",
            "clave": "clave-smtp",
        },
        headers=token,
    )
    assert r.status_code == 204, r.text
    r = http.post(
        "/v1/webhooks",
        json={"url": "https://cliente.example.com/hook", "secreto": "secreto-del-webhook"},
        headers=token,
    )
    assert r.status_code == 201, r.text
    with app.state.sesiones() as sesion:
        cliente = sesion.query(Cliente).filter_by(client_id=CLIENT_ID).one()
        # Dado de baja y registrado en claro, como los anteriores a la migración 0002.
        sesion.add(
            Webhook(
                cliente_id=cliente.id,
                url="https://viejo.example.com/hook",
                secreto="secreto-en-claro",
                activo=False,
            )
        )
        sesion.commit()

    actual = app.state.cifrador
    nuevo = Cifrador(Cifrador.generar_clave())
    with app.state.sesiones() as sesion:
        r = rotar_clave_maestra(sesion, actual, nuevo)
        sesion.commit()
    assert (r.certificados, r.correos, r.webhooks, r.ya_rotados, r.ilegibles) == (1, 1, 2, 0, [])

    with app.state.sesiones() as sesion:
        emisor = sesion.query(Emisor).one()
        assert nuevo.descifrar(emisor.p12) == p12_prueba.read_bytes()
        assert nuevo.descifrar_texto(emisor.p12_clave) == CLAVE_P12
        assert nuevo.descifrar_texto(emisor.correo["clave"]) == "clave-smtp"
        assert emisor.correo["host"] == "smtp.x.com" and emisor.correo["usuario"] == "u"
        secretos = {nuevo.descifrar_texto(w.secreto) for w in sesion.query(Webhook)}
        assert secretos == {"secreto-del-webhook", "secreto-en-claro"}
        for cifrado in (emisor.p12, emisor.p12_clave.encode(), emisor.correo["clave"].encode()):
            with pytest.raises(ErrorCifrado):
                actual.descifrar(cifrado)

    # La API arrancada con la clave nueva firma, emite y avisa al webhook con su secreto.
    app.state.cifrador = nuevo
    r = http.post("/v1/comprobantes", json=factura_json, headers=token)
    assert r.status_code == 201 and r.json()["estado"] == "AUTORIZADO", r.text
    _url, cuerpo, cabeceras = entregas_webhook[-1]
    assert verificar_firma("secreto-del-webhook", cuerpo, cabeceras["X-SriDocs-Firma"])

    # Repetir la rotación no cambia nada.
    with app.state.sesiones() as sesion:
        r = rotar_clave_maestra(sesion, actual, nuevo)
        sesion.commit()
    assert r.recifrados == 0 and r.ya_rotados == 4 and r.ilegibles == []


def test_rotar_exige_las_dos_claves(app, http):
    with app.state.sesiones() as sesion, pytest.raises(ErrorCifrado, match="dos claves"):
        rotar_clave_maestra(sesion, app.state.cifrador, Cifrador(None))


def test_comando_rotar_clave_maestra(tmp_path, monkeypatch, capsys):
    vieja, nueva, otra = (Cifrador.generar_clave() for _ in range(3))
    url = f"sqlite:///{(tmp_path / 'rotar.sqlite3').as_posix()}"
    monkeypatch.setenv("SRI_DOCS_EC_DATABASE_URL", url)
    monkeypatch.setenv("SRI_DOCS_EC_JWT_SECRET", "x" * 40)
    monkeypatch.setenv("SRI_DOCS_EC_MASTER_KEY", vieja)
    monkeypatch.delenv("SRI_DOCS_EC_MASTER_KEY_NUEVA", raising=False)
    rotar = ["--env", str(tmp_path / "no-existe.env"), "rotar-clave-maestra"]
    engine = crear_engine(url)

    # Rotar no migra por su cuenta: una base atrasada (aquí, vacía) se rechaza.
    assert main([*rotar, f"--nueva={nueva}"]) == 1
    assert "no está al día" in capsys.readouterr().err
    # Una clave que empieza con un guion (una de cada 64) se lee como clave, no como opción:
    # antes, separada con un espacio, argparse salía con SystemExit (2026-12-04).
    assert main([*rotar, "--nueva=-" + nueva[1:]]) == 1
    assert "no está al día" in capsys.readouterr().err

    preparar_bd(engine)
    sesiones = fabrica_sesiones(engine)
    con_vieja, con_otra = Cifrador(vieja), Cifrador(otra)
    with sesiones() as sesion:
        cliente = Cliente(client_id="cli_rotar", secreto_hash="x", nombre="Rotación")
        sesion.add(cliente)
        sesion.flush()
        sesion.add(
            Emisor(
                cliente_id=cliente.id,
                ruc=RUC,
                datos={},
                p12=con_vieja.cifrar(b"contenido-p12"),
                p12_clave=con_vieja.cifrar_texto("clave-p12"),
                correo={"transporte": "brevo", "api_key": con_vieja.cifrar_texto("llave-brevo")},
            )
        )
        # Cifrado con una clave que ya no se tiene: ni la actual ni la nueva lo abren.
        sesion.add(
            Emisor(
                cliente_id=cliente.id,
                ruc="1790012345001",
                datos={},
                p12=con_otra.cifrar(b"perdido"),
                p12_clave=con_otra.cifrar_texto("perdida"),
            )
        )
        sesion.commit()

    def emisor(ruc: str) -> Emisor:
        with sesiones() as sesion:
            return sesion.query(Emisor).filter_by(ruc=ruc).one()

    assert main(rotar) == 1
    assert "--nueva" in capsys.readouterr().err
    assert main([*rotar, f"--nueva={vieja}"]) == 1
    assert "igual a la actual" in capsys.readouterr().err
    assert main([*rotar, "--nueva=esto-no-es-una-clave"]) == 1
    assert "clave nueva no es una clave Fernet" in capsys.readouterr().err

    # Un valor ilegible detiene la rotación entera y dice cuál es.
    assert main([*rotar, f"--nueva={nueva}"]) == 1
    salida = capsys.readouterr()
    assert "certificado del emisor 1790012345001" in salida.err and RUC not in salida.err
    assert con_vieja.descifrar(emisor(RUC).p12) == b"contenido-p12"

    # --simular hace todo menos guardar.
    assert main([*rotar, f"--nueva={nueva}", "--simular", "--forzar"]) == 0
    assert "Simulación" in capsys.readouterr().out
    assert con_vieja.descifrar(emisor(RUC).p12) == b"contenido-p12"

    # --forzar rota el resto; la clave nueva también puede venir del entorno.
    monkeypatch.setenv("SRI_DOCS_EC_MASTER_KEY_NUEVA", nueva)
    assert main([*rotar, "--forzar"]) == 0
    salida = capsys.readouterr().out
    assert "certificados recifrados:          1" in salida
    assert "contraseñas de correo recifradas: 1" in salida
    assert "sin tocar (no se pudo descifrar): certificado del emisor 1790012345001" in salida
    assert nueva not in salida and vieja not in salida
    con_nueva = Cifrador(nueva)
    rotado = emisor(RUC)
    assert con_nueva.descifrar(rotado.p12) == b"contenido-p12"
    assert con_nueva.descifrar_texto(rotado.p12_clave) == "clave-p12"
    assert con_nueva.descifrar_texto(rotado.correo["api_key"]) == "llave-brevo"
    assert con_otra.descifrar(emisor("1790012345001").p12) == b"perdido"

    # Repetir con las mismas claves no vuelve a cifrar nada.
    assert main([*rotar, "--forzar"]) == 0
    salida = capsys.readouterr().out
    assert "certificados recifrados:          0" in salida
    assert "ya estaban con la clave nueva:    2" in salida

    monkeypatch.delenv("SRI_DOCS_EC_MASTER_KEY")
    assert main(rotar) == 1
    assert "no hay clave actual" in capsys.readouterr().err
