# Servicios y recibos: fundamentos AUP S1

Continuación implementada en `docs/SERVICIOS_RECIBOS_S2.md`. Este documento
conserva el alcance y la evidencia de la primera entrega S1.

Primera implementación del diseño del 27 de noviembre de 2026, sobre main
`76bc9d619836f0872241741570fb7974e51d2bf6`. S1 prepara autorización y esquema;
no es una liberación de recibos ni un módulo instalado en sandbox/productivo.

## Alcance implementado

- Configuración por condominio; falta de configuración o `enabled=false` deniega.
- Relaciones temporales propietario, ocupante y autorizado con fuente,
  validador, versión, vigencia y revocación. No se crean roles globales nuevos.
- Expediente común o particular. Un particular tiene un custodio declarado
  mediante una relación específica con vivienda; convivientes y propietario
  no reciben acceso automático a documentos de otro ocupante.
- Concesiones temporales de una acción y propósito exactos, sobre un expediente.
  Se revalidan destinatario, otorgante, scope de origen, vínculo y GOV.
  No se admite delegación en cadena ni compartir a partir de un permiso recibido.
- Decisión interna `decide_service_access`: devuelve autorización, motivo y
  versiones de las políticas aplicadas. No entrega documentos ni concede sesión.
- Migración SQL aditiva y reejecutable, claves compuestas por condominio,
  FORCE RLS y rol runtime con SELECT solamente en las cuatro tablas nuevas.

## Contrato de autorización

El integrador debe obtener `actor_id` de una AUP_SESSION autenticada; nunca del
cuerpo de la solicitud. `relationship_id` y `admin_scope_id` son selectores
no confiables y se verifican en servidor. La decisión no se almacena como un
permiso reutilizable ni como un token de descarga.

Para un expediente particular se exige relación custodio vigente y scope
operativo vigente. Para administrar comunes se exige seleccionar exactamente
un scope ADMIN_CONDOMINIO vigente. GUARDIA, MSP_ADMIN y Authority GLOBAL por
sí solos no conceden lectura documental; una persona con otra relación
legítima puede actuar expresamente bajo ella.

Se necesita una política TENANT activa para cada acción, con límites exactos:
`{"services_enabled": true, "version": 1}`. Una política GLOBAL o genérica no
activa este dominio. Una política ausente, revocada, vencida, futura,
deshabilitada o con límites no soportados deniega. GOV inaccesible deniega.
Las concesiones también requieren política actual de `document.share` y
capacidad directa vigente del otorgante sobre la acción concedida.

No hay lectura común automática para residentes o comité: deben existir
concesiones explícitas; la publicación de versiones comunes pertenece a S4.
La confirmación de pagos particulares queda denegada hasta definir su política
y confirmadores en S3. Los nombres de acciones de pagos/publicación reservan
el contrato; no implementan esas operaciones.

Las vigencias usan inicio inclusivo y fin exclusivo. Los instantes nuevos
requieren zona explícita y se normalizan a UTC, incluso en SQLite. La zona de
presentación por defecto es America/Mexico_City; la UI se implementará en S2.
GOV conserva su formato heredado de timestamp UTC sin zona.

## Integración y migración

Los modelos nuevos están en `backend/db/core/service_models.py`, importados
explícitamente por el servicio y las pruebas. No se exportan desde
`backend.db.core` ni se importan en el arranque actual; esto evita que
`create_all` cree tablas nuevas sin la protección de la migración.

`migrations/20261130_services_s1.sql` se aplica como propietario de CORE primero
en un sandbox aislado. Necesita el rol `axs_core_app` existente. No activa
condominios ni crea relaciones, expedientes o políticas reales. No amplía
permisos sobre visitas, caseta, identificaciones o tablas históricas.

S1 no ofrece API de alta/validación de relaciones, concesión/revocación ni
activación. Tampoco añade UI o lecturas de archivos. Las modificaciones deben
integrarse con auditoría transaccional CORE/outbox antes de exponer APIs en la
siguiente entrega. No se propone operación manual ordinaria por SQL.

## Pruebas y límites

Validación local: 43 pruebas específicas aprobadas. La regresión general
completó 609 aprobadas y 35 omitidas (casos dependientes de PostgreSQL);
después del ajuste final de contexto se repitieron las 43 específicas.

`tests/test_service_access.py` cubre los permisos con datos sintéticos en
SQLite, incluyendo dos condominios, dos ocupantes en la misma vivienda,
propietario, guardia, administrador, MSP y comité; revocación, sustitución de
relación, vigencias, offsets UTC, GOV inaccesible y procedencia contractual.
También comprueba en un proceso independiente que el arranque existente no
registra ni crea las tablas de servicios.

`tests/smoke/test_services_s1_postgres.py` aplica el SQL real dos veces en un
esquema desechable. Utiliza propietario y runtime distintos, runtime sin
membresías ni bypass; comprueba FORCE RLS, claves compuestas, defaults,
privilegios de solo lectura y revocaciones desde otra conexión mientras
permanece abierta la sesión original. El workflow PostgreSQL RLS gate prepara
una base separada y ejecuta estas pruebas antes de las regresiones existentes.

La ejecución local de PostgreSQL está bloqueada por la restricción del entorno
para crear sockets; no se considera aprobada por los resultados SQLite.
No se han modificado bases, usuarios o despliegues reales.

## Siguiente entrega

S2: APIs autenticadas y auditadas para validación de relaciones y expedientes,
versiones de documentos, almacenamiento privado, PDF/JPEG/PNG y vistas Mi
vivienda / Servicios comunes. Antes de admitir archivos se deben integrar los
checks de migración, la autorización por documento/versión y la revalidación
inmediatamente antes de entregar bytes. S3 cubre pagos/aportaciones; S4,
publicación, permisos desde UI y cambio de ocupación.
