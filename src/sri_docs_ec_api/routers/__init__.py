from . import auth, comprobantes, emisores, lectura, salud, utilidades, webhooks

ROUTERS = [
    salud.router,
    auth.router,
    emisores.router,
    comprobantes.router,
    lectura.router,
    utilidades.router,
    webhooks.router,
]

__all__ = ["ROUTERS"]
