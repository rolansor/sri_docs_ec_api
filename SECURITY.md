# Seguridad

## Cómo avisar de un fallo

Use el aviso privado de GitHub: pestaña **Security**, «Report a vulnerability». Diga cómo se reproduce
(versión, configuración, petición) y qué impacto ve. No abra un *issue* público con los detalles hasta
que haya una corrección. Solo la rama `main` recibe correcciones.

## Qué protege y qué no

- Los certificados `.p12`, sus claves, las contraseñas de correo y los secretos de webhook se guardan
  cifrados con `SRI_DOCS_EC_MASTER_KEY` (Fernet). Sin esa clave no se pueden leer; con ella, sí:
  protéjala como a la base de datos.
- Los secretos de los clientes se guardan como PBKDF2-SHA256 y nunca se vuelven a mostrar.
- La API no cifra el tráfico: en producción va detrás de TLS ([despliegue](docs/despliegue.md)).
- Lo que no pide credenciales (leer un XML, validar, catálogos) y los intentos con credenciales malas
  tienen un límite por IP, en memoria y por proceso. No sustituye a un límite en el proxy.
- Los webhooks y el correo solo van a direcciones públicas, salvo las que autorice quien opera la API
  (`SRI_DOCS_EC_DESTINOS_INTERNOS`), y los webhooks no siguen redirecciones. Aun así, el servidor se
  conecta a direcciones que eligen sus clientes.
- La firma usa RSA-SHA1 porque es lo que valida el SRI. Cambiará cuando el SRI lo exija.

Lo que falta en seguridad está dicho en [docs/pendientes.md](docs/pendientes.md).
