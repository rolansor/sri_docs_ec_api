"""Secretos de cliente (hash PBKDF2) y cifrado de .p12 y contraseñas (Fernet)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken

ITERACIONES = 390_000


def generar_secreto(longitud: int = 32) -> str:
    return secrets.token_urlsafe(longitud)


def generar_client_id() -> str:
    return "cli_" + secrets.token_hex(8)


def hash_secreto(secreto: str, sal: bytes | None = None) -> str:
    sal = sal or secrets.token_bytes(16)
    derivado = hashlib.pbkdf2_hmac("sha256", secreto.encode("utf-8"), sal, ITERACIONES)
    return "pbkdf2_sha256${}${}${}".format(
        ITERACIONES,
        base64.b64encode(sal).decode("ascii"),
        base64.b64encode(derivado).decode("ascii"),
    )


def verificar_secreto(secreto: str, almacenado: str) -> bool:
    try:
        _algoritmo, iteraciones, sal_b64, hash_b64 = almacenado.split("$")
        sal = base64.b64decode(sal_b64)
        esperado = base64.b64decode(hash_b64)
    except (ValueError, TypeError):
        return False
    derivado = hashlib.pbkdf2_hmac("sha256", secreto.encode("utf-8"), sal, int(iteraciones))
    return hmac.compare_digest(derivado, esperado)


class ErrorCifrado(RuntimeError):
    pass


class Cifrador:
    """Fernet con la clave maestra. Sin clave, cifrar y descifrar lanzan :class:`ErrorCifrado`."""

    def __init__(self, master_key: str | None):
        self._fernet = Fernet(master_key.encode("ascii")) if master_key else None

    @property
    def disponible(self) -> bool:
        return self._fernet is not None

    def _exigir(self) -> Fernet:
        if self._fernet is None:
            raise ErrorCifrado(
                "No hay clave maestra (SRI_DOCS_EC_MASTER_KEY): no se pueden guardar secretos."
            )
        return self._fernet

    def cifrar(self, datos: bytes) -> bytes:
        return self._exigir().encrypt(datos)

    def descifrar(self, datos: bytes) -> bytes:
        try:
            return self._exigir().decrypt(datos)
        except InvalidToken as e:
            raise ErrorCifrado("La clave maestra no corresponde a los datos guardados.") from e

    def cifrar_texto(self, texto: str) -> str:
        return self.cifrar(texto.encode("utf-8")).decode("ascii")

    def descifrar_texto(self, texto: str) -> str:
        return self.descifrar(texto.encode("ascii")).decode("utf-8")

    @staticmethod
    def generar_clave() -> str:
        return Fernet.generate_key().decode("ascii")
