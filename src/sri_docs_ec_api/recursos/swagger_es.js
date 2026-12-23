/* Traduce al español los textos fijos de Swagger UI (la herramienta de /docs viene solo en inglés).
 * Se inyecta al final de la página /docs. Observa el DOM y reemplaza los textos conocidos. */
(function () {
  "use strict";
  const T = {
    "Authorize": "Autorizar",
    "Authorized": "Autorizado",
    "Available authorizations": "Autorizaciones disponibles",
    "Close": "Cerrar",
    "Logout": "Salir",
    "Scopes are used to grant an application different levels of access to data on behalf of the end user. Each API may declare one or more scopes.": "Los permisos (scopes) definen qué puede hacer una aplicación con la API en nombre del usuario.",
    "API requires the following scopes. Select which ones you want to grant to Swagger UI.": "Marque los permisos que quiere usar en esta página de pruebas (normalmente todos).",
    "Scopes:": "Permisos:",
    "select all": "todos",
    "select none": "ninguno",
    "Token URL:": "URL del token:",
    "Flow:": "Flujo:",
    "client_id:": "Usuario de la API (client_id):",
    "client_secret:": "Clave de la API (client_secret):",
    "Name:": "Nombre:",
    "In:": "En:",
    "Value:": "Valor:",
    "Try it out": "Probar",
    "Try it out ": "Probar",
    "Cancel": "Cancelar",
    "Execute": "Ejecutar",
    "Clear": "Limpiar",
    "Reset": "Restablecer",
    "Parameters": "Parámetros",
    "No parameters": "Sin parámetros",
    "Request body": "Cuerpo de la petición",
    "Request URL": "URL de la petición",
    "Responses": "Respuestas",
    "Response body": "Cuerpo de la respuesta",
    "Response headers": "Cabeceras de la respuesta",
    "Server response": "Respuesta del servidor",
    "Code": "Código",
    "Description": "Descripción",
    "Links": "Enlaces",
    "No links": "Sin enlaces",
    "Media type": "Tipo de contenido",
    "Media Type": "Tipo de contenido",
    "Controls Accept header.": "Formato que se pide al servidor.",
    "Example Value": "Ejemplo",
    "Schema": "Estructura",
    "Schemas": "Estructuras de datos",
    "Download": "Descargar",
    "Download file": "Descargar archivo",
    "Loading...": "Cargando...",
    "Expand all": "Expandir todo",
    "Collapse all": "Contraer todo",
    "Filter by tag": "Filtrar por sección",
    "required": "obligatorio",
    "Required": "Obligatorio",
    "default": "por defecto",
    "string": "texto",
    "integer": "número entero",
    "number": "número",
    "boolean": "sí/no",
    "array": "lista",
    "object": "objeto",
    "Default response": "Respuesta por defecto",
    "Successful Response": "Respuesta correcta",
    "Validation Error": "Error de validación",
    "Not found": "No encontrado",
    "Error: ": "Error: ",
    "Undocumented": "Sin documentar",
    "Failed to fetch.": "No se pudo conectar con el servidor.",
    "Possible Reasons:": "Causas posibles:",
    "CORS": "CORS",
    "Network Failure": "Fallo de red",
    "URL scheme must be \"http\" or \"https\" for CORS request.": "La URL debe empezar por http o https.",
    "Request duration": "Duración",
    "Auth": "Autenticación",
    "Select a definition": "Seleccione una definición",
  };

  function traducirNodo(nodo) {
    const original = nodo.nodeValue;
    const limpio = original.trim();
    if (!limpio) return;
    const nuevo = T[limpio];
    if (nuevo !== undefined && nuevo !== limpio) {
      nodo.nodeValue = original.replace(limpio, nuevo);
    }
  }

  function traducir(raiz) {
    const recorrido = document.createTreeWalker(raiz, NodeFilter.SHOW_TEXT);
    let nodo;
    while ((nodo = recorrido.nextNode())) {
      const padre = nodo.parentNode;
      if (padre && (padre.tagName === "SCRIPT" || padre.tagName === "STYLE" || padre.tagName === "CODE" || padre.tagName === "PRE")) continue;
      traducirNodo(nodo);
    }
    raiz.querySelectorAll ? raiz.querySelectorAll("[placeholder], [title]").forEach((el) => {
      ["placeholder", "title"].forEach((attr) => {
        const v = el.getAttribute(attr);
        if (v && T[v.trim()]) el.setAttribute(attr, T[v.trim()]);
      });
    }) : null;
  }

  function arrancar() {
    traducir(document.body);
    const observador = new MutationObserver((cambios) => {
      for (const c of cambios) {
        if (c.type === "characterData") traducirNodo(c.target);
        c.addedNodes.forEach((n) => {
          if (n.nodeType === Node.TEXT_NODE) traducirNodo(n);
          else if (n.nodeType === Node.ELEMENT_NODE) traducir(n);
        });
      }
    });
    observador.observe(document.body, { childList: true, subtree: true, characterData: true });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", arrancar);
  else arrancar();
})();
