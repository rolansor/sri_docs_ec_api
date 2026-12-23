# API de documentos electrónicos del SRI

Servicio REST que emite comprobantes electrónicos por encargo de otro sistema. Qué hace, cómo se
arranca y por qué es así: `README.md`. Lo que falta: `docs/pendientes.md`.

## Reglas

- **Español** en código, comentarios, mensajes, pruebas y documentos; los documentos tratan de usted.
  Los nombres del SRI se dejan como son (`codDoc`, `infoTributaria`).
- **Nada se instala en la computadora.** Pruebas y herramientas, en contenedores Docker: la orden está en
  el README, «Cambiarla».
- **`src/sri_docs_ec` no se corrige aquí.** Es una copia de la librería, que se escribe y se prueba en el
  repositorio `sri_docs_ec` (en la computadora del autor, la carpeta hermana
  `../Documentos Electronicos EC`). Se arregla allá, se confirma, se vuelve a copiar entera y se anota
  la confirmación nueva en el README. Lo que `diff` diga que solo está aquí, se borra:

  ```bash
  git -C "../Documentos Electronicos EC" archive HEAD src/sri_docs_ec | tar -x
  diff -rq --strip-trailing-cr -x __pycache__ "../Documentos Electronicos EC/src/sri_docs_ec" src/sri_docs_ec
  ```

- **La API no calcula impuestos**: si hace falta, falta en la librería.
- **Rutas, esquemas y variables `SRI_DOCS_EC_*` son un contrato.** Un cambio que rompa a quien ya la usa se
  anota en `CHANGELOG.md`.
- Si cambia `db/modelos.py`, se genera la migración (`sri-docs-ec nueva-migracion --mensaje "…"`) y se
  revisa: nombres de restricciones y `batch_alter_table` para SQLite. Si mueve datos, lleva su prueba
  con una base que ya los tenga (`tests/test_migraciones.py`).
- **Hablar con el SRI, con un webhook o con un correo se hace sin ninguna transacción abierta**, y quien
  lo va a hacer reserva antes la fila (`servicios/emision.py` y `servicios/webhooks.py`). A un servidor
  que elige el cliente se llega solo con `redes.conexion_con_tope`: ni a la red interna, ni sin fin.
- Si cambia una ruta, un esquema o su descripción, se regenera `docs/openapi.json`
  (`sri-docs-ec openapi --salida docs/openapi.json`). No se edita a mano.
- **Ninguna prueba sale a internet** (`tests/conftest.py`): la que olvide simular el SRI le mandaría un
  comprobante de verdad. Una emisión real va en ambiente `pruebas` y con permiso expreso.
- **Datos de ejemplo ficticios**, sin nada que pueda ser de alguien: RUC `0992345678001` y cédula
  `0900000001`. `.env` y los certificados no se imprimen, no se copian y no se confirman.
- `commit` y `push`, solo cuando se pidan.
