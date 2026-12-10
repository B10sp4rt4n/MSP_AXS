# Visitas sin prerregistro: identificación antes de la entrada

El formulario de caseta ya no crea una entrada inmediata. Guarda una visita
pendiente, ofrece la captura privada de frente y reverso y conserva el mismo
registro hasta confirmar la entrada. Capturar la identificación no autoriza la
visita. La autorización del residente o administración sigue las reglas vigentes.

## Recorrido

1. Caseta elige destino y registra nombre, tipo, propósito y placa cuando aplique.
2. `POST /visitas/pendiente/{condominio_id}` guarda la visita sin autorización,
   QR ni hora de entrada. Cada intento conserva un UUID y cuerpo estables.
3. La pantalla abre la identificación. Permite vista previa, repetir fotos y
   reintentar el guardado con el mismo identificador de captura.
4. Si se exige autorización, caseta la solicita sobre esta misma visita. Una
   solicitud que espera respuesta también permite abrir la captura desde caseta.
5. Con reglas, permiso y evidencia comprobados, caseta confirma la entrada.
   Si se pierde la respuesta, consulta el estado antes de permitir otro intento.

Cerrar y abrir el panel de identificación conserva las capturas en esa pantalla.
Al recargar o abandonar la página, las fotos que aún no se hayan guardado deben
capturarse otra vez; la visita pendiente y las fotos guardadas se recuperan por
su registro. No se guardan fotografías ni tokens en almacenamiento del navegador.

## Exigencia por residencial

Reglas de acceso incorpora `exigir_identificacion_sin_preregistro`, inicialmente
`false` para conservar la configuración de residenciales existentes. Al activarlo,
el servidor exige las dos fotos privadas, vinculadas a la visita y a una misma
captura, antes de una entrada sin QR. Rechaza evidencia retirada o vencida y la
ruta antigua de entrada inmediata, que no permite adjuntar evidencia previamente.
La regla de fotos se aplica a todas las entradas sin QR, independientemente del
filtro de tipos de las reglas de propósito y autorización.

La carga usa el almacenamiento privado y la conservación existentes. Se requiere
`AXS_ID_PHOTOS_ENABLED=true` y un `BLOB_READ_WRITE_TOKEN` privado válido. No se
añaden tablas, columnas ni credenciales.

Para activar en San Luis: desplegar primero backend y frontend compatibles;
después, leer las reglas completas del residencial, conservar todos sus valores y
activar esta opción. No enviar un cuerpo parcial al PUT de reglas: los campos
omitidos toman sus valores predeterminados. Conservar el JSON previo para una
reversión. Antes de volver a un backend anterior, restaurar las reglas sin esta
clave nueva; el esquema anterior rechaza claves desconocidas.

## Verificación local del 10 de diciembre de 2026

- Suite Python de la base `636d872`: 576 aprobadas y 26 omitidas por requerir
  PostgreSQL independiente. Incluye diez casos nuevos HTTP de caseta.
- Suite frontend de roles y operación: 34 aprobadas; solicitudes: 5 aprobadas.
- TypeScript, ESLint de archivos modificados y build Next: aprobados.
- Chromium real con transporte simulado: recorrido nuevo de caseta en viewport
  móvil, regresión de operación de caseta y solicitudes remotas aprobados.
- Las imágenes y usuarios de las pruebas son sintéticos; el almacenamiento es
  simulado. No acredita cámara física, Clerk real, Blob real ni concurrencia
  PostgreSQL para este cambio.

La revisión de Railway encontró el backend residencial productivo fijado en
`ab5e02a6944e87bb2b557ca90a12208447e841a2`, fuera de main. Los diez archivos
preexistentes de aplicación modificados aquí son idénticos en ambas bases. Una
publicación debe incorporar esta corrección preservando el resto de esa rama;
no sustituir el backend integrado por main. Esta entrega no modifica servicios,
reglas ni datos remotos y no declara la corrección activa en el portal.

El frontend productivo de Vercel (`frontend-next`, dominio `app.axs-mx.com`) sigue
main en `636d8723d62cee7221770b47df0e8f8e1f1bd4d4`. Esta variante del cambio parte
del backend integrado `ab5e02a`, preservando sus archivos corporativos y sus
pruebas. La nueva ruta de caseta se incorporó a la matriz de rechazo de modalidad,
con sus ocho combinaciones de autoridad/estado.

En esta variante se validaron 1,282 casos Python únicos y se omitieron 97 que
requieren PostgreSQL. La ejecución inicial encontró la ruta nueva ausente de la
matriz de cobertura; después de añadirla, se aprobaron 434 pruebas de esa matriz
y bitácora y las ocho pruebas restantes de privacidad/Alexa. El código de
aplicación no cambió entre ambas ejecuciones. TypeScript, ESLint, build y el
recorrido móvil de caseta también aprobaron sobre esta base integrada.
