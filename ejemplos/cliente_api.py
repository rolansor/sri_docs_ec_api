"""Consumir la API desde otro sistema: registrar emisor, subir .p12, emitir una factura y bajar el PDF.

Solo biblioteca estándar (``urllib``), para que sirva de referencia en cualquier lenguaje.

Uso::

    python ejemplos/cliente_api.py --url http://localhost:8000 --client-id cli_... --client-secret ... \
        --ruc 0992345678001 --razon-social "MI EMPRESA" --p12 firma.p12 --clave secreto
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

# La fecha de emisión es la de Ecuador (UTC-5 todo el año), aunque el equipo vaya en UTC.
ECUADOR = dt.timezone(dt.timedelta(hours=-5))


class ClienteAPI:
    def __init__(self, url: str, client_id: str, client_secret: str):
        self.url = url.rstrip("/")
        datos = urllib.parse.urlencode(
            {"client_id": client_id, "client_secret": client_secret}
        ).encode()
        self.token = self._json("POST", "/oauth/token", datos, "application/x-www-form-urlencoded")[
            "access_token"
        ]

    def _json(
        self,
        metodo: str,
        ruta: str,
        cuerpo: bytes | None = None,
        tipo: str | None = None,
        otras: dict[str, str] | None = None,
    ):
        cabeceras = {"Accept": "application/json", **(otras or {})}
        if tipo:
            cabeceras["Content-Type"] = tipo
        if getattr(self, "token", None):
            cabeceras["Authorization"] = f"Bearer {self.token}"
        peticion = urllib.request.Request(
            self.url + ruta, data=cuerpo, method=metodo, headers=cabeceras
        )
        try:
            with urllib.request.urlopen(peticion, timeout=120) as r:
                contenido = r.read()
                return json.loads(contenido) if contenido else None
        except urllib.error.HTTPError as e:
            raise SystemExit(
                f"{metodo} {ruta} -> {e.code}: {e.read().decode('utf-8', 'replace')}"
            ) from e

    def post(self, ruta: str, datos: dict):
        return self._json("POST", ruta, json.dumps(datos).encode(), "application/json")

    def get(self, ruta: str):
        return self._json("GET", ruta)

    def emitir(self, datos: dict, pedido: str, intentos: int = 3) -> dict:
        """Emite. Si se corta la conexión, repite con la misma llave: no sale otro comprobante."""
        cuerpo, llave = json.dumps(datos).encode(), {"Idempotency-Key": pedido}
        for intento in range(1, intentos + 1):
            try:
                return self._json("POST", "/v1/comprobantes", cuerpo, "application/json", llave)
            except OSError as e:  # sin conexión, o sin respuesta a tiempo
                if intento == intentos:
                    raise SystemExit(f"No hubo respuesta; repita con --pedido {pedido}: {e}") from e
                time.sleep(2**intento)

    def subir(
        self, ruta: str, archivo: Path, campos: dict[str, str], nombre_campo: str = "archivo"
    ):
        """PUT multipart (archivo + campos de formulario)."""
        limite = uuid.uuid4().hex
        partes = []
        for k, v in campos.items():
            partes.append(
                f'--{limite}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            )
        partes.append(
            f'--{limite}\r\nContent-Disposition: form-data; name="{nombre_campo}"; filename="{archivo.name}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode()
            + archivo.read_bytes()
            + b"\r\n"
        )
        partes.append(f"--{limite}--\r\n".encode())
        return self._json("PUT", ruta, b"".join(partes), f"multipart/form-data; boundary={limite}")

    def descargar(self, ruta: str, destino: Path) -> Path:
        peticion = urllib.request.Request(
            self.url + ruta, headers={"Authorization": f"Bearer {self.token}"}
        )
        with urllib.request.urlopen(peticion, timeout=60) as r:
            destino.write_bytes(r.read())
        return destino


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="http://localhost:8000")
    p.add_argument("--client-id", required=True)
    p.add_argument("--client-secret", required=True)
    p.add_argument("--ruc", required=True)
    p.add_argument("--razon-social", required=True)
    p.add_argument("--p12", type=Path, default=None)
    p.add_argument("--clave", default="")
    p.add_argument("--salida", type=Path, default=Path("salida"))
    p.add_argument(
        "--pedido", default=str(uuid.uuid4()), help="identifica la venta: una por cada una"
    )
    args = p.parse_args(argv)

    api = ClienteAPI(args.url, args.client_id, args.client_secret)
    emisor = api.post(
        "/v1/emisores",
        {"ruc": args.ruc, "razon_social": args.razon_social, "dir_matriz": "GUAYAQUIL - ECUADOR"},
    )
    print("Emisor:", emisor["ruc"], "ambiente", emisor["ambiente"])
    if args.p12:
        cert = api.subir(f"/v1/emisores/{args.ruc}/certificado", args.p12, {"clave": args.clave})
        print("Certificado:", cert["resumen"]["titular"], "vence", cert["resumen"]["valido_hasta"])

    comprobante = api.emitir(
        {
            "tipo": "01",
            "emisor": args.ruc,
            "comprobante": {
                "fecha_emision": dt.datetime.now(ECUADOR).date().isoformat(),
                "comprador": {
                    "tipo_identificacion": "07",
                    "identificacion": "9999999999999",
                    "razon_social": "CONSUMIDOR FINAL",
                },
                "detalles": [
                    {
                        "codigo_principal": "TEST",
                        "descripcion": "PRUEBA DE EMISION",
                        "cantidad": 1,
                        "precio_unitario": "1.00",
                        "impuestos": [{"codigo_porcentaje": "4", "base_imponible": "1.00"}],
                    }
                ],
            },
        },
        pedido=args.pedido,
    )
    print("Comprobante:", comprobante["numero"], comprobante["estado"])
    if comprobante["error"]:
        print("  ", comprobante["error"]["titulo"], "-", comprobante["error"]["detalle"])
    args.salida.mkdir(exist_ok=True)
    pdf = api.descargar(
        comprobante["enlaces"]["pdf"], args.salida / f"{comprobante['clave_acceso']}.pdf"
    )
    xml = api.descargar(
        comprobante["enlaces"]["xml"], args.salida / f"{comprobante['clave_acceso']}.xml"
    )
    print("Guardados:", pdf, xml)
    return 0 if comprobante["estado"] == "AUTORIZADO" else 1


if __name__ == "__main__":
    sys.exit(main())
