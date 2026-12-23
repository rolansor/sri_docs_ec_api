# Cambios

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
