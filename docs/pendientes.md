# Pendientes

Lo que se sabe que falta, encontrado al releer el código entero el 2026-12-23. Quien haga un *fork* o
la ponga en producción debería empezar por aquí.

## Antes de emitir en producción

1. **Repetir una petición emite otro comprobante.** Si la red se corta después de
   `POST /v1/comprobantes` y su sistema la repite, sale otro con el número siguiente
   (`servicios/emision.py`, `crear`). Falta reconocer la repetición, por ejemplo con una llave que
   mande el cliente. Mientras tanto, mande usted el `secuencial`: la repetición recibe un 409.
2. **Corregir un rechazado con su misma clave.** La ficha técnica 2.34 (sección 11, nota 1) pide
   reenviar con la misma clave de acceso y el mismo número; `reiniciar` hace una clave nueva. Además
   acepta un comprobante `FIRMADO` que quizá ya llegó al SRI: entonces el SRI podría tener autorizada
   la clave vieja sin que la API lo sepa.
3. **Un `ENVIADO` se consulta sin fin.** El SRI tiene 24 horas para responder; pasado ese plazo habría
   que parar y avisar.
4. **Pruebas y producción comparten la numeración** de cada punto de emisión. Mientras tanto, haga las
   pruebas en otra base de datos.
5. **Un certificado vencido no se detecta.** `vigente` y `dias_para_vencer` son los del día en que se
   subió, y se firma con él igual: lo rechaza el SRI.

## Para que aguante

6. Responden 500 y deberían explicar el error: un establecimiento o punto de emisión de más de tres
   dígitos, `/procesar` después de cambiar el ambiente del emisor, y una plantilla de correo con un
   campo que no existe.
7. `POST /v1/lectura/…` lee el XML y dibuja el PDF en el hilo que atiende a todos: uno grande hace
   esperar a los demás (`routers/lectura.py`).
8. Webhooks (`servicios/webhooks.py`): una redirección cuenta como entregada; si el proceso muere entre
   anotar el aviso y mandarlo, se pierde; y con más de un worker puede salir repetido.

## Seguridad

9. No hay límite de intentos con credenciales malas (`/oauth/token` y `X-API-Key`), y cada uno gasta
   procesador. Mientras tanto, limítelos en el proxy ([despliegue](despliegue.md), sección 3).
10. El servidor de correo lo elige el cliente y no se comprueba que no sea una dirección interna, como sí
    se hace con los webhooks.

## Más adelante

- La librería va copiada dentro (`src/sri_docs_ec`). Cuando `sri_docs_ec` sea pública o esté en PyPI, se
  quita la copia y se pide como una dependencia más.
- Al abrir el repositorio: activar en GitHub los avisos privados de seguridad, que es lo que pide
  [SECURITY.md](../SECURITY.md).
- Probarla contra el SRI en su ambiente de pruebas. Hasta hoy, la API entera solo se probó con el SRI
  simulado; la librería sí emitió facturas de prueba autorizadas (2026-10-17 y 2026-12-06).
