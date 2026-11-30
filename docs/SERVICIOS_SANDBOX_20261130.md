# Servicios y recibos — ensayo aislado del 30 de noviembre de 2026

## Acceso y alcance

- Interfaz: https://axs-services-frontend-production.up.railway.app/dashboard/servicios
- API: https://axs-services-backend-production.up.railway.app
- Proyecto Railway: AXS Development (`c04faff4-37ba-4df4-a6ce-a4d5d5ff881b`).
- Environment: `5f5b4e0c-c4ce-457c-96a4-b65ebf723354`, llamado `production` por Railway; pertenece exclusivamente al proyecto de desarrollo.
- Backend: `040afe69-4c1c-4729-bf88-6b40d39b236e`.
- Frontend: `602bd91c-e49f-409f-be3d-ad69fccab139`.
- Runner sintético: `26beac03-707b-490f-abaf-dd2d0e423971`, sin dominio, cron ni reinicios automáticos.

El ensayo ARCO existente conserva sus servicios, revisión y base. No se fusionó el PR #123 ni se modificó infraestructura productiva.

## Persistencia y permisos

Rama Neon `axs-services-s2-20261130` (`br-young-bonus-b5qoqxmc`), derivada de `axs-development-20261002`; endpoint `ep-young-cherry-b5d13jph`, compute 0.25 CU con suspensión tras 300 segundos sin actividad. Es una copia del sandbox con registros históricos heredados, no un entorno vacío.

Aplicadas en orden las migraciones `20261130_services_s1.sql` y `20261130_services_s2.sql` en `neondb`, únicamente en la rama nueva. Las ocho tablas nuevas tienen RLS habilitado y forzado, una política de tenant y permisos restringidos para `axs_core_app`. El arranque comprueba el esquema y el rol antes de montar las rutas.

CORE, GOV y EVENT apuntan al endpoint nuevo. Clerk y el almacén privado reutilizan referencias a la configuración de desarrollo. El backend tiene una clave local independiente. CORS permite exclusivamente el origen del frontend nuevo; `/debug/db` está deshabilitado.

El módulo sólo se habilitó para `axs_services_demo_a/b`, con viviendas ficticias 101/202 y cuotas de 100 archivos/100 MiB por comunidad. Las políticas GOV se limitaron a las operaciones implementadas. Los usuarios de prueba tienen scopes y vínculos expresos; las perspectivas de validación requieren autoridad FIRST_TIER de esa comunidad. No se modificaron los roles ni las membresías anteriores de identidades heredadas.

## Revisiones

- Frontend fijado en `87f8f48da324fc3fa6d5ce24f4d56e1703e4c55a`; deployment `538ab4ed-a405-44bc-9a72-8c91b94d5627`, SUCCESS.
- Backend corregido en `64380c16a4837bb5f063a65c90ec4342667c2212`; deployment `91c32bcc-7a51-44f8-ac77-13d920e04877`, SUCCESS. Incluye no-store/nosniff también en rechazos tempranos de los middleware.
- El guard `check-services-development.cjs` exige destino API exacto, claves Clerk test y activación explícita.

## Comprobaciones

- Health de ambos servicios: 200. API sin sesión: 401. Debug de conexiones: 404. La pantalla protegida dirige al inicio de sesión.
- Regresión local del módulo tras la corrección de cabeceras: 35 pruebas aprobadas. Incluye AUPSessionGuard real con rechazo 401 y rechazo por auditoría no disponible 503.
- El runner `scripts/services_sandbox_smoke.ts` usa identidades sintéticas y JWT local de cinco minutos, siempre contra la API y endpoint de este ensayo. Este mecanismo no acredita una sesión Clerk real.
- Ensayo físico terminado: deployment del runner `95a41353-c199-4577-863c-6b3b52b939bb`, resultado PASS, 82 comprobaciones incluyendo salvaguardas. PDF estático ficticio cargado en Blob privado y descargado con SHA-256 idéntico; reintento idempotente, dos versiones conservadas, rechazos 401 sin sesión y 404 ante otro ocupante de la misma vivienda, otra comunidad y administrador común. Un vínculo de prueba fue revocado y su descarga pasó de 200 a 404.
- Hay cuatro objetos de 1,510 bytes adjuntos a tres recibos ficticios, uno común y dos particulares. El recibo común se titula Agua común · Ejemplo ficticio; puede revisarlo una identidad con perspectiva administrativa válida. El particular revocado conserva su historia y no se muestra desde otro vínculo.
- Los 23 hechos de negocio quedaron entregados a EVENT, con 23 event_uid distintos. No se guardaron archivos, importes ni referencias del recibo en la auditoría.
- Runner terminado sin VM activa; `AXS_SERVICES_SMOKE_ENABLED=false` y referencia `AXS_TEST_SECRET` vaciada sin reiniciar. No existe programación automática.
- CI de backend, roles/tipos y navegador general aprobada: https://github.com/B10sp4rt4n/MSP_AXS/actions/runs/46512480058 .
- Gate PostgreSQL aprobado, incluidas migraciones, permisos por columna, concurrencia y recorrido de navegador contra HTTP/PostgreSQL reales: https://github.com/B10sp4rt4n/MSP_AXS/actions/runs/46512480055 .

La prueba manual con Clerk queda pendiente de sesión interactiva y se registra por separado. No interpretar el JWT sintético como una sesión Clerk real.

## Continuación y apagado

Para ensayar: iniciar sesión, elegir Mi vivienda o Servicios comunes, crear un expediente y cargar un PDF/JPEG/PNG con fechas e importe. El recibo ficticio no acredita pago, adeudo ni saldo. Los instantes se almacenan en UTC y se muestran en America/Mexico_City; las fechas de recibo se conservan como DATE.

Desactivar `AXS_SERVICES_ENABLED` y `NEXT_PUBLIC_SERVICES_ENABLED` requiere redesplegar sus servicios. Los servicios están fijados a commits; nuevos commits del PR no se publican automáticamente. No ejecutar borrados ni reinicializar la rama como parte del apagado. Las intenciones huérfanas se atienden mediante el mantenimiento auditado, con su propia política; los documentos adjuntos conservan su historial.
