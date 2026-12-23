# Pendientes

Lo que se sabe que falta. Los diez fallos que esta lista tenía al publicarse la API se corrigieron en la
[versión 0.2.0](../CHANGELOG.md).

- **Probarla contra el SRI en su ambiente de pruebas.** Hasta hoy, la API entera solo se probó con el SRI
  simulado; la librería sí emitió facturas de prueba autorizadas (2026-10-17 y 2026-12-06). Lo que más
  interesa ver con el SRI de verdad es un rechazado, corregido y reenviado con la misma clave: se hizo
  como dice la ficha técnica 2.34 (secciones 5.10 y 11).
- **La librería va copiada dentro** (`src/sri_docs_ec`). Cuando `sri_docs_ec` sea pública o esté en PyPI, se
  quita la copia y se pide como una dependencia más.
- **Los límites por IP son de cada proceso.** Con varias réplicas, el cupo real se multiplica: póngalos
  también en el proxy ([despliegue](despliegue.md), sección 3).
