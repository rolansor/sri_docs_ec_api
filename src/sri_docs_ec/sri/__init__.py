"""Cliente de los web services del SRI (recepción y autorización offline)."""

from .autorizacion import consultar_autorizacion, parsear_autorizacion
from .errores import CODIGOS_SRI, ErrorClasificado, clasificar_error, describir_mensajes
from .excepciones import (
    ErrorSRI,
    SRIDevolvio,
    SRINoAutorizado,
    SRINoDisponible,
    SRIRespuestaInvalida,
    SRISinAutorizacion,
    clave_ya_registrada,
)
from .recepcion import RespuestaRecepcionSRI, enviar_recepcion, parsear_recepcion
from .soap import RegistroEnvio, cliente_soap, limpiar_cache_clientes
from .urls import wsdl_autorizacion, wsdl_recepcion

__all__ = [
    "CODIGOS_SRI",
    "ErrorClasificado",
    "ErrorSRI",
    "RegistroEnvio",
    "RespuestaRecepcionSRI",
    "SRIDevolvio",
    "SRINoAutorizado",
    "SRINoDisponible",
    "SRIRespuestaInvalida",
    "SRISinAutorizacion",
    "clasificar_error",
    "clave_ya_registrada",
    "cliente_soap",
    "consultar_autorizacion",
    "describir_mensajes",
    "enviar_recepcion",
    "limpiar_cache_clientes",
    "parsear_autorizacion",
    "parsear_recepcion",
    "wsdl_autorizacion",
    "wsdl_recepcion",
]
