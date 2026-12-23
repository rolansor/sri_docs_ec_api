"""El SRI simulado: respuestas como las que devuelve zeep y un cliente SOAP falso.

Con él ninguna prueba toca la red.
"""

from types import SimpleNamespace as NS


def mensaje(identificador, texto, adicional=None, tipo="ERROR"):
    return NS(identificador=identificador, mensaje=texto, informacionAdicional=adicional, tipo=tipo)


def respuesta_recepcion(estado, mensajes=(), clave="1" * 49):
    return NS(
        estado=estado,
        comprobantes=NS(comprobante=[NS(claveAcceso=clave, mensajes=NS(mensaje=list(mensajes)))]),
    )


def respuesta_autorizacion(*autorizaciones, clave="1" * 49):
    return NS(
        claveAccesoConsultada=clave,
        numeroComprobantes=len(autorizaciones),
        autorizaciones=NS(autorizacion=list(autorizaciones)),
    )


def autorizacion(
    estado,
    mensajes=(),
    numero="1" * 49,
    comprobante="<factura/>",
    fecha="2026-10-17T10:00:00-05:00",
):
    return NS(
        estado=estado,
        numeroAutorizacion=numero,
        fechaAutorizacion=fecha,
        ambiente="PRUEBAS",
        comprobante=comprobante,
        mensajes=NS(mensaje=list(mensajes)),
    )


class ClienteFalso:
    """Reemplaza a ClienteSOAP: devuelve las respuestas en orden y registra las llamadas."""

    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.llamadas = []

    def llamar(self, operacion, **kwargs):
        self.llamadas.append((operacion, kwargs))
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r, 5

    def ultimo_envelope_enviado(self):
        return "<soap:Envelope>req</soap:Envelope>"

    def ultimo_envelope_recibido(self):
        return "<soap:Envelope>resp</soap:Envelope>"
