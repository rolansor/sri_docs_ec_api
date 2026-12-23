# API de documentos electrónicos del SRI (Ecuador)

Un servicio que **emite comprobantes electrónicos por encargo de otro sistema**. Su programa le
manda por HTTP los datos de la venta; la API arma el XML, lo firma con el certificado del emisor, lo
envía al SRI, espera la autorización y devuelve el XML autorizado y el PDF (RIDE).

Es para quien ya tiene un sistema —una tienda en línea, un punto de venta, un ERP— en cualquier
lenguaje, y no quiere ocuparse de firmas, XSD ni SOAP. No tiene pantallas: solo una página para
probarla, en `/docs`. Se instala en su propio servidor y los certificados no salen de ahí.

Es software libre (MIT) y no es un producto del SRI.

## Qué hace

- Emite los seis comprobantes: factura, liquidación de compra, notas de crédito y de débito, guía de
  remisión y retención.
- Atiende a varios emisores, cada uno con su certificado `.p12`, que se guarda cifrado.
- Si el SRI no responde, guarda el comprobante firmado y lo reintenta solo.
- Si su sistema repite una petición porque se cortó la red, devuelve el mismo comprobante.
- Corrige y reenvía un rechazado con el mismo número y la misma clave, como pide el SRI.
- Avisa a su sistema cuando cambia el estado (webhooks firmados) y manda el XML y el PDF por correo.
- Sin credenciales: lee un XML autorizado y lo devuelve en JSON o en PDF, valida cédulas y RUC, y
  descompone claves de acceso.

## Antes de emitir facturas de verdad

La librería se probó contra el SRI en su ambiente de pruebas, con un certificado real. La API, con
el SRI simulado: **todavía no la usa nadie en producción**. Pruébela antes con sus comprobantes en
el ambiente de pruebas, y mire [lo que falta](docs/pendientes.md). Desde su sistema:

- **Mande siempre `Idempotency-Key`** al emitir: su número de pedido, por ejemplo. Sin esa cabecera,
  repetir una petición que se quedó sin respuesta emite **otra** factura.
- **Atienda `DEVUELTO`, `NO_AUTORIZADO` y `SIN_RESPUESTA`**: ahí la API no puede decidir por usted.

## Ponerla en marcha

Hace falta Docker.

```bash
git clone https://github.com/rolansor/sri_docs_ec_api && cd sri_docs_ec_api
cp .env.example .env
docker compose run --rm --no-deps api sri-docs-ec clave-maestra      # péguela en .env
docker compose run --rm --no-deps api python -c \
    "import secrets; print('SRI_DOCS_EC_JWT_SECRET=' + secrets.token_urlsafe(48))"   # y esta también
docker compose up -d                                                  # PostgreSQL, API y worker
docker compose exec api sri-docs-ec crear-cliente --nombre "Mi sistema"   # guarde lo que imprime
```

Abra <http://localhost:8000/docs>, pulse «Autorizar» con el usuario y la clave que le dio el último
comando, y siga la [guía de integración](docs/guia_integracion.md): registrar el emisor, subir el
certificado y emitir. Un emisor nuevo empieza en el ambiente de **pruebas** del SRI, sin valor
tributario.

Hay un cliente de ejemplo en Python, sin dependencias ([ejemplos/cliente_api.py](ejemplos/cliente_api.py)),
y un comprobante de cada tipo listo para mandar
([ejemplos/comprobantes_api.json](ejemplos/comprobantes_api.json)).

## Qué hay en el repositorio

| Dónde | Qué es |
|---|---|
| `src/sri_docs_ec_api/` | La API: rutas, permisos, base de datos, migraciones, worker y consola |
| `src/sri_docs_ec/` | La librería que hace el trabajo: modelos, XML, firma, SRI, RIDE y correo |
| `docs/guia_integracion.md` | Cómo usarla desde otro sistema |
| `docs/despliegue.md` | Cómo tenerla en un servidor: TLS, respaldos y clave maestra |
| `docs/openapi.json` | Las rutas, en el formato que leen otras herramientas. Se genera |
| `docs/pendientes.md` | Lo que falta |

**La librería es una copia.** Se escribe y se prueba en `sri_docs_ec`, otro repositorio del autor
(todavía privado) donde la usan más programas; va aquí dentro para que esto funcione solo. Esta copia
es de la confirmación `380e2e1` (2026-12-23). Si en su *fork* necesita corregirla, hágalo ahí mismo y
cuéntelo en un *issue*, para que el arreglo llegue también al original.

## Por qué es así

- **La API no sabe de impuestos.** Todo cálculo está en la librería. El JSON de `comprobante` es el de
  sus modelos, así que se puede pasar de la API a la librería, o al revés, sin cambiar los datos.
- **Un rechazo del SRI no es un error HTTP.** Es un estado del comprobante, con su explicación.
- **PostgreSQL**, porque la numeración necesita bloquear filas: dos peticiones a la vez nunca reciben el
  mismo número. SQLite sirve para probar.
- **El worker va aparte** para que un SRI caído no detenga a la API.
- **Un RUC pertenece a un solo cliente** de la API: con dos, los números chocarían.
- **Ni un webhook ni un correo van a una dirección interna**, salvo las que autorice quien opera la
  API: el destino lo elige el cliente, y sin eso podría usar al servidor como puente.
- **Quien envía algo lo reserva antes** en la base, y no la deja tomada mientras contesta el SRI. Así
  puede haber varios workers, y ninguno manda dos veces lo mismo.
- **La firma usa RSA-SHA1** porque es lo que valida el SRI.

## Cambiarla

Las pruebas corren en un contenedor, sin instalar nada:

```bash
docker run --rm -v "$PWD":/app -w /app -e PYTHONDONTWRITEBYTECODE=1 python:3.13-slim \
    sh -c 'pip install -q ".[dev]" && ruff check . && ruff format --check . && pytest'
```

- Si cambia `db/modelos.py`: `sri-docs-ec nueva-migracion --mensaje "qué cambia"`, y revise lo que
  genera. Una prueba compara modelos y migraciones; si además mueve datos, añada una con datos.
- Si cambia una ruta o un esquema: `sri-docs-ec openapi --salida docs/openapi.json`. Otra prueba lo
  comprueba.
- Con `SRI_DOCS_EC_TEST_DATABASE_URL`, las pruebas usan un PostgreSQL de verdad. **Borran sus
  tablas**: que sea una base vacía.
- Lo que cambie para quien ya la usa se anota en el [CHANGELOG](CHANGELOG.md).

## Licencia

[MIT](LICENSE). Lo que es de otros está en [AVISOS_DE_TERCEROS.md](AVISOS_DE_TERCEROS.md), y cómo
avisar de un fallo de seguridad, en [SECURITY.md](SECURITY.md).
