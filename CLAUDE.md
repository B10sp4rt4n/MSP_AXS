# CLAUDE.md — MSP_AXS

Contexto persistente del proyecto para trabajar con Claude Code (o cualquier
colaborador nuevo) sin depender de la memoria de una sesión o de un Codespace
específico. Si algo relevante cambia, se actualiza este archivo **antes** de
cerrar la tarea (ver regla al final).

## Retoma de Servicios y recibos — 2026-12-07

Guía vigente para retomar el ensayo S2: `docs/SERVICIOS_RETOMA_20261207.md`.
Se verificaron salud HTTP, servicios dedicados y configuración de acceso en
Neon/GOV; sigue pendiente la prueba interactiva Clerk y de las pantallas con
Salvador. El ensayo y las revisiones desplegadas conservan su estado del 30-nov;
esta preparación añade documentación y no libera ni modifica producción.

## Qué es esto

AX-S MSP: sistema de control de acceso para condominios/fraccionamientos,
operado por un MSP (Managed Service Provider / administrador multi-condominio).
Guardias registran visitas (entrada/salida), capturan evidencia fotográfica, y
generan/validan códigos QR de preregistro. Es **multi-tenant**: un mismo MSP
administra varios condominios (tenants), y cada usuario tiene scopes de acceso
por tenant.

**Etapa actual: beta / preparación de piloto.** Hay commits recientes de
"FASE 1/2/2.5" de un piloto y un README orientado a inversionistas — trátalo
como software en validación, no como producto maduro. Hay abundante
documentación histórica en `docs/` (70+ archivos) y en la raíz (`PLAN_30_DIAS.md`,
`BACKLOG_ISSUES.md`, `ESTADO_SISTEMA.md`, etc.) escrita en distintos momentos;
este archivo es la fuente de verdad más reciente y más corta — en caso de
conflicto, confía en el código y en este archivo antes que en esos documentos.

## Stack real (verificado en código, no asumido)

- **Backend**: FastAPI (`backend/main.py`), servido con **uvicorn**
  (`Procfile`, `Makefile`). No hay Hypercorn en este repo.
- **ORM**: SQLAlchemy 2.x. **No hay Alembic** — las migraciones son scripts
  `.sql` a mano en `database/*.sql` y `scripts/migrate_*.py`, aplicados
  manualmente. Las tablas también se auto-crean vía `Base.metadata.create_all()`
  al arrancar la app (ver `backend/main.py`).
- **Frontend servido en producción**: HTML/JS estático en `backend/static/`
  (`index.html`, `admin.html`), montado por FastAPI en `/` y `/static`.
  **No hay Streamlit en este repo.** Existe además `frontend/src/*.jsx`
  (React) pero sin `package.json` ni build config — es un scaffold
  incompleto/huérfano, no lo que se despliega hoy.
- **Auth**: JWT (HS256, `python-jose`), password hashing con `bcrypt`/`passlib`.
- **DB en producción**: Postgres en **Neon** (canónico). **DB local/offline**:
  SQLite (fallback automático cuando no hay `DATABASE_*_URL` en el entorno).
  No existe una variable `USE_SQLITE`; el modo SQLite se activa simplemente
  por *ausencia* de las variables Postgres (ver sección Arquitectura AUP).
- **Multi-tenant**: `tenant_id` / `condominio_id`, con scopes por usuario
  (`UserTenantScope`) y, en Postgres, Row-Level Security vía
  `SET app.tenant_id` (`backend/core/tenant/context.py`). En SQLite no hay RLS
  real — el aislamiento depende solo de la validación de scope en código.
- **Tests**: pytest + pytest-cov, SQLite en memoria. CI en
  `.github/workflows/tests.yml` (falla si cobertura < 40%).

## Arquitectura: AUP (SESSION → SCOPE → EVENT → GOV)

El sistema se piensa como una "memoria declarada" con 4 dominios, cada uno con
su propia base de datos/engine SQLAlchemy independiente:

| Dominio | Pregunta que responde | Engine / env var | Módulo |
|---|---|---|---|
| **AUP_CORE** | ¿Quién eres y hasta dónde llegas? (identidad, condominios, visitas, scopes) | `DATABASE_CORE_URL` | `backend/db/core/` |
| **AUP_EVENT** | ¿Qué ocurrió realmente? (log inmutable, append-only) | `DATABASE_EVENT_URL` | `backend/db/event/` |
| **AUP_GOV** | ¿Por qué se permitió o negó? (políticas, autoridades, delegaciones) | `DATABASE_GOV_URL` | `backend/db/gov/` |
| **AUP_SESSION** | JWT: quién está autenticado ahora | — (stateless, `SECRET_KEY`) | `backend/core/auth/` |

Si cada `DATABASE_*_URL` no está definida, cada engine cae a su propio SQLite
local (`axs_core.db`, `axs_event.db`, `axs_gov.db`) — no a un único archivo
compartido. Axioma declarado en el código: si AUP_GOV falla, el sistema debe
denegar por defecto (deny by default).

Middleware global `AUPSessionGuard` (`backend/core/aup_runtime_blocks.py`):
bloquea cualquier request que no tenga una AUP_SESSION válida, salvo rutas
públicas explícitas (`/`, `/auth/login`, health checks).

### ⚠️ Deuda de arquitectura conocida: modelos duplicados

Existe **un modelo legacy monolítico** en `backend/db/models.py` (una sola
`Base`/engine, ligado a `DATABASE_URL` vía `backend/core/config.py`) que
convive con los modelos nuevos separados por dominio
(`backend/db/core/models.py`, `db/event/models.py`, `db/gov/models.py`).
Varios módulos "nuevos" (`core/security.py`, `core/tenant/context.py`,
`core/scope/validator.py`, `core/meta/*`, `routers/visitas_router.py`,
`routers/meta.py`) siguen importando clases (`Usuario`, `AccessLevel`, etc.)
desde el `db/models.py` legacy, no desde `db/core/models.py`, aunque las
sesiones de DB que usan (`get_db`/`get_core_db`) sí apuntan al engine
`AUP_CORE`. Funciona porque los nombres de tabla coinciden, pero son **dos
definiciones Python independientes del mismo esquema** con riesgo real de
divergencia silenciosa. También existe `backend/db/models_DEPRECATED.py`
(no usado, candidato a borrar). No lo he tocado — es un refactor no trivial,
no un fix de una línea. Cuando se aborde, documentar la decisión aquí.

## Endpoints — estado real

Prefijo `/auth` (`auth_router.py`) — **público, implementado**:
- `POST /auth/login` — crea AUP_SESSION (JWT), registra evento en AUP_EVENT.

Protegidos (requieren `Authorization: Bearer <token>`, guard global):
- `/msps` (`msp_router.py`) — GET/POST — implementado.
- `/condominios` (`condominios_router.py`) — GET/POST, `/{id}/casas` GET/POST —
  implementado, con gobierno (GOV) integrado.
- `/visitas` (`visitas_router.py`) — implementado, con deuda conocida:
  - `POST /visitas/{condominio_id}` — vigente.
  - `POST /visitas/` — **deprecated** (`deprecated=True` en el decorador),
    mantener solo por compatibilidad.
  - `GET /visitas/mis-visitas/{condominio_id}`, `GET /visitas/condominio/{condominio_id}`,
    `GET /visitas/{visita_id}` — el propio archivo los marca como
    **"PENDIENTE"/"migración desde `verificar_rol` deprecado"** en sus
    comentarios de cabecera; revisar antes de asumir que están 100% migrados
    al sistema AUP nuevo.
- `/qr` (`qr_router.py`) — `POST /qr/generar/{visita_id}`, `GET /qr/validar/{visita_id}/{token}` — implementado.
- `/qr` (`canario_router.py`, mismo prefijo, router "canario" de demostración AUP) — implementado, es un flujo de referencia/demo, no el flujo de producción de QR.
- `/evidencias` (`evidencias_router.py`) — **este es el que está montado en `main.py`**. Solo tiene `POST /evidencias/entrada/{visita_id}`, guarda archivos en filesystem local (`backend/services/evidencia_service.py`, `UPLOAD_DIR`).
- `/preregistro` (`preregistro_router.py`) — `POST /preregistro/crear`, `GET /preregistro/qr/{visita_id}` — implementado.
- `/meta` (`backend/routers/meta.py`) — API de asignaciones del "dominio meta-operativo". **Existe y está completa (340 líneas)** pero **no está montada**: el import en `backend/main.py`/`backend/routers/__init__.py` está comentado porque originalmente se buscaba un archivo `meta_router.py` que no existe (el archivo real se llama `meta.py`). Si se decide activarlo, hay que corregir el nombre del import, no solo descomentarlo.

No montado / código muerto o alternativo (no confundir con lo anterior):
- `backend/routers/evidencias_router_cloudinary.py` (412 líneas) — versión
  alternativa de evidencias que sube a Cloudinary en vez de filesystem local
  (`POST entrada/salida`, `GET visita/{id}`, thumbnails, `DELETE`). **No está
  importada en `backend/routers/__init__.py` ni en `main.py`.** El servicio
  activo (`evidencia_service.py`) sí tiene un flag `USE_CLOUDINARY` (default
  `true`) pero el router que se ejecuta hoy es el de filesystem local. Antes
  de tocar evidencias, confirmar cuál de los dos caminos es el vigente.

## Cómo levantar el proyecto en local

```bash
pip install -r requirements.txt
pre-commit install          # opcional, o: make install

cp .env.example .env        # editar valores reales
# Sin ninguna DATABASE_*_URL definida, cada dominio AUP cae a su propio
# SQLite local (axs_core.db, axs_event.db, axs_gov.db) — no se necesita
# Postgres para desarrollar.

make dev                    # uvicorn backend.main:app --reload --port 8000
# o: uvicorn backend.main:app --reload
```

- Salud: `GET /health`. Debug de conexión DB: `GET /debug/db`.
- Login de prueba (ver `ESTADO_SISTEMA.md` / seeds en `backend/scripts/`):
  usuarios de ejemplo se crean con `backend/scripts/seed_*.py` — no hay
  usuario hardcodeado en el arranque, hay que correr un seed script primero
  en una DB nueva.

Tests:
```bash
make test        # pytest tests/ -v
make coverage     # con reporte HTML en htmlcov/
```
Los tests usan SQLite en memoria (`tests/conftest.py`), no requieren Neon.

## Variables de entorno

Ver `.env.example` (regenerado a partir de un grep real de `os.getenv(...)`
en el código — no inventado). Resumen de las que importan para arrancar:

- `DATABASE_CORE_URL`, `DATABASE_EVENT_URL`, `DATABASE_GOV_URL` — Postgres/Neon
  por dominio AUP. Sin ellas, SQLite local automático.
- `DATABASE_URL` — solo la usa el `db/models.py` legacy y el endpoint de
  debug `/debug/db`; no controla los tres engines AUP de arriba.
- `SECRET_KEY` — firma JWT. **Cambiar en producción**, nunca reusar el default.
- `ACCESS_TOKEN_EXPIRE_MINUTES` — default 480 (8h) en código, aunque
  `.env.example` histórico decía 60; el default real está en
  `backend/core/auth/jwt.py`.
- `UPLOAD_DIR`, `MAX_UPLOAD_SIZE_MB` — evidencias en filesystem local.
- `USE_CLOUDINARY`, `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`,
  `CLOUDINARY_API_SECRET`, `CLOUDINARY_UPLOAD_PRESET` — solo si se activa el
  camino Cloudinary (ver nota de evidencias arriba).

## Pendientes conocidos (no exhaustivo, ver también BACKLOG_ISSUES.md)

- `backend/services/ingest.py` **no existe en este repo** — si en alguna
  conversación anterior se hizo referencia a un stub con ese nombre, no
  corresponde a este código; no crear un archivo con ese nombre sin
  confirmar primero para qué feature es.
- Modelos duplicados (`db/models.py` legacy vs `db/core|event|gov/models.py`)
  — ver sección de arquitectura arriba.
- Endpoints de `visitas_router.py` marcados como pendientes de migración
  (ver sección Endpoints).
- Router `meta.py` completo pero no montado (nombre de archivo no coincide
  con el import esperado).
- Dos implementaciones de evidencias (filesystem vs Cloudinary), solo una
  montada.
- 15 tests fallan hoy con errores **preexistentes**, no relacionados con la
  corrección de conflictos de git del 2026-09-24: `tests/test_meta_operativo.py`
  usa un fixture `db` que nunca se definió en `conftest.py`; `tests/smoke/test_tenant_isolation.py`
  falla al crear las tablas del modelo legacy porque `backend/db/models.py`
  tiene foreign keys apuntando a tablas `usuarios_exo`/`condominios_exo`/`msps_exo`
  que no existen (parecen residuos de un rename de tablas nunca completado).
- `frontend/src/*.jsx` (React) es un scaffold sin build config; no es lo que
  se sirve en producción.
- Varios archivos generados (`.coverage`, `coverage.xml`, `axs_dev.db`,
  `database/axs.db`, `uvicorn.log`) están **trackeados en git** a pesar de
  que `.gitignore` los excluye para nuevos cambios — son ruido de commits
  pasados, no secretos, pero conviene `git rm --cached` en algún momento.
- Ver `docs/SESSION_LOG.md` para el detalle de qué se hizo en cada sesión.

## Decisiones de arquitectura

Formato: `fecha — decisión — motivo`.

- **2026-09-30** — Bandeja global `security_outbox` separada de visitas para
  rechazos de sesión, identidad no encontrada y autorización (proveedor,
  condominio, vivienda y rol). No requiere ni fija un tenant operativo.
  El dominio EVENT es PLATFORM_SECURITY; no es un condominio ficticio.
  Captura sólo rutas de servidor sin parámetros, motivo enumerado e identidad
  comprobada en get_current_user. Nunca guarda JWT/QR/IP/query ni tokens en logs.
  Sesión independiente: su commit no confirma negocio del request. FORCE RLS
  restringe la bandeja al rol de backend y a eventos de seguridad, con actualización
  exclusiva de ACK/reintentos. No se amplían políticas de visitas ni roles.
  El worker compartido reenvía con UID estable; fallo CORE bloquea con 503.
  No hay endpoint de lectura para residentes, guardias ni admins de condominio.

- **2026-09-30** — Los rechazos de validación QR y las denegaciones de estado
  en entrada, salida, cancelación y generación QR usan la bandeja CORE.
  Se descartan cambios pendientes antes de confirmar sólo el intento rechazado.
  Visita inexistente se audita únicamente tras autorizar el condominio; no se
  escribe en tenants ajenos ni inventados. Cada solicitud es un intento nuevo,
  mientras que el worker reenvía el mismo UID. No se guardan tokens de QR/JWT.
  Si CORE no conserva el rechazo, se responde 503 y el acceso sigue bloqueado.
  Sin sesión o sin autoridad de tenant se conserva el rechazo existente; esos
  eventos requieren una bandeja de seguridad global independiente de la operativa.

- **2026-09-30** — Auditoría de operaciones exitosas de visitas mediante
  transactional outbox en CORE, confirmado junto con la operación. EVENT recibe
  eventos con UID estable y verifica conflictos sin sobrescribir hechos. Worker
  por proceso con SKIP LOCKED, RLS forzado por condominio, reintentos persistentes
  y ACK sólo después del commit de EVENT. No requiere negociación entre guardias
  ni transacción distribuida. Preregistro, QR y sus eventos usan un solo commit.
  El rol CORE sólo actualiza campos de entrega, sin editar ni borrar el hecho.
  Denegaciones y otros dominios aún usan registro directo; creación idempotente
  y operación offline siguen pendientes. Ver docs/AUDITORIA_DURABLE.md.

- **2026-09-30** — Las transiciones de visitas usan `UPDATE` condicional
  (compare-and-set) para comprobar estado y persistir en una operación atómica.
  Entrada exige pendiente/activa sin horas previas; QR exige además token actual,
  vigencia y ventana UTC. La salida y actualización del QR también comprueban
  su estado al escribir; cancelar exige el estado previamente autorizado.
  Un escaneo/reintento perdedor devuelve 400 sin reescribir las horas originales.
  Se conserva la regla existente que permite cancelar una visita ya ingresada
  cuando se consulta explícitamente ese estado; no se cambió esa política.
  Las pruebas PostgreSQL ejercitan dos sesiones concurrentes bajo FORCE RLS
  y un rol sin bypass. Esto no sustituye idempotencia de creación ni una cola
  durable para EVENT: esos pendientes siguen abiertos, al igual que operación
  sin conexión y recuperación de una respuesta perdida después del commit.

- **2026-09-24** — Se corrigen marcadores de conflicto de git
  (`<<<<<<< HEAD / ======= / >>>>>>> origin/main`) que habían quedado
  commiteados sin resolver en **tres archivos**, todos por la misma merge
  ("Merge main (CI/CD) into cloudinary branch", commit `413428b`):
  `backend/main.py`, `backend/routers/visitas_router.py` y
  `backend/core/scope/validator.py` (más un cuarto, `backend/core/scope/__init__.py`,
  donde el lado HEAD estaba vacío). Ninguno parseaba — el backend no podía
  arrancar en absoluto, y `tests/test_1_session.py` ya tenía tests marcados
  como `SKIPPED` a mano con el motivo literal "routers tienen imports rotos",
  es decir: el problema ya era conocido y se había trabajado *alrededor* de
  él en vez de resolverlo.
  - `main.py`: se conservó `msp_router` (ya usado en `app.include_router`) y
    se descartó la referencia a `meta_router` (apunta a un módulo que no
    existe con ese nombre).
  - `visitas_router.py` y `scope/validator.py`: ambos conflictos enfrentaban
    la misma disyuntiva — importar `Usuario`/`AccessLevel`/`UserTenantScope`
    desde el modelo legacy `backend.db.models` o desde el modelo nuevo
    `backend.db.core`. Se verificó que ambos definen las mismas tablas con
    columnas compatibles (no es una decisión "seguro vs. rompe en runtime"),
    así que se resolvió por consistencia con `backend/core/auth/dependencies.py`
    (`get_current_user`, usado por *todos* los endpoints protegidos), que ya
    usa `backend.db.core.Usuario`. Se dejó `backend.db.core` en los tres
    archivos. Esto es más consistente que quedarse con el modelo legacy, pero
    **no resuelve** la deuda de fondo (ver sección de arquitectura arriba) —
    sigue habiendo módulos (`core/security.py`, `core/tenant/context.py` para
    `AccessLevel`, `core/meta/*`, `routers/meta.py`) que importan desde
    `backend.db.models`.
  - Motivo: bloqueaba cualquier intento de correr el proyecto o la suite de
    tests completa.
  - Verificado post-fix: `python -c "from backend.main import app"` importa
    sin errores (28 rutas registradas) y `pytest tests/` corre (84 passed,
    15 skipped, 15 errors — los 15 errores son **preexistentes y no
    relacionados** con este fix: un fixture `db` nunca definido en
    `tests/test_meta_operativo.py`, y foreign keys rotas en
    `backend/db/models.py` que apuntan a tablas `*_exo` inexistentes. No se
    tocaron — quedan como pendiente separado).
- **2026-09-24** — Se removió `.env` del tracking de git
  (`git rm --cached .env`, el archivo se queda en disco/`.gitignore`) porque
  contenía una credencial real de Neon Postgres commiteada desde
  `b3d26b3` (varios commits atrás, en `main`, con remoto en GitHub). El
  archivo sigue en el filesystem local sin cambios. **Pendiente para el
  usuario: rotar la contraseña de esa base Neon cuanto antes en el panel de
  Neon** — quitar el archivo de git no revoca una credencial ya expuesta.
- **2026-09-24** — Se crea este `CLAUDE.md`, `docs/SESSION_LOG.md`,
  `.devcontainer/devcontainer.json` y se regenera `.env.example` a partir de
  un grep real del código, para que un Codespace nuevo pueda levantar el
  proyecto sin depender de contexto perdido en una VM anterior.

<!-- Regla permanente: toda decisión de arquitectura tomada en esta o futuras
     sesiones se agrega arriba (fecha, decisión, motivo) ANTES de cerrar la
     tarea. -->

## Despliegue de desarrollo y frontend — 2-oct-2026
- Backend separado desplegado en `axs-development-backend-production.up.railway.app`: predeploy endpoints/RLS PASS, health 200, debug/db 404 y visita sin sesión 401.
- Frontend separado `axs-development-frontend` en AXS Development, raíz `/frontend-next`, misma rama del PR #25. El usuario agregó claves Clerk de desarrollo en ambos servicios.
- Fijado Node 22 mediante variables del servicio para resolver Node 18 incompatible. Gate de build movido de comando inline a `frontend-next/scripts/check-development.cjs` por interpretación de comillas en Railpack; exige API nueva y claves test. Cinco escenarios locales pasaron.
- Dominios contienen `production` por el nombre predeterminado del environment; pertenecen al proyecto separado. Pendientes confirmar frontend/login y repetir A/B. Ver `docs/DEVELOPMENT_SETUP.md`.

## Etiqueta de auditoría y desarrollo aislado — 2-oct-2026
- `ruta_segura` prioriza FULL sobre PARTIAL: GET visita por ID registra `/visitas/{visita_id}`, sin IDs ni query strings. Se conserva el fallback para métodos sin coincidencia completa. No se reescriben eventos históricos.
- 40 pruebas locales de outbox/configuración pasaron. Los ensayos HTTP A/B previos se realizaron en producción; no certifican el entorno nuevo.
- Neon: rama `axs-development-20261002` (`br-blue-frog-b5o2ccsk`), endpoint `ep-withered-resonance-b59tusv3`; clon de producción con datos heredados.
- Railway: proyecto separado `AXS Development`, servicio `axs-development-backend`, URLs CORE/EVENT/GOV y clave local propias guardadas sin desplegar. El environment predeterminado se llama `production`, pero pertenece al proyecto nuevo.
- Predeploy guardado en el servicio: validar las cuatro URLs contra el endpoint nuevo y después CORE RLS. `APP_ENV=development`; `ENVIRONMENT=production` conserva desactivado `/debug/db`. No modificar este último sin corregir antes la exposición de credenciales.
- Pendientes conexión del repositorio, autenticación/frontend de desarrollo, dominio, despliegue y ensayo A/B nuevo. Detalle e identificadores: `docs/DEVELOPMENT_SETUP.md`. Producción no se modificó.

## Auditoría del login local — 30-sep-2026
- POST /auth/login conserva ambos rechazos (usuario ausente o contraseña incorrecta) en security_outbox, motivo INVALID_CREDENTIALS, identidad NONE y dominio PLATFORM_SECURITY.
- No atribuir identidad por correo presentado. No guardar correo, contraseña ni token de un intento rechazado. Respuesta genérica 401; CORE no disponible devuelve 503 sin acceso.
- Entrega por el worker existente, con UUID estable y deduplicación. Migración versionada 20260930_login_security.sql extiende sólo la lista de motivos; no modifica privilegios ni políticas de tenants.
- El frontend Next actual usa SignIn de Clerk: sus fallos de contraseña suceden en Clerk y NO llaman /auth/login. Este cambio no declara cobertura de esos fallos externos; no aceptar reportes del navegador como evidencia de autenticación verificable.
- Pendiente: integración verificable de eventos de autenticación Clerk.


## Auditoría de autorización legacy — 1-oct-2026
- Tenant context, requerir_scope y autoridad GLOBAL meta-operativa usan SecurityDenial y la cola global existente; se conservan los niveles y reglas de autorización.
- El canario QR rechaza alcance antes de GOV/negocio/EVENT y deja de escribir bajo un tenant solicitado sin autorización. La auditoría se confirma en CORE independiente y falla cerrado con 503.
- Sin cambios de esquema/RLS ni permisos nuevos. GOV y éxito del canario conservan su envío directo anterior.
- Fallos de SignIn externo se consultan en Clerk. El catálogo verificado no ofrece eventos sign_in; no simular evidencia mediante reportes del navegador. Centralización pendiente de una fuente verificable disponible.

## Recuperación de auditoría tras muerte del worker — 1-oct-2026
- Se añade ejercicio PostgreSQL desechable con CORE y EVENT en esquemas separados y conexiones independientes, rol sin bypass y FORCE RLS.
- Cada envío corre en un proceso nuevo. Se rechaza una conexión TCP real y se termina el worker con os._exit después del commit EVENT y antes del commit CORE.
- Se comprueban payload/UID/hora estables, permanencia del negocio, cola pendiente tras caída, recuperación sin duplicados y aislamiento del otro tenant.
- No se cambia código de producción, esquema Neon ni disponibilidad de servicios. Esto verifica recuperación de aplicación; no certifica failover del proveedor ni respaldo/restauración.

## Interfaz de usuarios sin autorización — 1-oct-2026
- Prueba manual con cuenta residente: consulta GET de usuarios bloqueada; EVENT confirmó SCOPE_DENIED con identidad verificada a las 2026-10-02 01:43:31 UTC.
- UsuariosCondominio muestra contador, alta, edición y lista sólo tras una carga exitosa. Carga/error tienen vistas propias; el error conserva Reintentar sin afirmar que existen cero usuarios.
- El componente interno se monta por condominio mediante key; formularios y resultados anteriores no pasan a otra entidad. La recarga cierra formularios; las confirmaciones de alta/edición se conservan en el mismo condominio.
- Backend mantiene toda la autorización y la auditoría: estos ajustes visuales no conceden permisos.

## Aislamiento entre proveedores por HTTP — 1-oct-2026
- Los proveedores demo A y B existen en CORE con un administrador activo por proveedor. No se modifican sus cuentas durante el ensayo.
- Nuevo ensayo PostgreSQL desechable: dos proveedores, administradores, usuarios y visitas; conexiones CORE/EVENT separadas, rol sin bypass, FORCE RLS.
- Comprueba accesos y entradas propios; 14 cruces simétricos de consultas/mutaciones/ampliación de membresía; revocación por operador y tres rechazos posteriores con exactamente el mismo JWT todavía válido.
- Cada rechazo conserva negocio/scopes/membresías y outbox operativo, deja un hecho global con identidad verificada y entrega a EVENT sin duplicados.
- El alcance del ensayo es API y persistencia con autenticación JWT local. La navegación y autenticación Clerk de las cuentas demo requieren validación manual separada.


## Development aislado y creación/cancelación automática — 3-oct-2026
- Frontend y backend operativos en proyecto Railway AXS Development y rama Neon axs-development-20261002; producción original no modificada.
- Usuario comprobó 14 consultas A/B con Clerk y cancelaciones cruzadas 403; originales pendientes. Auditoría confirmada directamente en CORE/EVENT.
- 50 pruebas focalizadas pasaron; nuevo ensayo HTTP parametrizado cubre creación/cancelación propia, cruces y cuerpo mal dirigido con auditoría durable.
- Runner scripts/development_visit_smoke.ts ejecutó contra API development con JWT local breve y referencia interna de secreto: PASS 20 checks en ejecución final. Primera ejecución completó A; segunda reutilizó A y completó B usando Administración porque B no tiene vivienda. Dos nuevas visitas canceladas por sus propios administradores, originales pendientes.
- Confirmados cuatro eventos operativos y seis de rechazo, entregados en primer intento y sin duplicados por UID en EVENT. Sin ampliar roles/scopes ni alterar catálogo.
- Runner sin dominio/cron, restart NEVER y referencia de secreto vaciada tras ejecución. PR #25 permanece draft sin merge. Evidencia detallada y límites en docs/DEVELOPMENT_SETUP.md.

## Integración de aislamiento y reglas optativas — 3-oct-2026
- PR #25 fusionado a main (`b9f9bf9`); despliegue Railway de producción `85af1a5d-201d-4198-b807-9e4f81489438` SUCCESS. Salud 200, debug/db 404, visitas sin sesión 401 y worker de auditoría iniciado. Este registro actualiza el estado histórico de borrador anterior.
- PR #24 actualizado con ese main sin conflictos. Suite local: 220 passed, 14 skipped (PostgreSQL requerido). Las nuevas reglas y autorizaciones se validan en el gate PostgreSQL de CI, incluida concurrencia.
- Migración `migrations/20261002_reglas_acceso.sql`: sólo añade reglas_acceso a condominios_exo y proposito/autorizada_por/autorizada_en a visitas. No habilita reglas ni autoriza visitas históricas. Aplicar en CORE de development y producción antes de desplegar código que consulte esas columnas.
- Salvador autorizó el 3-oct actualizar, migrar, integrar PR #24 y verificar despliegues. Cada condominio conserva la decisión de activar sus reglas; vigilantes no pueden omitirlas.

## Development actualizado y ensayo de reglas preparado — 3-oct-2026
- PR #24 fusionado `2bc5cef`; producción backend/frontend SUCCESS. Migración de cuatro columnas aplicada previamente en CORE production/development sin activar reglas ni autorizaciones retroactivas.
- Autorización explícita de Salvador permitió conectar backend y frontend de AXS Development a main fijado en `2bc5cef`: deployments `6a2a9004-1c29-4f27-b820-06eec2496c0f` y `594a1343-bd28-4542-b8b6-9d0f5539f577`, ambos SUCCESS. Futuros pushes no actualizan servicios fijados automáticamente.
- Ensayo `scripts/development_rules_smoke.ts` preparado, NO ejecutado: revisión automática bloqueó crear función nueva por infraestructura y mutaciones temporales no específicamente aprobadas. Se preparó sólo en development una visita pendiente sin autorización y guardia sintético sin login; su scope fue revocado tras el bloqueo. Reglas originales sin cambio y visitas demo A/B pendientes.
- Autorización pendiente y procedimiento exacto en docs/DEVELOPMENT_RULES_VALIDATION.md. No atribuir PASS de CI ni despliegue SUCCESS al ensayo funcional aún no ejecutado.

## Ensayo de reglas autorizado y completado — 3-oct-2026
- Salvador autorizó explícitamente la función y las mutaciones temporales. Runner development `axs-development-rules-smoke`, servicio `2ba158cd-83c2-4c05-8d49-c93f2c243061`, deployment `ac0b5298-49d1-4954-bf14-f2418236dda5`: PASS, 21 comprobaciones.
- Propósito ausente y entrada sin autorización bloqueados; GUARDIA no cambia reglas/autoriza, B no accede a A. Admin A autoriza, GUARDIA entra/sale, doble entrada bloqueada.
- 11 eventos entregados en un intento sin errores; cada UID aparece una sola vez en EVENT. Configuración efectiva de A restaurada, B sin cambios, originales A/B pendientes. Visita sintética finalizada y scope sintético REVOCADO. Referencia de secreto vaciada sin redeploy; función sin dominio/cron/reinicio.
- Sólo development recibió fixtures/reglas temporales. Producción no contiene fixtures ni reglas activas. Detalles y límites JWT local vs Clerk/UI en docs/DEVELOPMENT_RULES_VALIDATION.md; este cierre sustituye el estado pendiente anterior.


## Preparación de analytics — 17-oct-2026
- Portal residente muestra creación, entrada y salida por separado en America/Mexico_City; ausencia de salida significa ausencia de registro, no presencia física.
- GET /condominios/ añade total_residentes: identidades con rol RESIDENTE asignadas al condominio, con o sin vivienda; no equivale a usuarios activos ni incorporaciones completadas.
- Panel MSP consume ese total, sin inferir personas desde viviendas. Backend anterior sin el campo muestra —.
- No requiere migración. Preparación independiente de PR #63/#64; no activa Alexa ni analytics.

## Servicios y recibos AUP S1 — 30-nov-2026

- Preparados esquema aditivo y autorización por expediente: relaciones
  temporales con vivienda, custodia particular, concesiones por acción/propósito
  y revalidación de scope, procedencia contractual y política TENANT versionada.
  La jerarquía de caseta no concede lectura documental privada.
- Modelos en `backend/db/core/service_models.py`, sin import desde el arranque
  ni export desde `backend.db.core`: evita auto-crear tablas sin FORCE RLS.
  Migración `migrations/20261130_services_s1.sql`, runtime SELECT solamente;
  módulo deshabilitado por defecto. No aplicada a bases reales.
- S1 no monta rutas ni UI, no guarda archivos ni implementa pagos o publicación.
  Antes de APIs de escritura/lectura documental deben integrarse auditoría
  transaccional y validación por documento/versión. Contrato y límites:
  `docs/SERVICIOS_AUP_S1.md`.
- Pruebas locales SQLite y gate PostgreSQL dedicados; PostgreSQL local no
  pudo arrancar por bloqueo de sockets. No atribuir aprobación de RLS a SQLite.

## Servicios y recibos AUP S2 — 30-nov-2026

- Implementados API y pantallas Mi vivienda / Servicios comunes para expedientes,
  recibos y archivos privados PDF/JPEG/PNG con historial de versiones. El ámbito
  se reconstruye desde la sesión y relaciones vigentes; las descargas revalidan
  permisos después de recuperar los bytes y comprueban SHA-256/tamaño.
- Nuevas intenciones durables de carga, cuota por condominio, recuperación de
  respuestas perdidas, control concurrente de versión y limpieza explícita de
  cargas no asociadas. Registro y evento de éxito se confirman juntos en CORE.
- Validación/revocación de relaciones exige scope exacto de administrador,
  Authority FIRST_TIER del condominio y política versionada. La historia no se
  reasigna a ocupantes nuevos y no hay acceso privado por rol técnico.
- Migración aditiva `migrations/20261130_services_s2.sql`, posterior a S1, con
  FORCE RLS, grants por columna y triggers de transición. El arranque excluye
  siempre las ocho tablas de servicios de create_all. API y acceso de Inicio
  requieren banderas explícitas, desactivadas por defecto. Ninguna migración,
  relación real o despliegue se modificó durante esta preparación.
- Contrato, activación y límites en `docs/SERVICIOS_RECIBOS_S2.md`. Las pruebas
  conectadas de CI usan PostgreSQL y HTTP reales, Clerk/Blob sintéticos. No
  sustituye la aceptación integrada del sandbox con Clerk y Blob privados reales.

- Servicios S2 sandbox (30-nov-2026): ensayar en servicios Railway dedicados axs-services-backend/frontend y rama Neon axs-services-s2-20261130, separados del sandbox ARCO. El guard frontend check-services-development.cjs exige API exacta, claves Clerk test y bandera explícita. No cambia el guard del sandbox previo.
- Servicios S2: ServicesUploadLimit fuerza no-store/nosniff en el límite ASGI exterior, también para rechazos tempranos de sesión/recuperación. Ensayo desplegado detectó cabecera ausente en AUPSessionGuard; regresión con guard real verifica 401 y fallo de auditoría 503.
