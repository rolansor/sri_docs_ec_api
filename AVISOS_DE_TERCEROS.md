# Avisos de terceros

Este proyecto es software libre con licencia MIT ([LICENSE](LICENSE)). Lo que sigue es de otros.
Comprobado el 2026-12-23 con los metadatos de cada paquete instalado.

## Dentro del repositorio y del paquete

| Qué | Para qué | Licencia |
|---|---|---|
| Liberation Sans (Red Hat) | La letra del RIDE, en `src/sri_docs_ec/recursos/fuentes/` | SIL Open Font License 1.1; va junto a las fuentes, sin modificar |
| `xmldsig-core-schema.xsd` (W3C) | Validar la firma, en `src/sri_docs_ec/recursos/xsd/` | W3C Software License; el aviso va dentro del archivo, sin modificar. Copyright 2001 The Internet Society and W3C (MIT, INRIA, Keio) |
| Esquemas XSD y descripciones WSDL del SRI | Validar los comprobantes y hablar con el SRI, en `src/sri_docs_ec/recursos/xsd/` y `src/sri_docs_ec/sri/wsdl/` | Los publica el SRI para quien emite comprobantes electrónicos; van sin modificar |

La SIL Open Font License 1.1 permite usar y redistribuir las fuentes con un programa, siempre
que vayan con su licencia y no se vendan solas. El texto completo está en
<https://openfontlicense.org>.

## Lo que instala pip

No va dentro del repositorio: pip lo baja al instalar. La imagen de Docker sí lo lleva dentro.

| Licencia | Paquetes |
|---|---|
| MIT | FastAPI, Pydantic, SQLAlchemy, Alembic, PyJWT, zeep, anyio, h11, PyYAML, platformdirs, urllib3, charset-normalizer, attrs, Mako, watchfiles, httptools |
| BSD | lxml, Starlette, Uvicorn, httpx, httpcore, idna, click, MarkupSafe, python-dotenv, websockets, ReportLab, isodate, pycparser |
| Apache 2.0 | requests, requests-toolbelt, requests-file, python-multipart, opentelemetry-api; cryptography (Apache 2.0 o BSD) |
| Otras permisivas | certifi (MPL 2.0), typing_extensions (PSF 2.0), cffi (MIT-0), Pillow (MIT-CMU), uvloop (Apache 2.0 o MIT) |
| LGPL 3.0 | psycopg y psycopg-binary, para PostgreSQL. Se usan como biblioteca, sin cambios |

La lista exacta, con versiones, sale en un contenedor con
`pip install . pip-licenses && pip-licenses --order=license`.
