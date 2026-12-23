# Guía de integración con la API

La API expone la librería `sri_docs_ec` por HTTP. Cualquier lenguaje puede usarla:
las peticiones y respuestas son JSON, salvo las descargas de XML y PDF. La
documentación interactiva está en `/docs` (Swagger) y el esquema en `/openapi.json`.

## 1. Arranque

Con Docker, los cinco comandos del [README](../README.md). Sin Docker, desde el clon:

```bash
pip install .
cp .env.example .env
sri-docs-ec clave-maestra        # pegue la salida en .env (SRI_DOCS_EC_MASTER_KEY)
python -c "import secrets; print(secrets.token_urlsafe(48))"   # SRI_DOCS_EC_JWT_SECRET
docker compose up -d db          # PostgreSQL local (o ponga su propio servidor en SRI_DOCS_EC_DATABASE_URL)
sri-docs-ec init-db              # crea las tablas y aplica las migraciones pendientes (Alembic)
sri-docs-ec crear-cliente --nombre "Mi integración"             # guarde client_id y client_secret
sri-docs-ec api                  # http://127.0.0.1:8000/docs
sri-docs-ec worker               # en otra terminal: reintentos y autorizaciones pendientes
```

**En producción**: sirva la API detrás de un proxy inverso con TLS (nginx, Caddy, Traefik).
Si el proxy está en otra máquina o contenedor, arranque uvicorn con `--proxy-headers` y
`--forwarded-allow-ips` para que los límites por IP vean la IP real y no la del proxy. Se
llevan en memoria, por proceso: con varios procesos o réplicas cada uno cuenta por su lado. Guarde `SRI_DOCS_EC_MASTER_KEY` junto con las copias de la base
de datos: sin ella los certificados, las contraseñas de correo y los secretos de webhook
guardados no se pueden leer. Para cambiarla por otra sin volver a subir nada:
`sri-docs-ec rotar-clave-maestra` ([despliegue](despliegue.md), sección 5).

**Actualizaciones**: la estructura de la base de datos se versiona con Alembic
(`src/sri_docs_ec_api/migraciones/`). Al instalar una versión nueva basta con volver a
ejecutar `sri-docs-ec init-db` (o `migrar`); la API y el worker también aplican las
migraciones pendientes al arrancar, de forma segura aunque arranquen a la vez. Sus datos
no se tocan. Para desarrollo: tras cambiar `db/modelos.py`,
`sri-docs-ec nueva-migracion --mensaje "qué cambia"` genera el archivo de migración, que
hay que revisar y confirmar; la suite comprueba que modelos y migraciones coinciden.
Para una demo sin servidor de base de datos vale SQLite:
`SRI_DOCS_EC_DATABASE_URL=sqlite:///./demo.sqlite3`.

## 2. Autenticación

Dos opciones equivalentes:

1. **OAuth2 client credentials**: `POST /oauth/token` con `client_id` y
   `client_secret` (formulario) devuelve un JWT; envíelo en
   `Authorization: Bearer <token>`. Dura `SRI_DOCS_EC_TOKEN_MINUTOS` (60 por defecto).
2. **API key**: cabecera `X-API-Key: <client_id>.<client_secret>` en cada petición.

Con credenciales malas hay un límite de intentos por minuto y por IP
(`SRI_DOCS_EC_LIMITE_FALLOS_POR_MINUTO`, 10): al pasarlo, 429. A quien ya se identificó bien
hace poco no lo toca.

```bash
curl -s -X POST http://localhost:8000/oauth/token \
  -d client_id=cli_xxx -d client_secret=yyy
# {"access_token":"...","token_type":"bearer","expires_in":3600,"scope":"admin consultar emitir"}
```

Scopes: `admin` (emisores, certificados, webhooks), `emitir` (comprobantes y
correo) y `consultar` (lecturas). Cada cliente ve solo sus propios emisores y comprobantes.

## 3. Registrar el emisor y su certificado

```bash
TOKEN=...
curl -s -X POST http://localhost:8000/v1/emisores -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{
    "ruc": "0992345678001", "razon_social": "MI EMPRESA S.A.", "nombre_comercial": "MI EMPRESA",
    "dir_matriz": "GUAYAQUIL - ECUADOR", "obligado_contabilidad": true,
    "agente_retencion": "1", "regimen_rimpe": "emprendedor", "ambiente": "pruebas"
  }'

curl -s -X PUT http://localhost:8000/v1/emisores/0992345678001/certificado \
  -H "Authorization: Bearer $TOKEN" -F archivo=@firma.p12 -F clave=secreto
# {"cargado":true,"resumen":{"titular":"...","valido_hasta":"...","dias_para_vencer":300,...}}
```

El `.p12` y su clave se guardan cifrados con la clave maestra del servidor y
nunca se devuelven. Uno vencido no se admite (422), y cuando el guardado vence, emitir
responde 409 sin gastar el número: mire `dias_para_vencer`, que se calcula cada vez que lo
consulta. Opcional: `PUT /v1/emisores/{ruc}/logo` (PNG/JPG para el RIDE)
y `PUT /v1/emisores/{ruc}/correo` (SMTP o Brevo para enviar comprobantes).
Límites de tamaño: 256 KB el `.p12`, 2 MB el logo y 5 MB un XML en `/v1/lectura`
(respuesta 413 si se superan). Al actualizar un emisor con `POST /v1/emisores`, el
`ambiente` solo cambia si se envía; si se omite, se conserva el que tenía.

## 4. Emitir un comprobante

El cuerpo de `comprobante` es el mismo JSON que aceptan los modelos de la
librería (`Factura`, `NotaCredito`, `NotaDebito`, `LiquidacionCompra`,
`GuiaRemision`, `Retencion`). No envíe `emisor` ni `clave_acceso`: los pone el
servidor. Si omite `secuencial`, se asigna el siguiente del punto de emisión.

**Mande siempre la cabecera `Idempotency-Key`**, con un texto suyo que identifique la venta: su
número de pedido o un UUID guardado junto a ella (hasta 255 caracteres). Si la conexión se corta,
repita la misma petición con la misma llave:

- Con los mismos datos recibe el comprobante que ya salió, con la cabecera
  `Idempotency-Replayed: true`. Si a la primera no le dio tiempo de enviarlo, lo envía.
- Con otros datos, un 422 que dice qué comprobante salió con esa llave.
- Si la primera falló con un 4xx, no emitió nada: la llave sigue libre.

Sin la cabecera, repetir una petición emite **otro** comprobante con el número siguiente.

Cada ambiente del SRI lleva su propia numeración: lo que se gaste en pruebas no cuenta en
producción. Al pasar un emisor a producción, ahí empieza en el 1; si ya emitía con otro sistema,
mande el `secuencial` en el primero y la API sigue desde ese.

```bash
curl -s -X POST http://localhost:8000/v1/comprobantes -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: pedido-1001" -H "Content-Type: application/json" -d '{
    "tipo": "01", "emisor": "0992345678001", "esperar": true,
    "comprobante": {
      "establecimiento": "001", "punto_emision": "001", "fecha_emision": "2026-10-17",
      "comprador": {"tipo_identificacion": "05", "identificacion": "0900000001",
                    "razon_social": "JUAN PEREZ", "email": "juan@example.com"},
      "detalles": [{"codigo_principal": "P001", "descripcion": "PRODUCTO", "cantidad": 2,
                    "precio_unitario": "10.50",
                    "impuestos": [{"codigo_porcentaje": "4", "base_imponible": "21.00"}]}]
    }
  }'
```

Respuesta (201):

```json
{
  "numero": "001-001-000000001", "ambiente": "pruebas",
  "clave_acceso": "1710202601099234567800110010010000000011234567812",
  "estado": "AUTORIZADO",
  "numero_autorizacion": "1710202601099234567800110010010000000011234567812",
  "fecha_autorizacion": "2026-10-17T10:15:22",
  "importe_total": "24.15",
  "mensajes": [], "error": null,
  "enlaces": {"xml": "/v1/comprobantes/<clave>/xml", "pdf": "/v1/comprobantes/<clave>/pdf"}
}
```

Estados posibles y qué hacer:

| Estado | Significado | Qué hacer |
|---|---|---|
| `AUTORIZADO` | El SRI lo autorizó | Descargar XML y PDF; enviar al cliente |
| `ENVIADO` | Recibido por el SRI, autorización aún en proceso | Nada: el worker consulta y avisa por webhook. Si se cumplen 24 horas, ver abajo |
| `FIRMADO` | Sin entregar: el SRI no respondió o falló por dentro (`error.categoria = sri_caido`), o todavía no se ha intentado | Nada: el worker reintenta con espera creciente |
| `DEVUELTO` | El SRI rechazó la recepción (`error` lo explica) | Corregirlo y reenviarlo, ver abajo |
| `NO_AUTORIZADO` | El SRI rechazó la autorización | Lo mismo |

Con `"esperar": false` la respuesta es inmediata (`FIRMADO`) y el worker hace el resto.
`POST /v1/comprobantes/{clave}/procesar` fuerza un intento ahora. El worker reintenta
con espera creciente (30 s, 60 s, 120 s... hasta `SRI_DOCS_EC_WORKER_BACKOFF_MAXIMO`,
3600 s por defecto); `SRI_DOCS_EC_TIMEOUT_SRI` (30 s) es la espera máxima por cada
respuesta del SRI.

### Corregir un rechazado

Lea `error.ayuda` y `mensajes`: dicen si hay que corregir el documento, usar otro número o
resolver algo en el SRI. Después, `POST /v1/comprobantes/{clave}/reiniciar`:

```bash
curl -s -X POST http://localhost:8000/v1/comprobantes/<clave>/reiniciar -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"esperar": true, "comprobante": { ...el cuerpo corregido, completo... }}'
```

- Sin `comprobante` se usa el guardado: sirve cuando lo que falló fue el certificado o un dato del
  emisor, que siempre se toman de como están ahora. Sin `esperar`, lo envía el worker.
- Conserva el número, el ambiente y la **clave de acceso**, como pide la ficha técnica (5.10 y
  sección 11, nota 1). La clave solo cambia si cambia la fecha de emisión, que va dentro de ella; en
  ese caso guarde la nueva, porque la anterior deja de existir.
- Otro `secuencial`, establecimiento o punto de emisión da 422. Si el SRI dice que ese número ya
  está registrado (45), emita uno nuevo.
- Da 409 mientras el SRI pueda contestar, o si se envió y no hubo respuesta: puede que ya lo tenga, y
  autorizaría lo de antes y no lo corregido.

### Si el SRI no contesta en 24 horas

Es el plazo que le da la ficha técnica (5.12 y 7.5) desde que recibe el comprobante. Cumplido, el
worker deja de preguntar: sigue `ENVIADO`, con `proximo_intento` nulo y
`error.categoria = sin_respuesta`, y sale el webhook `SIN_RESPUESTA`. Búsquelo en el portal del SRI y,
si no está, llame a `/procesar`: manda otra vez el mismo XML, con la misma clave, y el plazo vuelve a
contar.

## 5. Webhooks

```bash
curl -s -X POST http://localhost:8000/v1/webhooks -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"url": "https://mi-sistema.com/sri/hook"}'
# {"id":1,"url":"...","secreto":"<guárdelo: no se vuelve a mostrar>",...}
```

Por defecto avisa de `AUTORIZADO`, `NO_AUTORIZADO`, `DEVUELTO` y `SIN_RESPUESTA` (se cumplieron las
24 horas del SRI). Con `eventos` se elige cuáles, y se puede añadir `ENVIADO`. Cada aviso es un `POST`
JSON a la URL con estas cabeceras:

- `X-SriDocs-Evento`: lo que dispara el aviso.
- `X-SriDocs-Entrega`: el id de la entrega (el mismo en todos sus intentos).
- `X-SriDocs-Intento`: 1 en el primer envío, 2 en el primer reintento...
- `X-SriDocs-Firma`: `sha256=<HMAC-SHA256 del cuerpo con el secreto>`.

Verifique la firma antes de confiar en el contenido:

```python
import hashlib, hmac


def firma_valida(secreto: str, cuerpo: bytes, cabecera: str) -> bool:
    esperada = "sha256=" + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperada, cabecera)
```

Cuerpo: `{"evento": "AUTORIZADO", "fecha": "...", "comprobante": {"clave_acceso": ..., "numero": ..., "estado": ..., "numero_autorizacion": ..., "ultimo_error": ...}}`.
Las entregas quedan registradas en `GET /v1/webhooks/{id}/entregas`.

Reglas: la URL debe ser **pública** (http o https); se rechazan `localhost`, direcciones
privadas o de la red interna y nombres sin dominio, salvo los que autorice quien opera la API
([despliegue](despliegue.md), sección 3).

Reintentos: conteste con un **2xx** en menos de 10 segundos. Con cualquier otra respuesta (también
una redirección, que no se sigue), o si no se puede conectar, el worker reintenta a los 1, 5, 30 y
120 minutos: cinco intentos en total. Cada reintento lleva el mismo `evento` y los datos del
comprobante en ese momento. Si se agotan, la entrega queda con `error` y `proximo_intento` nulo;
consulte el estado con `GET /v1/comprobantes/{clave}`. Si su servidor lo recibió pero la respuesta se
perdió, el mismo aviso llega otra vez: use `X-SriDocs-Entrega` para no procesarlo dos veces.

`DELETE /v1/webhooks/{id}` da de baja el webhook: deja de avisar, sale del listado y no
reintenta lo pendiente. Sus entregas anteriores se conservan.

## 6. Correo al receptor

Primero configure el correo del emisor con `PUT /v1/emisores/{ruc}/correo`:

```json
{"transporte": "smtp", "host": "smtp.miempresa.com", "puerto": 587, "seguridad": "starttls",
 "usuario": "...", "clave": "...", "remitente": "Mi Empresa <facturacion@miempresa.com>"}
```

Con Brevo: `"transporte": "brevo"` y `"api_key"` en lugar de `host`, `usuario` y `clave`.
Otros campos opcionales:

- `seguridad`: `starttls` (por defecto), `ssl` o `ninguna`.
- `responder_a`: dirección a la que responde el cliente.
- `plantilla_asunto` y `plantilla_cuerpo`: textos propios (ver abajo).
- `excluidos`: direcciones de relleno a las que nunca se envía.

La `clave` y la `api_key` se guardan cifradas con la clave maestra. Luego:

```bash
curl -s -X POST http://localhost:8000/v1/comprobantes/<clave>/correo -H "Authorization: Bearer $TOKEN"
# {"destinatarios":["juan@example.com"],"asunto":"FACTURA 001-001-000000001 - MI EMPRESA S.A.","adjuntos":["<clave>.xml","<clave>.pdf"]}
```

Sin cuerpo, el correo va al receptor del comprobante. Para otras direcciones envíe
`{"destinatarios": [...], "cc": [...], "bcc": [...]}`. Solo se envían comprobantes
`AUTORIZADO` (si no, 409).

`plantilla_asunto` y `plantilla_cuerpo` admiten `{tipo}`, `{numero}`, `{empresa}`, `{ruc}`,
`{receptor}`, `{fecha}`, `{total}`, `{autorizacion}` y `{clave_acceso}`. Una llave que sea texto se
escribe doble. Con otro campo, o con una llave sin su pareja, guardar la configuración da 422.

El `host` tiene que ser público, como la URL de un webhook.

## 7. Endpoints públicos (sin credenciales)

Limitados por IP (`SRI_DOCS_EC_LIMITE_PUBLICO_POR_MINUTO`); con token se cuentan por cliente.

| Petición | Resultado |
|---|---|
| `POST /v1/lectura/xml` (archivo `archivo` o cuerpo XML) | JSON tipado del comprobante y su autorización. `rellenos` lista los datos que no se pudieron leer (ver abajo) |
| `POST /v1/lectura/xml/pdf` | RIDE en PDF de cualquier XML autorizado |
| `GET /v1/utilidades/validar/{identificacion}` | Cédula / RUC / pasaporte válido y tipo sugerido |
| `GET /v1/utilidades/clave-acceso/{clave}` | Descompone y valida la clave de acceso |
| `GET /v1/utilidades/ruc/{ruc}?establecimientos=true` | Consulta **no oficial** en SRI en Línea: razón social, estado, régimen, obligaciones, representantes y establecimientos. Lo que el SRI no contesta sale `null`, que no es un «no» (404 si no existe, 422 si la identificación no es válida, 502 si el SRI no responde). Acepta cédula (se consulta como RUC +001) |
| `GET /v1/catalogos`, `GET /v1/catalogos/{nombre}` | Tablas de la ficha técnica (IVA, formas de pago, retenciones...) |

`GET /health` tampoco pide credenciales y no tiene límite: dice si el servicio y la base de
datos responden. Con `?sri=true` comprueba además la conexión con el SRI.

```bash
curl -s -F archivo=@factura_autorizada.xml http://localhost:8000/v1/lectura/xml/pdf -o ride.pdf
curl -s http://localhost:8000/v1/utilidades/ruc/0992345678001        # ponga un RUC que exista
# {"ruc":"0992345678001","razon_social":"MI EMPRESA S.A.","estado":"ACTIVO","activo":true,...}
```

**Un XML ajeno con un dato raro se lee igual.** Si un dato no cabe en el modelo (un monto
que no es un número, un código fuera de catálogo, un texto más largo de lo permitido), la
lectura lo recorta o lo reemplaza por un valor neutro («-», 0) y sigue. La respuesta lo
dice en `rellenos`, con la ruta de cada dato reemplazado (`detalles.0.cantidad`), y el RIDE
lleva en el pie «Hay datos del XML que no se pudieron leer». Casi siempre `rellenos` viene
vacío. El dato original sigue en el XML. Solo se rechaza (422) lo que no es un comprobante:
un XML dañado, de otra cosa o sin líneas.

La consulta de RUC usa los endpoints REST internos de la web de SRI en Línea
(`sri-catastro-sujeto-servicio-internet`), que no están documentados oficialmente y
pueden cambiar; las respuestas se cachean en el servidor.

## 8. Errores

Las respuestas de error llevan `{"detail": ...}`.

| Código | Cuándo |
|---|---|
| 400 | `POST /oauth/token` mal formado (faltan credenciales, otro `grant_type`, scope desconocido) o un `.p12` que no abre con su clave |
| 401 | Sin credenciales, credenciales inválidas o token vencido |
| 403 | Scope insuficiente |
| 404 | No existe para este cliente (o el RUC no existe en SRI en Línea) |
| 409 | Duplicado (mismo número, RUC de otro cliente), emisor sin certificado vigente o sin correo, acción no válida en ese estado |
| 413 | El archivo o el XML pasa del límite de tamaño |
| 422 | Datos inválidos (ver abajo) |
| 429 | Límite de los endpoints públicos, o demasiados intentos con credenciales malas. `Retry-After` dice cuántos segundos esperar |
| 500 | El certificado guardado ya no abre, o un fallo de la API |
| 502 | Falló el envío del correo, o SRI en Línea no respondió a la consulta de RUC |
| 503 | El servidor no tiene clave maestra, o no es la que cifró los datos |

El `detail` de un 422 tiene una de estas tres formas:

- Si el JSON de la petición no tiene la forma esperada (falta un campo, un tipo no
  corresponde...): la lista estándar de FastAPI,
  `[{"type": ..., "loc": ["body", ...], "msg": ..., "input": ...}]`.
- Si falla el cuerpo de `comprobante`, o la URL de un webhook no es pública: una lista de
  `{"campo": ..., "mensaje": ...}`.
- En los demás casos (XML ilegible, comprobante que no pasa el XSD, `Idempotency-Key` usada con
  otros datos, certificado vencido...): un texto.

Un comprobante rechazado por el SRI no es un error HTTP: la respuesta es 201 con
`estado` `DEVUELTO` o `NO_AUTORIZADO`, `mensajes` del SRI y `error` clasificado
(`categoria`, `titulo`, `ayuda`, `detalle`, `reintentable`).
