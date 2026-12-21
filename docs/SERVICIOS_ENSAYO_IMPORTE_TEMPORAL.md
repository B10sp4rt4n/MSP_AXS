# Ensayo aislado: aviso de 24 horas y lectura de 10 minutos

Validación de API en una base desechable. La opción sólo funciona con `APP_ENV=test`,
las opciones de lectura y revisión activas, y `AXS_SERVICES_AMOUNT_GRANT_DEMO`
limitado a un tenant, emisor, destinatario y SHA-256 del PDF ficticio. No habilitar
en el sandbox compartido, ni aplicar allí la migración del ensayo.

La persona con custodia directa selecciona al destinatario de prueba y emite
un aviso interno durante 24 horas, para la versión vigente y confirmada. Ver
la bandeja no libera la ficha ni inicia un reloj. El destinatario autenticado
debe elegir «Abrir ficha» explícitamente. Desde ese momento tiene 10 minutos,
aunque ese periodo termine después del vencimiento original de la invitación.
Ningún reintento reinicia ninguno de los relojes. No es un permiso de descarga
ni de acceso al expediente: la consulta entrega sólo el periodo, los dos
importes, la moneda y el vencimiento. No se envían correos, enlaces o archivos.

La prueba usa identidades y un PDF ficticios. Debe comprobar que el aviso sin
abrir vence a las 24 horas, que previsualizarlo no activa la ficha, que sólo el
destinatario puede abrirla y que dos aperturas simultáneas no duplican ni
renuevan la ventana. La bitácora distingue aviso interno creado, apertura,
consulta autorizada y rechazo por vencimiento sin copiar datos del recibo.
Abrir o consultar no acredita que alguien leyó o aprobó la ficha. La expiración
bloquea consultas futuras; no borra lo que el destinatario ya vio.
