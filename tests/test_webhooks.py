"""Webhooks: a dónde se conecta la API, y cómo entrega cada aviso."""

import contextlib
import datetime as dt
import http.client as http_client
import http.server as http_server
import socket
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from urllib.parse import urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from sri_docs_ec.correo import ErrorCorreo
from sri_docs_ec.sri import SRINoDisponible
from sri_docs_ec_api import redes, worker
from sri_docs_ec_api.db import Comprobante, EntregaWebhook, Webhook
from sri_docs_ec_api.main import crear_app
from sri_docs_ec_api.redes import comprobar_url_externa, enviar_http
from sri_docs_ec_api.servicios import webhooks as svc_webhooks
from sri_docs_ec_api.servicios.correo import transporte_desde
from sri_docs_ec_api.servicios.webhooks import MAX_INTENTOS, secreto_en_claro

from .conftest import autorizacion, respuesta_autorizacion, respuesta_recepcion


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/hook",
        "http://127.0.0.1/hook",
        "http://[::1]/hook",
        "http://10.0.0.5/hook",
        "http://192.168.1.10:8080/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://[::ffff:10.0.0.5]/hook",
        "http://[64:ff9b::a00:5]/hook",
        "http://[2002:a00:5::1]/hook",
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


def test_baja_de_webhook_sale_del_listado_y_conserva_entregas(http, token):
    wh = http.post("/v1/webhooks", json={"url": "https://cliente.example.com/hook"}, headers=token)
    id_webhook = wh.json()["id"]
    assert [w["id"] for w in http.get("/v1/webhooks", headers=token).json()] == [id_webhook]
    assert http.delete(f"/v1/webhooks/{id_webhook}", headers=token).status_code == 204
    assert http.get("/v1/webhooks", headers=token).json() == []
    assert http.get(f"/v1/webhooks/{id_webhook}/entregas", headers=token).status_code == 200
    assert http.delete("/v1/webhooks/999", headers=token).status_code == 404


def test_secreto_guardado_cifrado_y_firma_valida(app, http, token):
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
    wh = http.post("/v1/webhooks", json={"url": "https://cliente.example.com/hook"}, headers=token)
    sri([SRINoDisponible("Error de red SRI: ReadTimeout")])
    clave = http.post("/v1/comprobantes", json=factura_json, headers=token).json()["clave_acceso"]
    with app.state.sesiones() as sesion:
        sesion.query(Comprobante).one().proximo_intento = dt.datetime(2000, 1, 1)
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


# -- a dónde se conecta --------------------------------------------------------------------------


class _Servidor(http_server.BaseHTTPRequestHandler):
    """El servidor de un cliente: anota lo que recibe y contesta lo que diga ``codigo``."""

    codigo, espera = 200, 0.0
    recibido: list = []

    def do_POST(self):
        cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
        self.recibido.append((self.path, dict(self.headers), cuerpo))
        time.sleep(self.espera)
        self.send_response(self.codigo)
        self.send_header("Location", "http://10.0.0.1/")
        self.end_headers()

    def log_message(self, *_):
        pass


@pytest.fixture
def servidor(monkeypatch):
    monkeypatch.setattr(_Servidor, "recibido", [])
    with http_server.ThreadingHTTPServer(("127.0.0.1", 0), _Servidor) as s:
        threading.Thread(target=s.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{s.server_port}"
        s.shutdown()


@pytest.fixture
def servidor_tls(monkeypatch, tmp_path):
    """El mismo, con https y un certificado para ``localhost``. Con él, un contexto que lo conoce."""
    monkeypatch.setattr(_Servidor, "recibido", [])
    llave = ec.generate_private_key(ec.SECP256R1())
    nombre = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    hoy = dt.datetime.now(dt.UTC)
    certificado = (
        x509.CertificateBuilder()
        .subject_name(nombre)
        .issuer_name(nombre)
        .public_key(llave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(hoy - dt.timedelta(days=1))
        .not_valid_after(hoy + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(llave, hashes.SHA256())
    ).public_bytes(serialization.Encoding.PEM)
    privada = llave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    (tmp_path / "tls.pem").write_bytes(privada + certificado)
    del_servidor = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    del_servidor.load_cert_chain(tmp_path / "tls.pem")
    with http_server.ThreadingHTTPServer(("127.0.0.1", 0), _Servidor) as s:
        s.socket = del_servidor.wrap_socket(s.socket, server_side=True)
        s.handle_error = lambda *_: None  # el que no lo conoce le corta
        threading.Thread(target=s.serve_forever, daemon=True).start()
        yield (
            f"https://localhost:{s.server_port}",
            ssl.create_default_context(cadata=certificado.decode()),
        )
        s.shutdown()


def test_enviar_http_a_un_destino_interno_permitido(servidor, monkeypatch):
    permitidos = ("127.0.0.1",)
    codigo = enviar_http(f"{servidor}/hook?a=1", b'{"x": 1}', {"X-Prueba": "si"}, permitidos)
    [(ruta, cabeceras, cuerpo)] = _Servidor.recibido
    assert (codigo, ruta, cuerpo) == (200, "/hook?a=1", b'{"x": 1}')
    assert cabeceras["X-Prueba"] == "si" and cabeceras["Host"] == servidor.removeprefix("http://")
    # Una redirección se devuelve tal cual: seguirla podría llevar a la red interna.
    monkeypatch.setattr(_Servidor, "codigo", 302)
    assert enviar_http(servidor, b"{}", {}, permitidos) == 302
    assert len(_Servidor.recibido) == 2 and _Servidor.recibido[1][0] == "/"


def test_enviar_http_corta_al_que_no_contesta(servidor, monkeypatch):
    monkeypatch.setattr(_Servidor, "espera", 3.0)
    inicio = time.monotonic()
    with pytest.raises(OSError):
        enviar_http(servidor, b"{}", {}, ("127.0.0.1",), espera=0.2)
    assert time.monotonic() - inicio < 2


@pytest.fixture
def goteo():
    """``goteo(primero)``: el puerto de un servidor que contesta letra a letra y nunca termina.

    Cada letra llega a tiempo, así que la espera de cada paso no basta para pararlo.
    """
    with socket.create_server(("127.0.0.1", 0)) as s:

        def servir(primero: bytes) -> None:
            cliente, _ = s.accept()
            with cliente, contextlib.suppress(OSError):
                cliente.sendall(primero)
                for _ in range(100):
                    cliente.sendall(b"x")
                    time.sleep(0.05)

        def empezar(primero: bytes = b"") -> int:
            threading.Thread(target=servir, args=[primero], daemon=True).start()
            return s.getsockname()[1]

        yield empezar


# Lo segundo es el comienzo de un saludo cifrado de 16 KB: gotea antes de poder pedirle nada.
@pytest.mark.parametrize(
    ("esquema", "primero"), [("http", b""), ("https", b"\x16\x03\x03\x3f\xff")]
)
def test_enviar_http_corta_al_que_contesta_letra_a_letra(goteo, esquema, primero):
    url = f"{esquema}://127.0.0.1:{goteo(primero)}/"
    inicio = time.monotonic()
    with pytest.raises((OSError, http_client.HTTPException)):
        enviar_http(url, b"{}", {}, ("127.0.0.1",), 0.3)
    assert time.monotonic() - inicio < 2


@pytest.mark.parametrize(
    ("seguridad", "primero"), [("starttls", b"220-"), ("ssl", b"\x16\x03\x03\x3f\xff")]
)
def test_el_correo_corta_al_que_contesta_letra_a_letra(goteo, seguridad, primero):
    servidor = {"transporte": "smtp", "host": "127.0.0.1", "puerto": goteo(primero)}
    inicio = time.monotonic()
    with redes.conexion_con_tope(0.5, ("127.0.0.1",)) as conectar, pytest.raises(ErrorCorreo):
        transporte_desde({**servidor, "seguridad": seguridad}, conectar).enviar(EmailMessage())
    assert time.monotonic() - inicio < 2


def test_https_comprueba_el_certificado(servidor_tls, monkeypatch):
    url, contexto = servidor_tls
    permitidos = ("localhost", "127.0.0.1")
    # Lo firmó alguien que nadie conoce.
    with pytest.raises(ssl.SSLCertVerificationError):
        enviar_http(url, b"{}", {}, permitidos)
    # Con quien lo firmó entre los conocidos vale, pero solo para el nombre que dice.
    monkeypatch.setattr(ssl, "create_default_context", lambda: contexto)
    assert enviar_http(url, b"{}", {}, permitidos) == 200
    assert _Servidor.recibido[0][1]["Host"] == url.removeprefix("https://")
    with pytest.raises(ssl.SSLCertVerificationError):
        enviar_http(url.replace("localhost", "127.0.0.1"), b"{}", {}, permitidos)


def test_el_puerto_de_una_direccion_ipv6():
    for url, puerto in (("http://[2606:4700::1111]/x", 80), ("https://[2606:4700::1111]/x", 443)):
        conexion = redes._Conexion(urlsplit(url), 1.0, redes.conectar)
        assert (conexion.host, conexion.port) == ("2606:4700::1111", puerto)


@pytest.mark.parametrize("internas", [["10.0.0.1"], ["8.8.8.8", "127.0.0.1"], ["::ffff:10.0.0.1"]])
def test_un_nombre_publico_que_lleva_a_la_red_interna(monkeypatch, internas):
    """Basta una dirección interna entre las suyas: si no, bastaría con esperar a que le toque."""
    direcciones = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (d, 80)) for d in internas]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: direcciones)
    with pytest.raises(ValueError, match="interna"):
        enviar_http("https://cliente.example.com/hook", b"{}", {})


def test_url_con_caracteres_que_no_van_en_una_url(http, token):
    for url in ("https://x.example.com/a b", "https://x.example.com/ñ", "https://x.example.com:x/"):
        r = http.post("/v1/webhooks", json={"url": url}, headers=token)
        assert r.status_code == 422 and r.json()["detail"][0]["campo"] == "url", url


def test_destinos_internos_de_quien_opera_la_api(config, token):
    config.destinos_internos = ("erp",)
    with TestClient(crear_app(config, enviar_webhook=lambda *_: 200)) as http:
        for url, codigo in (("http://erp:9000/hook", 201), ("http://db:5432/", 422)):
            r = http.post("/v1/webhooks", json={"url": url}, headers=token)
            assert r.status_code == codigo, r.text


# -- cómo se entrega -----------------------------------------------------------------------------


@pytest.fixture
def con_avisos(app, http, token, emisor_registrado, factura_json, sri):
    """Webhooks registrados y comprobantes autorizados, con los avisos anotados y sin entregar."""

    def preparar(monkeypatch, urls: list[str], comprobantes: int = 1) -> list[int]:
        for url in urls:
            http.post("/v1/webhooks", json={"url": url}, headers=token)
        # El proceso muere justo después de guardar: nadie llega a entregarlos.
        monkeypatch.setattr(svc_webhooks, "entregar", lambda *_: None)
        for _ in range(comprobantes):
            sri(
                [
                    respuesta_recepcion("RECIBIDA"),
                    respuesta_autorizacion(autorizacion("AUTORIZADO")),
                ]
            )
            r = http.post("/v1/comprobantes", json=factura_json, headers=token)
            assert r.json()["estado"] == "AUTORIZADO"
        monkeypatch.undo()
        with app.state.sesiones() as sesion:
            return [e.id for e in sesion.query(EntregaWebhook).order_by(EntregaWebhook.id)]

    return preparar


def test_un_aviso_anotado_no_se_pierde(config, http, token, con_avisos, monkeypatch):
    con_avisos(monkeypatch, ["https://cliente.example.com/hook"])
    [entrega] = http.get("/v1/webhooks/1/entregas", headers=token).json()
    assert entrega["intentos"] == 0 and entrega["proximo_intento"] and not entrega["error"]
    recibidas: list = []
    worker.ejecutar(config, una_vez=True, enviar_webhook=lambda u, c, h: recibidas.append(h) or 204)
    [entrega] = http.get("/v1/webhooks/1/entregas", headers=token).json()
    assert [h["X-SriDocs-Intento"] for h in recibidas] == ["1"]
    assert entrega["estado_http"] == 204 and entrega["proximo_intento"] is None


def test_un_aviso_sale_una_vez_aunque_lo_tomen_varios(app, con_avisos, monkeypatch):
    ids = con_avisos(monkeypatch, ["https://cliente.example.com/hook"])
    recibidas: list = []

    def enviar(_url, _cuerpo, cabeceras):
        time.sleep(0.05)
        recibidas.append(cabeceras)
        return 200

    def entregar(_):
        svc_webhooks.entregar(app.state.sesiones, ids, app.state.cifrador, enviar)

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(entregar, range(5)))
    assert len(recibidas) == 1


def test_los_servidores_lentos_no_dejan_a_la_api_sin_hilos(app, con_avisos, monkeypatch):
    """Con todos los sitios ocupados no espera: el aviso queda para el worker."""
    ids = con_avisos(monkeypatch, ["https://cliente.example.com/hook"])
    sitios = threading.BoundedSemaphore(1)
    monkeypatch.setattr(svc_webhooks, "EN_LA_API", sitios)
    recibidas: list = []

    def entregar():
        svc_webhooks.entregar(
            app.state.sesiones, ids, app.state.cifrador, lambda *a: recibidas.append(a) or 200
        )

    with sitios:
        entregar()
    assert recibidas == []
    entregar()
    assert len(recibidas) == 1 and sitios.acquire(blocking=False)  # y deja libre su sitio


def test_solo_un_2xx_es_una_entrega(config, http, token, con_avisos, monkeypatch):
    con_avisos(monkeypatch, ["https://cliente.example.com/hook"])
    worker.ejecutar(config, una_vez=True, enviar_webhook=lambda *_: 302)
    [entrega] = http.get("/v1/webhooks/1/entregas", headers=token).json()
    assert entrega["error"] == "HTTP 302" and entrega["proximo_intento"]


def test_un_servidor_caido_no_retrasa_a_los_demas(app, con_avisos, monkeypatch):
    con_avisos(monkeypatch, ["https://caido.example.com/", "https://sano.example.com/"], 3)
    llamados: list[str] = []

    def enviar(url, _cuerpo, _cabeceras):
        llamados.append(url.split("//")[1].split(".")[0])
        if "caido" in url:
            raise TimeoutError("timed out")
        return 200

    with app.state.sesiones() as sesion:
        svc_webhooks.entregar_pendientes(sesion, app.state.cifrador, enviar)
    assert sorted(llamados) == ["caido", "sano", "sano", "sano"]


def test_dado_de_baja_no_recibe_lo_que_quedo(config, http, token, con_avisos, monkeypatch):
    con_avisos(monkeypatch, ["https://cliente.example.com/hook"])
    http.delete("/v1/webhooks/1", headers=token)
    recibidas: list = []
    worker.ejecutar(config, una_vez=True, enviar_webhook=lambda *a: recibidas.append(a) or 200)
    [entrega] = http.get("/v1/webhooks/1/entregas", headers=token).json()
    assert recibidas == [] and entrega["proximo_intento"] is None and "baja" in entrega["error"]
