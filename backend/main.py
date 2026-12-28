"""
═══════════════════════════════════════════════════════════════════════════════
MSP_AXS Backend - MIGRADO A AUP_SESSION
═══════════════════════════════════════════════════════════════════════════════

SISTEMA DE AUTENTICACIÓN:
  - AUP_IDENTITY: Usuario en base de datos
  - AUP_CREDENTIAL: Password hash (bcrypt)
  - AUP_SESSION: JWT con identity_id + role

ENDPOINTS PÚBLICOS:
  - POST /auth/login: crear AUP_SESSION
  - GET /: health check

ENDPOINTS PROTEGIDOS:
  - Todos los demás requieren: Authorization: Bearer <token>

═══════════════════════════════════════════════════════════════════════════════
"""

from dotenv import load_dotenv
from pathlib import Path
load_dotenv(Path(__file__).parents[1] / ".env")  # cargar antes de cualquier engine

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from backend.core.security_denial import SecurityDenial
from fastapi.middleware.cors import CORSMiddleware
import logging
import os
import asyncio
from contextlib import suppress

_log_level = logging.DEBUG if os.getenv("ENVIRONMENT") != "production" else logging.INFO
logging.basicConfig(
    level=_log_level,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

# Reducir verbosidad de librerías de terceros
logging.getLogger("urllib3").setLevel(logging.WARNING)
logging.getLogger("sqlalchemy").setLevel(logging.WARNING)

# Sandbox fail-closed BEFORE importing engines or running legacy create_all.
# Normal residential runtime stays unchanged unless this explicit flag is set.
if os.getenv("AXS_CORPORATE_SANDBOX_ONLY", "").lower() == "true":
    from scripts.check_corporate_sandbox_data import check_data
    check_data(os.environ)

# ✅ AUP: Importar engines y bases separadas por dominio
from .db.core import Base_CORE, engine_core
from .db.event import Base_EVENT, engine_event
from .db.gov import Base_GOV, engine_gov

from .routers import (
    visitas_router,
    qr_router,
    evidencias_router,
    preregistro_router,
    auth_router,  # ← Router de autenticación AUP
    condominios_router,  # ← Router con gobierno integrado
    canario_router,  # ← 🐤 Router canario AUP
    msp_router,  # ← Router de MSPs
    meta,  # ← Router meta-operativo v1.0 (CONGELADO)
    webhooks_router,  # ← Clerk webhook
)

from .core.config import settings
from .core.aup_runtime_blocks import AUPSessionGuard  # ← Middleware BLOQUEO AUP-01

logger = logging.getLogger("axs.startup")

app = FastAPI(
    title="AX-S MSP API",
    description="Sistema de gestión de accesos con arquitectura AUP completa (SESSION + SCOPE + EVENT + GOV)",
    version="3.0.0-aup-gov"
)


@app.exception_handler(SecurityDenial)
async def seguridad_denegada(request, exc):
    # El middleware conserva la denegación una sola vez antes de devolverla.
    request.state.security_denial_reason = exc.security_reason
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)


async def _run_ecc_audit(core_factory, event_factory):
    from backend.services.event_outbox import ejecutar_worker
    try:
        await app.state.ecc_watchdog.run()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.critical("ECC watchdog fallback to legacy (%s)", type(exc).__name__)
    else:
        logger.critical("ECC watchdog stopped; fallback to legacy")
    # Preserve delivery even if the new scheduling layer fails unexpectedly.
    await ejecutar_worker(core_factory, event_factory)


@app.on_event("startup")
async def iniciar_auditoria():
    # Los tests controlan explícitamente el envío y no usan conexiones reales.
    if os.getenv("TESTING") == "1" or engine_core.dialect.name != "postgresql":
        return
    from backend.services.event_outbox import ejecutar_worker
    from backend.db.core.session import SessionLocal_CORE
    from backend.db.event.session import SessionLocal_EVENT
    if getattr(app.state, "ecc_demand_wired", False):
        app.state.audit_worker = asyncio.create_task(_run_ecc_audit(SessionLocal_CORE, SessionLocal_EVENT))
    else:
        app.state.audit_worker = asyncio.create_task(ejecutar_worker(SessionLocal_CORE, SessionLocal_EVENT))
    from backend.services.identificacion_conservacion import worker, schema_enabled
    if schema_enabled():
        app.state.retention_worker = asyncio.create_task(worker(SessionLocal_CORE))
    from backend.services.muse_event_source import configured_tenants, run_worker
    muse_tenants = configured_tenants()
    if muse_tenants:
        app.state.muse_source_worker = asyncio.create_task(run_worker(SessionLocal_CORE, muse_tenants))
    logger.info("Auditoría durable de visitas y seguridad: worker iniciado (ECC=%s)",
                getattr(app.state, "ecc_demand_wired", False))


@app.on_event("shutdown")
async def detener_auditoria():
    muse_task = getattr(app.state, "muse_source_worker", None)
    if muse_task:
        muse_task.cancel()
        with suppress(asyncio.CancelledError):
            await muse_task
    retention_task = getattr(app.state, "retention_worker", None)
    if retention_task:
        retention_task.cancel()
        with suppress(asyncio.CancelledError):
            await retention_task
    task = getattr(app.state, "audit_worker", None)
    if task:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

# ============================================================
#   🌍 CORS: Permitir requests desde cualquier origen
# ============================================================
# Necesario para GitHub Codespaces y otros entornos de desarrollo
# AUP-01 se agrega primero (será el middleware interno)
# CORS se agrega después (será el más externo, envuelve todo incluyendo errores AUP)
app.add_middleware(AUPSessionGuard)
from backend.core.recovery_gate import RecoveryGuard
app.add_middleware(RecoveryGuard)
logger.info("🔒 AUP-01 ACTIVADO: Middleware de SESSION activo")

_allowed_origins = os.getenv(
    "ALLOWED_ORIGINS",
    "https://frontend-next-psi-ashen.vercel.app,https://frontend-next-salvador-ruiz-esparzas-projects.vercel.app"
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
logger.info(f"🌍 CORS ACTIVADO: {_allowed_origins}")

# ============================================================
#   Inicialización de Bases de Datos (Separadas)
# ============================================================

if os.getenv("AXS_CORPORATE_SANDBOX_ONLY", "").lower() != "true":
    # Fail before create_all: an existing PostgreSQL CORE must be migrated
    # explicitly. Missing corporate objects must never be repaired at startup.
    if engine_core.dialect.name == "postgresql":
        from scripts.check_corporate_schema import run_gate

        run_gate(engine_core)
    try:
        from .db.startup import bootstrap_local_schema

        for domain, base, engine in (
            ("CORE", Base_CORE, engine_core),
            ("EVENT", Base_EVENT, engine_event),
            ("GOV", Base_GOV, engine_gov),
        ):
            if bootstrap_local_schema(base, engine):
                logger.info("%s: esquema local SQLite preparado", domain)
            else:
                logger.info("%s: esquema administrado mediante migraciones; sin DDL de arranque", domain)

    except Exception as exc:
        logger.warning("⚠ No se pudieron crear/verificar todas las tablas", exc_info=exc)


# ============================================================
#   Routers
# ============================================================

# Router de autenticación (público)

# 🐤 Router canario AUP (demostrador)
app.include_router(canario_router.router)
app.include_router(auth_router.router)
from backend.routers import identity_router
app.include_router(identity_router.router)

# Routers protegidos (requieren AUP_SESSION)
from backend.routers import bitacora_router
app.include_router(bitacora_router.router)
from backend.routers import reportes_router
app.include_router(reportes_router.router)
app.include_router(msp_router.router)
from backend.routers import solicitudes_acceso_router
app.include_router(solicitudes_acceso_router.router)
from backend.routers import arco_router
app.include_router(arco_router.router)
from backend.routers import arco_clients_router
app.include_router(arco_clients_router.router)
from backend.routers import corporativo_router
app.include_router(corporativo_router.router)  # feature OFF por defecto; nunca activa empresas
from backend.routers import corporate_superadmin_router
app.include_router(corporate_superadmin_router.router)  # provisioning requiere credencial separada
app.include_router(visitas_router.router)
app.include_router(qr_router.router)
app.include_router(evidencias_router.router)
from backend.routers import identificaciones_router
app.include_router(identificaciones_router.router)
from backend.routers import evidencias_salida_router
app.include_router(evidencias_salida_router.router)
app.include_router(preregistro_router.router)
app.include_router(condominios_router.router)
from backend.routers import resident_import_router
app.include_router(resident_import_router.router)
from backend.routers import provider_offboarding_router
app.include_router(provider_offboarding_router.router)

# ✅ Router Meta-Operativo v1.0 (CONGELADO)
# NO usa middleware de tenant (dominio separado)
app.include_router(meta.router)

# Clerk webhook (público — no requiere AUP_SESSION)
app.include_router(webhooks_router.router)
from backend.routers import alexa_router
app.include_router(alexa_router.router)
from backend.routers import muse_pairing_router
app.include_router(muse_pairing_router.router)


# ============================================================
#   Debug Endpoint
# ============================================================

if os.getenv("ENVIRONMENT") != "production":
    @app.get("/debug/db")
    def debug_db():
        """Solo disponible fuera de producción."""
        return {
            "db_url_from_env": os.getenv("DATABASE_URL", "(NO ENV FOUND)"),
            "env_file_loaded": "YES" if os.getenv("DATABASE_URL") else "NO"
        }


# ============================================================
#   Frontend Estático (Deployment)
# ============================================================

static_dir = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    logger.info("✅ Frontend estático montado en /static")

    @app.get("/")
    async def serve_frontend():
        """Servir frontend HTML para piloto."""
        return FileResponse(os.path.join(static_dir, "index.html"))

    @app.get("/admin.html")
    async def serve_admin():
        """Servir panel administrativo."""
        return FileResponse(os.path.join(static_dir, "admin.html"))
else:
    @app.get("/")
    def read_root():
        """Health check endpoint (público) - solo si no hay frontend."""
        return {
            "ok": True,
            "service": "AX-S MSP API",
            "version": "3.0.0-aup-gov",
            "auth_system": "AUP_SESSION (JWT)",
            "login_endpoint": "/auth/login",
            "gov_integrated": True,
            "architecture": "AUP (SESSION + SCOPE + EVENT + GOV)"
        }


# ============================================================
#   Health Check (para Railway/monitoring)
# ============================================================

@app.get("/health")
def health_check():
    """Endpoint de salud para deployment."""
    return {
        "status": "healthy",
        "environment": os.getenv("ENVIRONMENT", "development"),
        "aup_blocks_active": True,
        "version": "3.0.0-aup-gov"
    }



# Install the demand controller before Starlette builds its middleware stack.
from backend.services.ecc_demand_runtime import wire_web
from backend.db.core.session import SessionLocal_CORE as _ecc_core
from backend.db.event.session import SessionLocal_EVENT as _ecc_event
app.state.ecc_demand_wired = wire_web(app, _ecc_core, _ecc_event)
