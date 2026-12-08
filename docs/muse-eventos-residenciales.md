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

El vínculo **no se crea desde un teléfono declarado, desde un archivo de GitHub ni
desde una conversación no autenticada**. Este candidato aún no implementa el
enrolamiento autenticado de AXS ni la comprobación del canal. No se debe insertar
una vinculación ni habilitar el publicador hasta tener ese procedimiento verificado.

La migración candidata activa y fuerza RLS por condominio, y aplica la relación
vínculo/condominio también como llave foránea compuesta. El publicador selecciona
un único vínculo configurado, incluso si hay otros residentes en el mismo tenant.
La app no recibe permisos para crear o modificar vínculos desde la migración.
Una exploración de más de 10,000 eventos en la ventana falla cerrada; hay que
revisar capacidad o paginación antes de usarla con cargas mayores.

Cada evento admisible produce una fila única por vínculo y evento. El publicador
crea un cambio de `trigger-probe.json` por aviso, con identificador opaco, texto
genérico, expiración y sin acciones de negocio. No envía nombre, número de casa,
visitante, QR, identificador original de visita, credencial ni teléfono. El
repositorio privado conserva el historial de commits y sus horarios: aunque el
contenido sea genérico, eso permite observar que ocurrió una actualización.

Antes de escribir, se vuelve a comprobar la residencia y vigencia. Muse puede
leer el commit más tarde: una solicitud podría resolverse entre la publicación
y la lectura. Por eso el texto sólo avisa que hubo una actualización e indica
consultar AXS, sin afirmar que alguien continúa esperando. Muse debe ignorar
avisos vencidos; la decisión y el registro físico permanecen en AXS.

## Transporte y estados

- `queued`: capturado y pendiente; aún no se publicó.
- `publishing`: un worker reclamó el aviso y puede estar intentando el cambio.
- `published`: GitHub devolvió el commit; **no es confirmación de WhatsApp**.
- `uncertain`: se perdió la respuesta o el worker se interrumpió; no se reintenta
  automáticamente. Hay que conciliar el identificador con los commits.
- `blocked`, `suppressed` y `expired`: requiere intervención o dejó de ser válido.

Un conflicto HTTP 409 de GitHub se puede reintentar porque rechazó la escritura.
Una respuesta perdida después de un PUT no se vuelve a enviar a ciegas. Esto
evita convertir una entrega incierta en un segundo aviso; también significa que
un evento incierto puede necesitar conciliación para no quedar sin publicar.
No hay mecanismo implementado de acuse de Muse, ni prueba de deduplicación o de
entrega efectiva en el teléfono. La capacidad de vigilar varios commits durante
48 horas fue declarada por Muse, pero aún no se ha observado de extremo a extremo.

Los dos interruptores se configuran separadamente:

```dotenv
AXS_MUSE_SOURCE_ENABLED=false
AXS_MUSE_SOURCE_TENANTS=
AXS_MUSE_PUBLISH_ENABLED=false
AXS_MUSE_PUBLISH_TENANT=
AXS_MUSE_PUBLISH_BINDING=
AXS_MUSE_GITHUB_REPO=
AXS_MUSE_GITHUB_BRANCH=
AXS_MUSE_GITHUB_TOKEN=
```

El token tiene que limitarse al repositorio privado y permisos de contenido
necesarios; debe guardarse como secreto del runtime, nunca en Git ni en mensajes.
No se incluyen credenciales ni identificadores de la vivienda del piloto aquí.
Las ventanas de AXS y Muse deben coordinarse usando un commit base anterior al
primer aviso, para que los eventos entre el arranque del publicador y la primera
consulta no se pierdan.

## Comprobaciones pendientes antes de activar

1. Acreditar enrolamiento autenticado, consentimiento, control del canal y baja.
2. Ejecutar la migración y las pruebas RLS con rol sin bypass en un entorno aislado.
3. Verificar el commit desplegado, un secreto de GitHub limitado y la configuración
   de un solo vínculo, sin usar datos de otra vivienda.
4. Muse debe confirmar la vigilancia de los commits del archivo, expiración y
   deduplicación, sin ventana nocturna, durante 48 horas.
5. Probar varios eventos reales con autorización y cotejar los identificadores
   de publicación y mensajes recibidos. Verificar un evento de otra vivienda y
   revocación sin entregar contenido. Registrar únicamente el resultado mínimo.

El intervalo de sondeo declarado por Muse es de un minuto y puede tener retrasos;
no equivale a webhook ni garantiza tiempos de respuesta para abrir una puerta.
La preparación por sí sola no cambia producción, no crea una vinculación y no
prueba envío o entrega.
