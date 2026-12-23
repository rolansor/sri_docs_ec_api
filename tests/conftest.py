"""Lo que comparten las pruebas: el candado de internet, un certificado inventado, la API con una
base temporal y el SRI simulado."""

from __future__ import annotations

import datetime as dt
import os
import socket
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from sqlalchemy import text

from sri_docs_ec.modelos import Autorizacion, DetalleFactura, Emisor, Factura, Persona
from sri_docs_ec_api.auth import Cifrador, hash_secreto
from sri_docs_ec_api.config import Config
from sri_docs_ec_api.db import Cliente
from sri_docs_ec_api.main import crear_app
from tests.sri_simulado import (
    ClienteFalso,
    autorizacion,
    mensaje,
    respuesta_autorizacion,
    respuesta_recepcion,
)

HACE_MUCHO = dt.datetime(2000, 1, 1)  # para lo programado: ya le toca
CLAVE_P12 = "clave-prueba"
CLIENT_ID = "cli_prueba"
CLIENT_SECRET = "secreto-de-prueba-muy-largo"
RUC = "0992345678001"


@pytest.fixture(autouse=True)
def sin_internet(monkeypatch):
    """Ninguna prueba sale a internet: la que olvidara simular el SRI le enviaría un comprobante de
    verdad. Solo se llega a este equipo y al PostgreSQL de ``SRI_DOCS_EC_TEST_DATABASE_URL``."""
    intentos: list[str] = []
    conectar = socket.socket.connect

    def solo_a_este_equipo(self, direccion):
        if isinstance(direccion, tuple) and direccion[0] not in ("127.0.0.1", "::1", "localhost"):
            intentos.append(direccion[0])
            raise RuntimeError(f"Una prueba quiso salir a internet: {direccion[0]}")
        return conectar(self, direccion)

    monkeypatch.setattr(socket.socket, "connect", solo_a_este_equipo)
    yield intentos
    assert not intentos, (
        "Esta prueba quiso salir a internet: simule el SRI (tests/sri_simulado.py)."
    )


@pytest.fixture(scope="session")
def p12_prueba(tmp_path_factory) -> Path:
    """Un certificado RSA autofirmado, inventado para las pruebas."""
    return _p12(tmp_path_factory, dias=364)


@pytest.fixture(scope="session")
def p12_vencido(tmp_path_factory) -> Path:
    """Otro, que venció ayer."""
    return _p12(tmp_path_factory, dias=-1)


def _p12(tmp_path_factory, dias: int) -> Path:
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nombre = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "EC"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ENTIDAD DE PRUEBA"),
            x509.NameAttribute(NameOID.COMMON_NAME, "CERTIFICADO DE PRUEBA"),
        ]
    )
    fin = dt.datetime.now(dt.UTC) + dt.timedelta(days=dias)
    certificado = (
        x509.CertificateBuilder()
        .subject_name(nombre)
        .issuer_name(nombre)
        .public_key(llave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(fin - dt.timedelta(days=365))
        .not_valid_after(fin)
        .sign(llave, hashes.SHA256())
    )
    ruta = tmp_path_factory.mktemp("firma") / "prueba.p12"
    cifrado = serialization.BestAvailableEncryption(CLAVE_P12.encode())
    ruta.write_bytes(
        pkcs12.serialize_key_and_certificates(b"prueba", llave, certificado, None, cifrado)
    )
    return ruta


@pytest.fixture
def factura() -> Factura:
    """Una factura ajena, como la que se sube a ``/v1/lectura``."""
    return Factura(
        emisor=Emisor(ruc=RUC, razon_social="EMPRESA DE PRUEBA S.A.", dir_matriz="GUAYAQUIL"),
        establecimiento="001",
        punto_emision="001",
        secuencial=1,
        fecha_emision=dt.date(2026, 10, 17),
        comprador=Persona(
            tipo_identificacion="05", identificacion="0900000001", razon_social="JUAN PEREZ"
        ),
        detalles=[
            DetalleFactura.simple("PRODUCTO DE PRUEBA", 2, "10.50", "4", codigo_principal="P1"),
            DetalleFactura.simple("SERVICIO EXENTO", 1, "100", "0", codigo_principal="S1"),
        ],
    )


@pytest.fixture
def autorizacion_de():
    """La autorización del SRI para un comprobante."""

    def crear(comprobante, comprobante_xml: str | None = None) -> Autorizacion:
        if not comprobante.clave_acceso:
            comprobante.generar_clave_acceso()
        return Autorizacion(
            estado="AUTORIZADO",
            clave_acceso=comprobante.clave_acceso,
            numero_autorizacion=comprobante.clave_acceso,
            fecha_autorizacion=dt.datetime(2026, 10, 17, 10, 15, 22),
            ambiente="1",
            comprobante_xml=comprobante_xml,
        )

    return crear


def url_base_datos(tmp_path) -> str:
    """PostgreSQL real si ``SRI_DOCS_EC_TEST_DATABASE_URL`` está definida (CI, local); si no, SQLite."""
    url = os.environ.get("SRI_DOCS_EC_TEST_DATABASE_URL")
    if url:
        from sri_docs_ec_api.db import Base, crear_engine

        engine = crear_engine(url)
        with engine.begin() as conexion:
            Base.metadata.drop_all(conexion)
            conexion.execute(text("DROP TABLE IF EXISTS alembic_version"))
        engine.dispose()
        return url
    return f"sqlite:///{(tmp_path / 'api.sqlite3').as_posix()}"


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(
        database_url=url_base_datos(tmp_path),
        master_key=Cifrador.generar_clave(),
        jwt_secret="jwt-secreto-de-prueba-con-mas-de-32-bytes",
        intervalo_autorizacion=0,
        reintentos_autorizacion=2,
        limite_publico_por_minuto=1000,
        limite_fallos_por_minuto=1000,
        worker_intervalo=0,
    )


@pytest.fixture
def entregas_webhook() -> list:
    return []


@pytest.fixture
def app(config, entregas_webhook):
    def enviar(url, cuerpo, cabeceras):
        entregas_webhook.append((url, cuerpo, cabeceras))
        return 200

    return crear_app(config, enviar_webhook=enviar)


@pytest.fixture
def http(app):
    with TestClient(app) as cliente:
        yield cliente


@pytest.fixture
def cambiar(app):
    """``cambiar(Fila, campo=valor)``: pone ese valor en todas las filas de esa tabla."""

    def cambiar(modelo, **valores) -> None:
        with app.state.sesiones() as sesion:
            for fila in sesion.query(modelo):
                for campo, valor in valores.items():
                    setattr(fila, campo, valor)
            sesion.commit()

    return cambiar


@pytest.fixture
def cliente_api(app, http):
    """Cliente con todos los scopes (y otro solo con 'consultar')."""
    with app.state.sesiones() as sesion:
        sesion.add(
            Cliente(
                client_id=CLIENT_ID,
                secreto_hash=hash_secreto(CLIENT_SECRET),
                nombre="Integración de prueba",
                scopes="admin emitir consultar",
            )
        )
        sesion.add(
            Cliente(
                client_id="cli_lector",
                secreto_hash=hash_secreto("secreto-lector"),
                nombre="Solo lectura",
                scopes="consultar",
            )
        )
        sesion.commit()
    return {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}


@pytest.fixture
def token(http, cliente_api) -> dict[str, str]:
    r = http.post("/oauth/token", data=cliente_api)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def token_lector(http, cliente_api) -> dict[str, str]:
    r = http.post(
        "/oauth/token", data={"client_id": "cli_lector", "client_secret": "secreto-lector"}
    )
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def datos_emisor() -> dict:
    return {
        "ruc": RUC,
        "razon_social": "EMPRESA DE PRUEBA S.A.",
        "nombre_comercial": "EMPRESA PRUEBA",
        "dir_matriz": "GUAYAQUIL - ECUADOR",
        "obligado_contabilidad": True,
        "ambiente": "pruebas",
    }


@pytest.fixture
def emisor_registrado(http, token, datos_emisor, p12_prueba) -> str:
    """Emisor creado y con certificado cargado. Devuelve el RUC."""
    r = http.post("/v1/emisores", json=datos_emisor, headers=token)
    assert r.status_code == 201, r.text
    with open(p12_prueba, "rb") as f:
        r = http.put(
            f"/v1/emisores/{RUC}/certificado",
            files={"archivo": ("firma.p12", f, "application/x-pkcs12")},
            data={"clave": CLAVE_P12},
            headers=token,
        )
    assert r.status_code == 200, r.text
    return RUC


@pytest.fixture
def factura_json() -> dict:
    return {
        "tipo": "01",
        "emisor": RUC,
        "comprobante": {
            "establecimiento": "001",
            "punto_emision": "001",
            "fecha_emision": "2026-10-17",
            "comprador": {
                "tipo_identificacion": "05",
                "identificacion": "0900000001",
                "razon_social": "JUAN PEREZ",
                "email": "juan@example.com",
            },
            "detalles": [
                {
                    "codigo_principal": "P001",
                    "descripcion": "PRODUCTO DE PRUEBA",
                    "cantidad": 2,
                    "precio_unitario": "10.50",
                    "impuestos": [{"codigo_porcentaje": "4", "base_imponible": "21.00"}],
                }
            ],
        },
    }


@pytest.fixture
def sri(monkeypatch):
    """Instala respuestas SOAP simuladas: ``sri([recepcion, autorizacion, ...])``."""

    def instalar(respuestas):
        falso = ClienteFalso(respuestas)
        monkeypatch.setattr("sri_docs_ec.sri.recepcion.cliente_soap", lambda *a, **k: falso)
        monkeypatch.setattr("sri_docs_ec.sri.autorizacion.cliente_soap", lambda *a, **k: falso)
        return falso

    return instalar


@pytest.fixture
def sri_autoriza(sri):
    return sri(
        [
            respuesta_recepcion("RECIBIDA"),
            respuesta_autorizacion(
                autorizacion("AUTORIZADO", comprobante="<factura id='comprobante'/>")
            ),
        ]
    )


__all__ = ["autorizacion", "mensaje", "respuesta_autorizacion", "respuesta_recepcion"]
