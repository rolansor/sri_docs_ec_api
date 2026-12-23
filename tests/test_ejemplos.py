"""Los comprobantes de ``ejemplos/comprobantes_api.json`` se emiten tal cual por la API.

Es también la prueba de la API con los seis tipos: las demás emiten sobre todo facturas.
"""

import datetime as dt
import json
from pathlib import Path

import pytest

EJEMPLOS = Path(__file__).parents[1] / "ejemplos" / "comprobantes_api.json"


def ejemplos() -> dict[str, dict]:
    texto = EJEMPLOS.read_text(encoding="utf-8")
    texto = texto.replace('"HOY"', json.dumps(dt.date.today().isoformat()))
    datos = json.loads(texto)
    datos.pop("_comentario", None)
    return datos


def test_hay_uno_por_tipo():
    assert sorted(ejemplos()) == ["01", "03", "04", "05", "06", "07"]


@pytest.mark.parametrize("tipo", sorted(ejemplos()))
def test_ejemplos_se_emiten(http, token, emisor_registrado, tipo):
    """Cada ejemplo pasa la validación y la firma (sin ir al SRI) y tiene su RIDE."""
    entrada = {
        "tipo": tipo,
        "emisor": emisor_registrado,
        "comprobante": ejemplos()[tipo],
        "esperar": False,
    }
    r = http.post("/v1/comprobantes", json=entrada, headers=token)
    assert r.status_code == 201, r.text
    cuerpo = r.json()
    assert cuerpo["tipo"] == tipo and cuerpo["estado"] == "FIRMADO" and cuerpo["clave_acceso"]
    enlace = f"/v1/comprobantes/{cuerpo['clave_acceso']}"
    assert http.get(f"{enlace}/pdf", headers=token).status_code == 200
    # Se vuelve a armar igual, con lo guardado y con el cuerpo otra vez.
    for otra_vez in ({}, {"comprobante": ejemplos()[tipo]}):
        r = http.post(f"{enlace}/reiniciar", json=otra_vez, headers=token)
        assert r.status_code == 200, r.text
        nuevo = {**r.json(), "actualizado": None, "proximo_intento": None}
        assert nuevo == {**cuerpo, "actualizado": None, "proximo_intento": None}
