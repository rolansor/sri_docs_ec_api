# Cambios

## 0.2.0 (2026-12-23)

Corrige los diez fallos que se conocían al publicar la API. La base de datos se actualiza sola
(migración `0003`): lea antes la [sección 8 del despliegue](docs/despliegue.md).

### Nuevo

- **`Idempotency-Key`** en `POST /v1/comprobantes`: repetir una petición con la misma llave devuelve el
  comprobante que ya salió, en vez de emitir otro.
- `reiniciar` admite el cuerpo corregido (`comprobante`) y enviarlo en el momento (`esperar`).
- Evento de webhook `SIN_RESPUESTA` y `error.categoria = sin_respuesta`: se cumplieron las 24 horas que
  tiene el SRI para contestar.
- Cada comprobante dice su `ambiente`, y el listado filtra por `ambiente` y por `numero`.
- `SRI_DOCS_EC_LIMITE_FALLOS_POR_MINUTO` y `SRI_DOCS_EC_DESTINOS_INTERNOS`.

### Cambia para quien ya la usa

- **`reiniciar` conserva la clave de acceso**, como pide la ficha técnica; antes hacía otra. Solo cambia
  si cambia la fecha. Toma el ambiente del comprobante, no el actual del emisor. Y responde 409 si se
  envió y no hubo respuesta, porque puede que el SRI ya lo tenga.
- **Pruebas y producción llevan cada una su numeración.** `GET /v1/emisores/{ruc}/secuenciales` devuelve
  un contador por ambiente.
- A las 24 horas sin respuesta se deja de consultar un `ENVIADO`; `/procesar` lo manda otra vez.
- Un certificado vencido se rechaza al subirlo (422) y al emitir (409). `vigente` y `dias_para_vencer` se
  calculan al consultarlos.
- Webhooks: solo un 2xx cuenta como entregado; una redirección ya no. Salen después de contestar a
  quien emite, y sin pasar por el proxy de salida (`HTTPS_PROXY`).
- El servidor de correo tiene que ser público, como la URL de un webhook. Los internos se autorizan con
  `SRI_DOCS_EC_DESTINOS_INTERNOS`.
- Con credenciales malas, 429 a partir de diez intentos por minuto y por IP.
- `numero_autorizacion` y `fecha_autorizacion` vienen solo si está `AUTORIZADO`, como decía el esquema.
- `proximo_intento` ya no es nulo en uno recién firmado. Nulo significa que no hay nada programado.
- El 422 por la URL de un webhook es una lista de `{"campo", "mensaje"}`.
- En las plantillas de correo un campo es solo su nombre: `{total:>10}` ya no vale.

### Corregido

- Respondían 500 y ahora explican el error (422): un establecimiento o punto de emisión que no es un
  número del 1 al 999, y una plantilla de correo con un campo que no existe. `/procesar` después de
  cambiar el ambiente del emisor ya funciona.
- Un fallo inesperado al enviar respondía 500 con el comprobante ya guardado. Queda anotado y se
  reintenta.
- El 409 por número repetido dice la clave y el estado del que ya existe.
- Un aviso no se pierde si el proceso muere antes de mandarlo, ni sale repetido con varios workers.
- La API y el worker, o dos peticiones a la vez, no envían el mismo comprobante dos veces.
- La base de datos no queda tomada mientras se espera al SRI, al correo o al webhook.
- Varias emisiones a la vez ya no esperan una por otra a que el SRI conteste.
- Un servidor de correo o de webhook que contesta letra a letra, sin terminar nunca, no deja
  ocupada a la API.
- `/v1/lectura` y subir un certificado no hacen esperar a las demás peticiones.
- Con el SRI caído, el worker deja ese ambiente tras tres fallos seguidos; antes agotaba la espera con
  cada comprobante.
- En SQLite, actualizar una base con datos fallaba con «FOREIGN KEY constraint failed».

## 0.1.0 (2026-12-23)

La API sale a su propio repositorio. Nació el 2026-10-17 dentro de `sri_docs_ec`, con la librería y
otros programas que no la usan. Las rutas, las variables `SRI_DOCS_EC_*` y las migraciones son las
mismas: una base de datos anterior sirve sin cambios.

- La librería va dentro, en `src/sri_docs_ec`: para usar la API no hace falta nada más.
- El paquete se llama `sri-docs-ec-api` y tiene su propia versión, la que dice `GET /health`. Se instala
  con `pip install .`, sin extras. El comando sigue siendo `sri-docs-ec`.
- Se dejan de versionar los datos de ejemplo que podían ser de alguien.
- `GET /v1/utilidades/ruc/{identificacion}` dice `null`, y no `false`, en lo que el SRI no contesta: si es
  contribuyente fantasma, si tiene transacciones inexistentes, si lleva contabilidad, si es agente de
  retención o contribuyente especial.
