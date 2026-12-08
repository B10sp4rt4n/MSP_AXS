# Ensayo aislado: revisar el importe durante un minuto

Validación de API en una base desechable. La opción sólo funciona con `APP_ENV=test`,
las opciones de lectura y revisión activas, y `AXS_SERVICES_AMOUNT_GRANT_DEMO`
limitado a un tenant, emisor, destinatario y SHA-256 del PDF ficticio. No habilitar
en el sandbox compartido, ni aplicar allí la migración del ensayo.

La persona con custodia directa selecciona al destinatario de prueba y emite un
permiso para la versión vigente y confirmada. Una segunda solicitud con el mismo
identificador no reinicia el reloj. No es un permiso de descarga ni de acceso al
expediente: la API entrega únicamente el periodo, los dos importes, la moneda y
los datos mínimos del permiso. No hay envío de enlaces o archivos.

La prueba usa identidades y un PDF ficticios. Debe aceptar una consulta del
destinatario justo antes de los 60 segundos, negarla al llegar al límite y negar
la misma solicitud con otra identidad. La bitácora registra emisión, consulta
autorizada y rechazo por vencimiento sin copiar datos del recibo. La expiración
bloquea consultas futuras; no borra lo que el destinatario ya vio.
