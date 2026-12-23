"""Rotación de la clave maestra: recifra con una clave nueva todo lo que la base guarda cifrado.

Lo cifrado vive en tres sitios: el ``.p12`` de cada emisor con su clave, las contraseñas de
correo (``clave`` y ``api_key`` dentro de ``emisores.correo``) y los secretos de webhook.

Todo ocurre en la transacción de la sesión recibida y quien llama decide si la confirma: o se
rota todo o no se rota nada. Lo que ya está cifrado con la clave nueva se deja como está, así
que repetir la operación no hace daño.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from ..auth import Cifrador, ErrorCifrado
from ..db import Emisor, Webhook
from .emisores import CAMPOS_SECRETOS_CORREO
from .webhooks import PREFIJO_FERNET


@dataclass
class ResultadoRotacion:
    certificados: int = 0
    correos: int = 0
    webhooks: int = 0
    # Ya estaban cifrados con la clave nueva (la rotación se repitió).
    ya_rotados: int = 0
    # No abren con ninguna de las dos claves: se dejan como están.
    ilegibles: list[str] = field(default_factory=list)

    @property
    def recifrados(self) -> int:
        return self.certificados + self.correos + self.webhooks


def _recifrar(token: bytes, actual: Cifrador, nuevo: Cifrador) -> bytes | None:
    """El token cifrado con la clave nueva, o ``None`` si ya lo estaba.

    Lanza :class:`ErrorCifrado` si no abre con ninguna de las dos claves.
    """
    try:
        claro = actual.descifrar(token)
    except ErrorCifrado:
        nuevo.descifrar(token)
        return None
    return nuevo.cifrar(claro)


def _recifrar_texto(token: str, actual: Cifrador, nuevo: Cifrador) -> str | None:
    try:
        crudo = token.encode("ascii")
    except UnicodeEncodeError as e:
        raise ErrorCifrado("El valor guardado no es un token cifrado.") from e
    recifrado = _recifrar(crudo, actual, nuevo)
    return None if recifrado is None else recifrado.decode("ascii")


def _rotar_certificado(
    emisor: Emisor, actual: Cifrador, nuevo: Cifrador, r: ResultadoRotacion
) -> None:
    if emisor.p12 is None:
        return
    try:
        p12 = _recifrar(emisor.p12, actual, nuevo)
        clave = _recifrar_texto(emisor.p12_clave, actual, nuevo) if emisor.p12_clave else None
    except ErrorCifrado:
        r.ilegibles.append(f"certificado del emisor {emisor.ruc}")
        return
    if p12 is None and clave is None:
        r.ya_rotados += 1
        return
    if p12 is not None:
        emisor.p12 = p12
    if clave is not None:
        emisor.p12_clave = clave
    r.certificados += 1


def _rotar_correo(emisor: Emisor, actual: Cifrador, nuevo: Cifrador, r: ResultadoRotacion) -> None:
    secretos = [c for c in CAMPOS_SECRETOS_CORREO if (emisor.correo or {}).get(c)]
    if not secretos:
        return
    datos = dict(emisor.correo)
    cambiado = False
    try:
        for campo in secretos:
            recifrado = _recifrar_texto(datos[campo], actual, nuevo)
            if recifrado is not None:
                datos[campo] = recifrado
                cambiado = True
    except ErrorCifrado:
        r.ilegibles.append(f"contraseña de correo del emisor {emisor.ruc}")
        return
    if not cambiado:
        r.ya_rotados += 1
        return
    emisor.correo = datos  # un dict nuevo: SQLAlchemy no ve los cambios dentro de un JSON
    r.correos += 1


def _rotar_webhook(
    webhook: Webhook, actual: Cifrador, nuevo: Cifrador, r: ResultadoRotacion
) -> None:
    if webhook.secreto.startswith(PREFIJO_FERNET):
        try:
            recifrado = _recifrar_texto(webhook.secreto, actual, nuevo)
        except ErrorCifrado:
            r.ilegibles.append(f"secreto del webhook {webhook.id} ({webhook.url})")
            return
        if recifrado is None:
            r.ya_rotados += 1
            return
    else:  # registrado en claro antes de la migración 0002: se aprovecha para cifrarlo
        recifrado = nuevo.cifrar_texto(webhook.secreto)
    webhook.secreto = recifrado
    r.webhooks += 1


def rotar_clave_maestra(sesion: Session, actual: Cifrador, nuevo: Cifrador) -> ResultadoRotacion:
    """Recifra con ``nuevo`` lo que estaba cifrado con ``actual``. No confirma la transacción.

    Las filas se bloquean (``FOR UPDATE`` en PostgreSQL) hasta que quien llama confirme o
    deshaga, para que nadie guarde un certificado con la clave anterior a mitad de la rotación.
    """
    if not (actual.disponible and nuevo.disponible):
        raise ErrorCifrado("Para rotar hacen falta las dos claves maestras: la actual y la nueva.")
    r = ResultadoRotacion()
    emisores = select(Emisor).options(defer(Emisor.logo)).order_by(Emisor.id).with_for_update()
    for emisor in sesion.scalars(emisores):
        _rotar_certificado(emisor, actual, nuevo, r)
        _rotar_correo(emisor, actual, nuevo, r)
    # También los dados de baja: nada debe quedar cifrado con la clave que se retira.
    for webhook in sesion.scalars(select(Webhook).order_by(Webhook.id).with_for_update()):
        _rotar_webhook(webhook, actual, nuevo, r)
    sesion.flush()
    return r
