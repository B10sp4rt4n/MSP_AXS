# AXS en el celular — primera versión para residentes

Base de integración: `codex/tesoreria-san-luis-piloto` (`60bdb065`).
La app reutiliza `/dashboard/residente`, las autorizaciones vigentes y el QR actual.

## Alcance implementado

- Inicio con vivienda de la cuenta, invitación, presencia y último movimiento.
- Invitaciones pendientes, vigencia de QR y cancelación con confirmación y reintento.
- Entradas y salidas ordenadas por su fecha real; enlace al movimiento desde el aviso.
- Mi vivienda con preferencias de avisos por dispositivo y configuración de cuenta.
- Instalación desde navegador, instrucciones para iPhone y áreas seguras de pantalla.
- Pantalla pública sin conexión. No conserva visitas, identificaciones, tokens ni HTML autenticado en Cache Storage. La consulta y las operaciones requieren internet.
- Push opcional para entradas y salidas, con y sin preregistro, vinculado al destino de tipo vivienda.

Los nombres en notificaciones requieren selección expresa. El permiso del navegador también se pide desde una acción de la persona. Los módulos de Tesorería y Servicios de la base conservan sus rutas y permisos.

## Activación del piloto

1. Desplegar backend y frontend de esta rama al ambiente piloto.
2. Aplicar `migrations/20261210_webpush_app.sql` en CORE como propietario. Es aditiva e idempotente; configura RLS forzado y permisos para `axs_core_app`. El arranque no crea estas tablas.
3. Generar un par VAPID exclusivo del ambiente y guardar los valores como secretos del backend:
   - `AXS_WEB_PUSH_VAPID_PUBLIC_KEY`: clave pública P-256 en base64url.
   - `AXS_WEB_PUSH_VAPID_PRIVATE_KEY`: clave privada DER codificada según pywebpush, o ruta a PEM.
   - `AXS_WEB_PUSH_VAPID_SUBJECT`: contacto válido `mailto:` o URL HTTPS.
   - `AXS_WEB_PUSH_CONDOMINIOS`: identificadores reales permitidos, separados por comas.
   - `AXS_WEB_PUSH_CASAS`: identificadores de viviendas permitidas durante el piloto; al configurarlo, ninguna otra vivienda puede activar avisos ni recibir los pendientes.
   - `AXS_WEB_PUSH_ENABLED=true`, después de migración y configuración.
4. Reiniciar backend para iniciar el worker. Las variables VAPID no se incorporan al bundle: la clave pública se consulta con sesión y permisos.
5. Instalar AXS, iniciar sesión como residente y activar avisos desde Mi vivienda. En iPhone usar la app agregada a pantalla de inicio.

La cuenta de administración conserva su rol y no puede suscribirse como residente. La vivienda proviene de la identidad; no se acepta una casa elegida por el cliente.

## Entrega y recuperación

El registro de acceso y la auditoría se confirman en CORE. La bandeja de avisos se inserta en esa transacción mediante un savepoint: una falla del módulo de avisos no rechaza el acceso. Esta falla queda en el registro técnico para investigación; no se promete recuperar avisos que no lograron encolarse.

El worker procesa pendientes cada cinco segundos, fuera de la petición de caseta. Revalida residente, vivienda y scope antes de cada intento. Usa RLS por condominio y `SKIP LOCKED` para varios workers. Cada movimiento/dispositivo tiene una clave única. La aceptación HTTP se conserva como `accepted`, que significa aceptación del proveedor push, no recepción comprobada en el celular.

Reintenta hasta seis veces dentro de diez minutos. Un 404/410 desactiva el endpoint. Los registros de entrega se depuran después de siete días; las suscripciones se mantienen hasta desactivación. Un resultado de red incierto puede reintentarse: la entrega es al menos una vez y el aviso usa una etiqueta estable para sustituir repeticiones aún visibles. No se promete entrega exactamente una vez ni se usa el aviso para autorizar accesos.

Sólo se admiten endpoints HTTPS de los servicios push de Apple, Google, Mozilla y Microsoft. No se siguen redirecciones. Las claves, endpoints y cuerpos de error no se guardan en el log.

Las horas operativas se conservan en UTC y esta primera vista muestra Ciudad de México, incluyendo los registros históricos UTC sin sufijo de zona.

## Validación

```sh
cd frontend-next
npm ci
npm run build
npm run test:roles
npm run test:treasury
npm run test:app
# Requiere Playwright y Chromium, como las pruebas de navegador existentes.
npm run test:app:browser
```

```sh
TESTING=1 python -m pytest tests/test_webpush_notifications.py tests/test_event_outbox.py tests/test_alexa_notifications.py --no-cov -q
# PostgreSQL desechable con un rol sin SUPERUSER ni BYPASSRLS:
AXS_TEST_POSTGRES_URL=... python -m pytest tests/smoke/test_webpush_postgres.py --no-cov -q
```

Antes de activar para residentes: comprobar instalación y permiso en un iPhone y un Android reales; entrada y salida por QR y captura manual; entrega con pantalla bloqueada, nombre opcional y apertura del movimiento; baja de dispositivo y revocación de vivienda. Registrar hora UTC del movimiento, aceptación del proveedor y observación en el teléfono para medir latencia.

Fuera de esta versión: publicación en tiendas, comunicados comunitarios, estado de cuenta por vivienda, registro de accesos sin internet y recuperación retrospectiva de avisos no encolados.

## Corrección de bitácora operativa · 11 de diciembre de 2026

El guardia registra en CORE de producción (`ep-rough-voice-b5vx4odv`), mientras
la instalación móvil conserva autenticación y suscripciones del piloto. El
histórico vacío del piloto no representaba ausencia de movimientos en caseta.

La consulta de movimientos y el resumen de presencia usan ahora el endpoint
`/visitas/movimientos-residente/{tenant}`. Para la identidad y vivienda
expresamente vinculadas de Pensamientos 36, consulta directamente dos vistas de
producción con el rol `axs_p36_history`. Ese rol solo tiene SELECT en el esquema
`axs_resident_p36`: no lee tablas de visitas/usuarios ni tiene permisos de
escritura. Las vistas limitan residencial, vivienda e identidad, y comprueban el
scope activo de producción en cada consulta. La API también exige el scope
activo del piloto. No se copian visitas, QR, fotografías o contraseñas.

Aplicar `migrations/20261211_resident_p36_history.sql` solo como propietario en
CORE de producción; crear el rol Neon read_only únicamente sobre el esquema
nuevo y establecer `default_transaction_read_only=on`. Configurar exclusivamente
en el backend móvil `AXS_RESIDENT_LIVE_HISTORY_ENABLED=true` y la variable
privada de conexión `AXS_RESIDENT_HISTORY_DATABASE_URL` (psycopg2, endpoint directo
sin `-pooler`, con pool acotado en la aplicación). El despliegue
comprueba endpoint/rol/base exactos y permisos mínimos mediante
`python -m backend.services.resident_live_history`.

El worker existente consulta esa fuente cada cinco segundos. Encola entradas y
salidas por separado, conserva los identificadores estables de entrega y vuelve
a validar autoridad de ambas instancias antes del envío. Los eventos anteriores
a la suscripción o mayores a diez minutos no se reproducen como avisos nuevos.
Las claves VAPID, consentimiento, preferencia de nombre y suscripción Apple se
conservan. La pantalla actualiza al volver al primer plano y cada 30 segundos
mientras está visible. Un fallo de la fuente devuelve 503, nunca un histórico
vacío aparente.

Alcance inicial: consulta de histórico/presencia y avisos del piloto expresamente
vinculado. El enlace de invitaciones descrito a continuación amplía ese alcance.
Esta corrección no cambia la instancia Clerk ni Tesorería.
La operación del guardia sigue independiente de los avisos móviles.

Evidencia inicial con el rol restringido: 25 visitas, 24 entradas y 19 salidas;
SELECT directo de visitas/usuarios y escritura en las vistas denegados. La
recepción física del siguiente movimiento en iPhone requiere observar el
movimiento real; aceptación del proveedor push no equivale a visualización.

## Invitaciones operativas y QR · San Luis

El residente vinculado utiliza ahora `ResidentOperationProxy` para crear,
consultar, recuperar y cancelar invitaciones en la misma base del vigilante.
También consulta las reglas e inbox operativos. El proxy exige identidad,
vivienda y scope vigentes; sólo reenvía rutas y métodos expresamente permitidos
al host fijo `axs-resident-gateway-production.up.railway.app`, conservando el
token Clerk original. No cambia la fuente de otros usuarios ni módulos.

Configurar `AXS_RESIDENT_OPERATIONS_ENABLED=true` y
`AXS_RESIDENT_OPERATIONS_URL=https://axs-resident-gateway-production.up.railway.app`
únicamente después de aprobar y desplegar el gateway operativo. La creación
incluye `operation_id` estable durante los reintentos; el gateway conserva una
sola visita con su QR. Si caseta falla, el proxy devuelve error y nunca genera
un QR en la base aislada. Al habilitarlo no había invitaciones previas de la
vivienda en esa base (cero visitas y pendientes).

Invitaciones incluye «Ver y compartir QR», imagen para compartir desde iPhone y
descarga como alternativa. Cancelar o consumir una invitación impide recuperar
su QR como autorización vigente. Las entradas/salidas siguen siendo registradas
por el vigilante y llegan al histórico y al worker push ya conectados.

El gateway se versiona en `codex/axs-resident-operational-gateway`, con handlers
de la versión realmente operativa. No modifica el despliegue del vigilante ni
aplica sus cambios pendientes de otras tareas. Guía detallada:
`docs/resident-operational-gateway.md` en esa rama.
