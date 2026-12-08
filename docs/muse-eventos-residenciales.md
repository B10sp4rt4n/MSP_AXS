# Fuente de eventos para el piloto residencial con Muse

## Estado

Este candidato prepara una cola separada y un publicador para un piloto de hasta
48 horas. Está apagado por defecto. **Todavía no es un vínculo activo ni acredita
que Muse o WhatsApp hayan recibido ningún aviso real.** No crea una cuenta de
WhatsApp, no manda invitaciones y no toma decisiones de acceso.

Se basa en el outbox de auditoría existente de CORE, no en las marcas `delivered_at`
del envío interno a EVENT: esa marca no significa entrega por WhatsApp. Los eventos
anteriores al inicio de una vinculación no se reproducen automáticamente. El
candidato observa eventos de las entidades `visita`, `qr` y `solicitud_acceso`
que tienen una relación verificable con una visita y una vivienda. Otros dominios
o eventos que no identifican inequívocamente el destino no están cubiertos.

## Alcance, seguridad y vencimiento

La tabla de vínculo requiere residente, condominio y vivienda vigentes, aceptación,
verificación de canal y una ventana de hasta 48 horas. Se revalidan el vínculo,
residencia, alcance y destino al preparar y antes de publicar cada aviso. Una
solicitud sólo se prepara si sigue pendiente y vigente y el residente figuraba
entre sus destinatarios. Revocar o cambiar de vivienda impide preparar avisos
nuevos; ya no hay retractación posible de un aviso publicado o entregado.

El vínculo no se crea desde un teléfono declarado. El residente inicia el proceso
con su sesión de AXS y acepta expresamente; el sistema publica un código temporal
en el repositorio privado para que Muse se lo envíe por WhatsApp. El residente
introduce el código en AXS para completar el vínculo. El código tiene diez minutos
de vigencia, cinco intentos y un hash HMAC en CORE; el historial privado de GitHub
conserva el código publicado incluso después de que vence. El control operativo
es un piloto para un único residente/vivienda configurados explícitamente.

El código que introduce el residente acredita que obtuvo el secreto publicado y
controla una sesión AXS válida. No prueba por sí mismo que WhatsApp entregó el
mensaje: el usuario debe confirmar que efectivamente lo recibió en ese canal.
Queda pendiente probar el recorrido completo con Muse y la sesión real.

La migración candidata activa y fuerza RLS por condominio, y aplica la relación
vínculo/condominio también como llave foránea compuesta. El publicador selecciona
un único vínculo configurado, incluso si hay otros residentes en el mismo tenant.
La app sólo modifica los campos necesarios mediante las rutas autenticadas.
Una exploración de más de 10,000 eventos en la ventana falla cerrada; hay que
revisar capacidad o paginación antes de usarla con cargas mayores.

Cada evento admisible produce una fila única por vínculo y evento. El publicador
crea un cambio de `trigger-probe.json` por aviso, con identificador opaco,
expiración y sin acciones de negocio. Por defecto el mensaje es genérico y no
contiene el nombre de la visita. Si se activa explícitamente
`AXS_MUSE_INCLUDE_VISITOR_NAME`, incluye el nombre registrado, el tipo de
movimiento y la hora de Ciudad de México; exige una autorización específica del
residente para compartir esos datos con Muse a través de GitHub. No publica la
dirección, QR, identificador original de visita, credencial ni teléfono.

El repositorio privado conserva el historial de commits: en la modalidad con
nombre, el nombre y la hora permanecen en ese historial incluso después de que
el aviso caduque o se sobrescriba. El nombre proviene del registro vigente de la
visita y se vuelve a verificar antes de publicar; el sistema no lo inventa.

Antes de escribir, se vuelve a comprobar la residencia y vigencia. Muse puede
leer el commit más tarde: una solicitud podría resolverse entre la publicación
y la lectura. Por eso el texto identifica que se registró una solicitud e indica
consultar AXS, sin afirmar que alguien continúa esperando. Muse debe ignorar
avisos vencidos; la decisión y el registro físico permanecen en AXS.

## Transporte y estados

- `queued`: capturado y pendiente; aún no se publicó.
- `publishing`: un worker reclamó el aviso y puede estar intentando el cambio.
- `published`: GitHub devolvió el commit; **no es confirmación de WhatsApp**.
- `uncertain`: se perdió la respuesta o el worker se interrumpió. Se busca
  evidencia positiva en el historial de GitHub, sin volver a publicar.
- `blocked`, `suppressed` y `expired`: requiere intervención o dejó de ser válido.

Un conflicto HTTP 409 de GitHub se puede reintentar porque rechazó la escritura.
Un timeout, 408, 429, 5xx o rate limit explícito de GitHub durante el GET previo
se vuelve a encolar: no hubo PUT. Se usan hasta ocho intentos con espera creciente
de 30 a 300 segundos, respetando Retry-After/fin del límite y la vigencia.
Un rate limit sin ese dato espera al menos un minuto; la pausa se conserva en
CORE y se comparte entre los avisos del vínculo durante los ciclos del worker.
401/403 sin indicación de rate limit, 404 y controles inválidos siguen blocked.
Los avisos bloqueados por versiones anteriores requieren revisión: no se puede
inferir su causa temporal a partir del antiguo error genérico.

Una respuesta perdida después de un PUT no se vuelve a enviar a ciegas. Se
conserva uncertain y se hace una conciliación de sólo lectura, como máximo un
aviso por ciclo y no antes de su next_attempt_at. La consulta empieza alrededor
del intento, examina hasta tres páginas de diez versiones y fija las páginas
posteriores al primer commit obtenido. Sólo una coincidencia positiva del
event_id y el contrato de control permite registrar published sin otro PUT.
La ausencia de coincidencia o un fallo de lectura conservan uncertain y una
espera de diez minutos (o más si el servidor lo exige), hasta vencer la ventana.
No se interpreta agotar páginas como prueba de que no hubo publicación.
En una conciliación positiva, published_at es la fecha del commit, a precisión
de segundos, y error_code=reconciled_from_history distingue ese origen de la
confirmación normal del PUT. Esto todavía no acredita recepción de WhatsApp.
No hay mecanismo implementado de acuse de Muse. En el piloto se observaron tres
eventos reales publicados en commits distintos y el residente confirmó que los
avisos llegaron al chat; eso no demuestra que la vigilancia dure 48 horas ni
garantiza la entrega de eventos posteriores.

Los dos interruptores se configuran separadamente:

```dotenv
AXS_MUSE_SOURCE_ENABLED=false
AXS_MUSE_SOURCE_TENANTS=
AXS_MUSE_PUBLISH_ENABLED=false
AXS_MUSE_PUBLISH_TENANT=
AXS_MUSE_PUBLISH_BINDING=
AXS_MUSE_PAIRING_ENABLED=false
AXS_MUSE_PAIRING_USER=
AXS_MUSE_PAIRING_HOME=
AXS_MUSE_WATCHER_UNTIL=
AXS_MUSE_GITHUB_REPO=
AXS_MUSE_GITHUB_BRANCH=
AXS_MUSE_GITHUB_TOKEN=
AXS_MUSE_INCLUDE_VISITOR_NAME=false
```

El token tiene que limitarse al repositorio privado y permisos de contenido
necesarios; debe guardarse como secreto del runtime, nunca en Git ni en mensajes.
No se incluyen credenciales ni identificadores de la vivienda del piloto aquí.
Las ventanas de AXS y Muse deben coordinarse usando un commit base anterior al
primer aviso. `AXS_MUSE_WATCHER_UNTIL` contiene el fin confirmado por Muse con
zona horaria; el vínculo termina en el menor de ese límite y 48 horas desde la
confirmación. Así no permanece activo después de que termine la vigilancia.

## Comprobaciones pendientes antes de activar

1. Probar el enrolamiento autenticado, el código recibido, el consentimiento y la baja.
2. Ejecutar la migración y las pruebas RLS con rol sin bypass en un entorno aislado.
3. Verificar el commit desplegado, un secreto de GitHub limitado y la configuración
   de un solo vínculo, sin usar datos de otra vivienda.
4. Muse debe confirmar la vigilancia de los commits del archivo, expiración y
   deduplicación, sin ventana nocturna, durante 48 horas.
5. Probar varios eventos reales con autorización y cotejar los identificadores
   de publicación y mensajes recibidos. Verificar un evento de otra vivienda y
   revocación sin entregar contenido. Registrar únicamente el resultado mínimo.
6. Antes de activar nombres, obtener consentimiento explícito sobre el envío y
   la persistencia en el historial privado del repositorio.

El intervalo de sondeo declarado por Muse es de un minuto y puede tener retrasos;
no equivale a webhook ni garantiza tiempos de respuesta para abrir una puerta.
La preparación por sí sola no cambia producción, no crea una vinculación y no
prueba envío o entrega.
