"""Emisores: datos tributarios, certificado cifrado, logo y configuración de correo."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from sri_docs_ec.catalogos import Ambiente
from sri_docs_ec.firma import CertificadoP12, ErrorFirma, Firmador
from sri_docs_ec.modelos import Emisor as EmisorModelo
from sri_docs_ec.modelos.base import CONTEXTO_LECTURA

from ..auth import Cifrador, ErrorCifrado
from ..db import Emisor as EmisorFila
from ..db import Secuencial
from ..esquemas import CorreoEntrada, EmisorEntrada, a_json
from .errores import ErrorServicio

CAMPOS_SECRETOS_CORREO = ("clave", "api_key")


def obtener_emisor(sesion: Session, cliente_id: int, ruc: str) -> EmisorFila:
    fila = sesion.scalar(
        select(EmisorFila).where(EmisorFila.cliente_id == cliente_id, EmisorFila.ruc == ruc)
    )
    if fila is None:
        raise ErrorServicio(404, f"No existe el emisor {ruc} para este cliente.")
    return fila


def crear_o_actualizar_emisor(
    sesion: Session, cliente_id: int, entrada: EmisorEntrada, ambiente_defecto: str
) -> tuple[EmisorFila, bool]:
    """Devuelve ``(fila, creado)``. El RUC identifica al emisor dentro del cliente."""
    fila = sesion.scalar(
        select(EmisorFila).where(EmisorFila.cliente_id == cliente_id, EmisorFila.ruc == entrada.ruc)
    )
    creado = fila is None
    if fila is None:
        ajeno = sesion.scalar(select(EmisorFila).where(EmisorFila.ruc == entrada.ruc))
        if ajeno is not None:
            raise ErrorServicio(
                409,
                f"El RUC {entrada.ruc} ya está registrado por otro cliente de esta API; "
                "un RUC solo puede emitir desde un cliente (los secuenciales chocarían).",
            )
        fila = EmisorFila(cliente_id=cliente_id, ruc=entrada.ruc, datos={})
        sesion.add(fila)
    fila.datos = entrada.datos_emisor()
    # El ambiente solo cambia si se manda; al actualizar sin él se conserva el que tenía
    # (antes volvía al de defecto y un emisor en producción pasaba a pruebas sin aviso).
    if creado or entrada.ambiente is not None:
        fila.ambiente = Ambiente.desde_texto(entrada.ambiente or ambiente_defecto).value
    sesion.commit()
    sesion.refresh(fila)
    return fila, creado


def modelo_emisor(fila: EmisorFila) -> EmisorModelo:
    return EmisorModelo.model_validate(fila.datos, context=CONTEXTO_LECTURA)


def cargar_certificado(
    sesion: Session, fila: EmisorFila, p12: bytes, clave: str, cifrador: Cifrador
) -> dict:
    """Comprueba que el .p12 abre con la clave, lo guarda cifrado y devuelve el resumen."""
    if not cifrador.disponible:
        raise ErrorServicio(
            503,
            "El servidor no tiene clave maestra (SRI_DOCS_EC_MASTER_KEY); no puede guardar certificados.",
        )
    if not p12:
        raise ErrorServicio(422, "El archivo .p12 está vacío.")
    try:
        certificado = CertificadoP12(p12, clave)
    except (ErrorFirma, ValueError) as e:
        raise ErrorServicio(400, f"No se pudo abrir el certificado: {e}") from e
    resumen = a_json(certificado.resumen())
    fila.p12 = cifrador.cifrar(p12)
    fila.p12_clave = cifrador.cifrar_texto(clave)
    fila.certificado = resumen
    sesion.commit()
    Firmador.limpiar_cache()
    return resumen


def firmador_de(fila: EmisorFila, cifrador: Cifrador) -> Firmador:
    if not fila.tiene_certificado:
        raise ErrorServicio(409, f"El emisor {fila.ruc} no tiene certificado cargado.")
    try:
        p12 = cifrador.descifrar(fila.p12)
        clave = cifrador.descifrar_texto(fila.p12_clave or "")
    except ErrorCifrado as e:
        raise ErrorServicio(503, str(e)) from e
    try:
        return Firmador(p12, clave)
    except (ErrorFirma, ValueError) as e:
        raise ErrorServicio(500, f"El certificado guardado no se puede abrir: {e}") from e


def guardar_logo(sesion: Session, fila: EmisorFila, logo: bytes | None) -> None:
    fila.logo = logo or None
    sesion.commit()


def guardar_correo(
    sesion: Session, fila: EmisorFila, entrada: CorreoEntrada, cifrador: Cifrador
) -> None:
    datos = entrada.model_dump(mode="json")
    if entrada.transporte == "smtp" and not entrada.host:
        raise ErrorServicio(422, "El transporte smtp necesita 'host'.")
    if entrada.transporte == "brevo" and not entrada.api_key:
        raise ErrorServicio(422, "El transporte brevo necesita 'api_key'.")
    for campo in CAMPOS_SECRETOS_CORREO:
        if datos.get(campo):
            if not cifrador.disponible:
                raise ErrorServicio(
                    503, "Sin clave maestra no se pueden guardar contraseñas de correo."
                )
            datos[campo] = cifrador.cifrar_texto(datos[campo])
    fila.correo = datos
    sesion.commit()


def config_correo(fila: EmisorFila, cifrador: Cifrador) -> dict:
    if not fila.correo:
        raise ErrorServicio(409, f"El emisor {fila.ruc} no tiene correo configurado.")
    datos = dict(fila.correo)
    try:
        for campo in CAMPOS_SECRETOS_CORREO:
            if datos.get(campo):
                datos[campo] = cifrador.descifrar_texto(datos[campo])
    except ErrorCifrado as e:  # clave maestra ausente o rotada
        raise ErrorServicio(503, str(e)) from e
    return datos


def siguiente_secuencial(
    sesion: Session,
    emisor_id: int,
    tipo: str,
    establecimiento: str,
    punto_emision: str,
    propuesto: int | None = None,
) -> int:
    """Reserva el siguiente secuencial (o registra ``propuesto``) bloqueando la fila.

    La fila del contador se crea con ``INSERT ... ON CONFLICT DO NOTHING`` y
    luego se lee con ``FOR UPDATE``: dos peticiones simultáneas del mismo punto
    de emisión se serializan en PostgreSQL y nunca obtienen el mismo número.
    """
    llave = dict(
        emisor_id=emisor_id, tipo=tipo, establecimiento=establecimiento, punto_emision=punto_emision
    )
    dialecto = sesion.get_bind().dialect.name
    if dialecto == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    sesion.execute(insert(Secuencial).values(ultimo=0, **llave).on_conflict_do_nothing())
    fila = sesion.scalar(select(Secuencial).filter_by(**llave).with_for_update())
    if fila is None:  # imposible tras el INSERT; mejor un error claro que un AttributeError
        raise ErrorServicio(500, "No se pudo reservar el secuencial.")
    if propuesto is not None:
        fila.ultimo = max(fila.ultimo, propuesto)
        return propuesto
    fila.ultimo += 1
    return fila.ultimo


def secuenciales_de(sesion: Session, emisor_id: int) -> list[Secuencial]:
    return list(
        sesion.scalars(
            select(Secuencial)
            .where(Secuencial.emisor_id == emisor_id)
            .order_by(Secuencial.tipo, Secuencial.establecimiento, Secuencial.punto_emision)
        )
    )
