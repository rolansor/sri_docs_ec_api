# Despliegue en producción, respaldos y clave maestra

Guía para quien opera la API. La [guía de integración](guia_integracion.md) explica cómo
usarla; aquí se explica cómo tenerla en marcha de forma segura.

## 1. Piezas

| Pieza | Qué hace | Cuántas |
|---|---|---|
| PostgreSQL | Clientes, emisores (certificados cifrados), comprobantes, webhooks | 1 (con respaldo) |
| API (`sri-docs-ec api`) | Atiende HTTP, emite en línea | 1 o más |
| Worker (`sri-docs-ec worker`) | Reintentos con el SRI caído, autorizaciones pendientes, webhooks que faltan por entregar | 1 o más |
| Proxy inverso con TLS | Termina HTTPS y protege a uvicorn | 1 |

`docker compose up -d --build` levanta las tres primeras; el proxy lo pone usted. Los `.env`
de producción solo necesitan `SRI_DOCS_EC_MASTER_KEY`, `SRI_DOCS_EC_JWT_SECRET`, las
credenciales de PostgreSQL y, si una web propia en otro origen llama a la API,
`SRI_DOCS_EC_CORS_ORIGENES`.

## 2. TLS y proxy

uvicorn no sirve HTTPS: ponga delante nginx, Caddy o Traefik con un certificado válido. Si
el proxy está en otra máquina o contenedor, arranque la API con las cabeceras de proxy
para que los límites por IP vean la IP real. Sin eso todos llegan con la del proxy, y las
credenciales malas de uno frenan la entrada de los demás:

```bash
sri-docs-ec api --host 0.0.0.0 --port 8000      # dentro del contenedor
# o, directamente con uvicorn:
uvicorn sri_docs_ec_api.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips="10.0.0.5"
```

Ponga en `--forwarded-allow-ips` solo la IP del proxy: si acepta cualquiera, un cliente
puede falsificar `X-Forwarded-For` y saltarse los límites. Ejemplo mínimo con nginx:

```nginx
server {
    listen 443 ssl;
    server_name api.miempresa.com;
    ssl_certificate     /etc/letsencrypt/live/api.miempresa.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/api.miempresa.com/privkey.pem;
    client_max_body_size 6m;            # el XML de /v1/lectura admite hasta 5 MB
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 90s;          # una emisión en línea espera al SRI
    }
}
```

No exponga el puerto 5432 de PostgreSQL al exterior (en `docker-compose.yml` el bloque
`ports` de `db` está pensado para desarrollo).

## 3. Varios procesos

- Varios workers y varias réplicas de la API a la vez son seguros: quien va a enviar un
  comprobante o un aviso lo reserva antes, y los demás lo saltan. Si ese proceso muere, la reserva
  vence sola (dos minutos en un aviso; en un comprobante, algo más de lo que puede tardar el SRI)
  y lo toma otro.
- Una emisión con `esperar` ocupa un hilo mientras el SRI contesta, y cada proceso de la API tiene
  40. Si emite mucho, use `"esperar": false` con webhooks, o más procesos.
- Los límites por IP viven en memoria de cada proceso: con N procesos el cupo real es
  N veces mayor. Si eso importa, limite en el proxy, que ve todas las peticiones (receta
  abajo); la API no necesita Redis ni otro servicio para esto.
- `SRI_DOCS_EC_JWT_SECRET` debe ser el mismo en todas las réplicas; si falta, cada proceso
  genera uno y los tokens de una réplica no valen en otra.
- Las migraciones las aplica el primero que arranca; el resto espera el candado
  (`pg_advisory_xact_lock`). Puede aplicarlas antes a mano con `sri-docs-ec migrar`.

**A qué servidores se conecta.** Las URL de los webhooks y el servidor de correo los elige el
cliente de la API, así que solo se admiten públicos: se mira el nombre al guardarlos y sus
direcciones al conectar. Si uno suyo está en la red interna, autorícelo con
`SRI_DOCS_EC_DESTINOS_INTERNOS=erp,10.0.0.5` (nombres o direcciones IP, tal como los escribe el
cliente). Vale para todos los clientes de la API. Los webhooks no pasan por un proxy de salida
(`HTTPS_PROXY`): el servidor debe poder salir a internet directamente.

Límite por IP común a todas las réplicas, en nginx (solo los endpoints públicos; los demás
exigen credenciales):

```nginx
# dentro de http { }: 60 peticiones por minuto y por IP, contadas por nginx
limit_req_zone $binary_remote_addr zone=sri_publico:10m rate=60r/m;

# dentro de server { }, antes de `location /`
location ~ ^/v1/(lectura|utilidades|catalogos) {
    limit_req zone=sri_publico burst=20 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Con el proxy limitando puede subir `SRI_DOCS_EC_LIMITE_PUBLICO_POR_MINUTO` en la API (o
ponerlo en `0` para desactivarlo) y dejar una sola regla.

## 4. Respaldo y restauración

Hay **dos** cosas que respaldar, y no sirven la una sin la otra:

1. La base de datos: `pg_dump` del volumen `pg` (o de su servidor PostgreSQL).
2. `SRI_DOCS_EC_MASTER_KEY`: con ella se cifraron los `.p12`, sus claves, las contraseñas
   de correo y los secretos de webhook que están en la base.

```bash
docker compose exec -T db pg_dump -U sri -d sri --no-owner > respaldo_$(date +%F).sql
# guarde el archivo junto con una copia de .env (o al menos de la clave maestra) en un lugar cifrado
```

Restaurar:

```bash
docker compose up -d db
cat respaldo_2026-10-18.sql | docker compose exec -T db psql -U sri -d sri
# .env con la MISMA SRI_DOCS_EC_MASTER_KEY
docker compose up -d --build
```

Qué pasa si se pierde la clave maestra: la base sigue siendo legible (comprobantes, XML
autorizados, historial), pero los certificados y contraseñas guardados no se pueden
descifrar. Hay que volver a subir cada `.p12` (`PUT /v1/emisores/{ruc}/certificado`),
volver a configurar el correo de cada emisor y crear webhooks nuevos. Los comprobantes no
se pierden.

Qué pasa si se pierde `SRI_DOCS_EC_JWT_SECRET`: nada grave. Los tokens vigentes dejan de
valer y los clientes piden otro con `POST /oauth/token`.

## 5. Rotar la clave maestra

`sri-docs-ec rotar-clave-maestra` recifra con una clave nueva todo lo que la base guarda
cifrado: los `.p12` con sus claves, las contraseñas de correo y los secretos de webhook.
Nadie tiene que volver a subir nada.

```bash
docker compose run --rm api sri-docs-ec clave-maestra     # la clave nueva: guárdela ya
docker compose exec -T db pg_dump -U sri -d sri --no-owner > respaldo_antes_de_rotar.sql
docker compose stop api worker
docker compose run --rm api sri-docs-ec rotar-clave-maestra --nueva='<clave nueva>'
# edite .env: SRI_DOCS_EC_MASTER_KEY=<clave nueva>
docker compose up -d
```

- **Pare la API y el worker antes.** Siguen con la clave anterior en memoria: después de
  rotar responderían 503 ("la clave maestra no corresponde") y un certificado subido a
  mitad del proceso quedaría cifrado con la clave que se retira. La parada dura segundos.
- Escriba la clave pegada a `--nueva=`: una de cada 64 claves generadas empieza con un
  guion, y separada con un espacio el comando la tomaría por otra opción.
- Es todo o nada: se hace en una sola transacción. `--simular` recorre todo sin guardar,
  para comprobar antes de parar el servicio que cada valor se puede descifrar.
- Si algún valor no abre con la clave actual ni con la nueva (se cifró con una clave que ya
  no se tiene), el comando lo nombra y no rota nada. Vuelva a subir ese certificado o
  correo por la API, o use `--forzar` para rotar el resto y dejarlo como está.
- El secreto de un webhook no se puede volver a subir: registre un webhook nuevo, dé de baja
  el viejo y rote con `--forzar`. Dar de baja no basta, porque también se rotan los webhooks
  dados de baja.
- Repetir el comando no hace daño: lo que ya está con la clave nueva se deja igual.
- El comando no migra la base: si acaba de actualizar el programa, ejecute antes
  `sri-docs-ec migrar` (o arranque la API una vez).
- La clave nueva también puede ir en la variable `SRI_DOCS_EC_MASTER_KEY_NUEVA` en lugar
  de `--nueva`, para que no quede en el historial de la terminal
  (`docker compose run --rm -e SRI_DOCS_EC_MASTER_KEY_NUEVA api ...` la toma del entorno).
- **Conserve la clave anterior** hasta comprobar que todo emite, y mientras guarde
  respaldos hechos antes de rotar: esos respaldos solo se leen con ella. Lo más simple es
  hacer un respaldo nuevo después de rotar y guardarlo con la clave nueva.

Los secretos de webhook registrados en claro antes de la migración `0002` quedan cifrados
al rotar.

## 6. Qué vigilar

- `GET /health` cada minuto (y `GET /health?sri=true` de vez en cuando, no en cada sondeo:
  hace dos peticiones al SRI).
- Comprobantes en `FIRMADO` o `ENVIADO` con `proximo_intento` muy antiguo: el worker no
  está corriendo. `GET /v1/comprobantes?estado=FIRMADO`.
- Comprobantes `ENVIADO` con `proximo_intento` nulo: el SRI no contestó en 24 horas y alguien tiene
  que decidir ([guía](guia_integracion.md), sección 4).
- Entregas de webhook con `error` y `proximo_intento` nulo: se agotaron los cinco
  intentos; su sistema debe consultar el estado por la API.
- Certificados por vencer: `dias_para_vencer`, en `GET /v1/emisores`. Con uno vencido no se emite
  (409); lo que ya estaba firmado sí se sigue enviando.
- Logs: la API y el worker escriben en la salida estándar; la URL de la base de datos se
  registra sin contraseña.

## 7. Retención de datos

El proyecto no borra nada por sí mismo. Los comprobantes (con XML firmado y autorizado) hay
que conservarlos el plazo que exige la normativa tributaria; las entregas de webhook pueden
purgarse con una tarea de base de datos propia cuando crezcan.

## 8. Actualizar una instalación anterior

Actualizar el programa actualiza la base: la API y el worker aplican las migraciones
pendientes al arrancar (o hágalo antes con `sri-docs-ec migrar`). Respalde primero, y pare la API y
el worker de la versión anterior.

La migración `0003` (versión 0.2.0) separa la numeración de pruebas y de producción. El contador que
había queda en el ambiente actual del emisor; el otro sigue desde el número más alto que haya
emitido ahí. Si el emisor acababa de pasar a producción sin emitir todavía, producción empieza en el
1. Compruébelo con `GET /v1/emisores/{ruc}/secuenciales`. Los webhooks que ya estaban no reciben
`SIN_RESPUESTA`: para eso, registre uno nuevo y dé de baja el anterior.

La migración `0002` hace que un RUC pertenezca a un solo cliente de la API. Si una base
anterior tiene el mismo RUC registrado por dos clientes, la migración se detiene sin cambiar
nada y el error los nombra (`RUC ...: emisor 3 del cliente cli_a, emisor 7 del cliente
cli_b`). Decida qué cliente se queda con el RUC y retire el otro emisor:

```sql
-- qué hay en cada emisor repetido
SELECT e.id, e.ruc, c.client_id, e.ambiente,
       (SELECT COUNT(*) FROM comprobantes k WHERE k.emisor_id = e.id) AS comprobantes
FROM emisores e JOIN clientes c ON c.id = e.cliente_id
WHERE e.ruc IN (SELECT ruc FROM emisores GROUP BY ruc HAVING COUNT(*) > 1)
ORDER BY e.ruc, e.id;

-- el emisor sobrante no tiene comprobantes: se borra con sus contadores
DELETE FROM secuenciales WHERE emisor_id = 7;
DELETE FROM emisores WHERE id = 7;
```

Si el emisor sobrante sí tiene comprobantes, no los borre (hay que conservarlos): páselos al
emisor que se queda y luego borre el sobrante como arriba.

```sql
UPDATE comprobantes SET emisor_id = 3, cliente_id = (SELECT cliente_id FROM emisores WHERE id = 3)
WHERE emisor_id = 7;
```

Hágalo antes de la `0003`. Ese `UPDATE` falla si los dos emisores usaron el mismo número de
comprobante (mismo tipo,
establecimiento, punto de emisión y secuencial). Ocurre cuando un cliente emitía en pruebas
y el otro en producción: en ese caso lleve los comprobantes de pruebas a otra base o
expórtelos (XML y PDF por la API) antes de borrarlos. Después ajuste `secuenciales.ultimo`
del emisor que se queda al mayor secuencial usado y vuelva a ejecutar `sri-docs-ec migrar`.
