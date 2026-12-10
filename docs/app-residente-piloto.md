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
