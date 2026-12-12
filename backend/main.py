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


@app.on_event("startup")
async def iniciar_auditoria():
    # Los tests controlan explícitamente el envío y no usan conexiones reales.
    if os.getenv("TESTING") == "1" or engine_core.dialect.name != "postgresql":
        return
    from backend.services.event_outbox import ejecutar_worker
    from backend.db.core.session import SessionLocal_CORE
    from backend.db.event.session import SessionLocal_EVENT
    app.state.audit_worker = asyncio.create_task(ejecutar_worker(SessionLocal_CORE, SessionLocal_EVENT))
    from backend.services.webpush_notifications import worker as push_worker, enabled as push_enabled
    if push_enabled():
        app.state.push_worker = asyncio.create_task(push_worker(SessionLocal_CORE))
    from backend.services.identificacion_conservacion import worker, schema_enabled
    if schema_enabled():
        app.state.retention_worker = asyncio.create_task(worker(SessionLocal_CORE))
    logger.info("Auditoría durable de visitas y seguridad: worker iniciado")


@app.on_event("shutdown")
async def detener_auditoria():
    push_task = getattr(app.state, "push_worker", None)
    if push_task:
        push_task.cancel()
        with suppress(asyncio.CancelledError):
            await push_task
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
from backend.core.resident_operation_proxy import ResidentOperationProxy
app.add_middleware(ResidentOperationProxy)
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

try:
    # ✅ Crear tablas en AUP_CORE
    from backend.services.services_schema import MIGRATED_TABLES as SERVICE_TABLES
    from backend.treasury.schema import TABLES as TREASURY_TABLES
    Base_CORE.metadata.create_all(bind=engine_core, tables=[
        table for table in Base_CORE.metadata.sorted_tables
        if table.name not in (*SERVICE_TABLES, *TREASURY_TABLES, "webpush_subscriptions", "webpush_deliveries")
    ])
    logger.info("✅ AUP_CORE: Tablas verificadas/creadas")
    
    # ✅ Crear tablas en AUP_EVENT
    Base_EVENT.metadata.create_all(bind=engine_event)
    logger.info("✅ AUP_EVENT: Tablas verificadas/creadas")
    
    # ✅ Crear tablas en AUP_GOV
    Base_GOV.metadata.create_all(bind=engine_gov)
    logger.info("✅ AUP_GOV: Tablas verificadas/creadas")
    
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
from backend.routers import webpush_router
app.include_router(webpush_router.router)


# Services are opt-in. Keep imports after create_all: schema is provisioned
# only by explicit owner migrations, never by startup metadata creation.
if os.getenv("AXS_SERVICES_ENABLED", "false").lower() == "true":
    from backend.services.services_schema import check_schema
    check_schema(engine_core)
    if not os.getenv("BLOB_READ_WRITE_TOKEN"):
        raise RuntimeError("Private services storage is not configured")
    from backend.routers import services_router
    from backend.core.services_upload_limit import ServicesUploadLimit
    app.include_router(services_router.router)
    app.add_middleware(ServicesUploadLimit)


# Treasury is a separate opt-in product module. No schema or grants are created at startup.
if os.getenv("AXS_TREASURY_ENABLED", "false").lower() == "true":
    from backend.treasury.schema import check_schema as check_treasury_schema
    check_treasury_schema(engine_core)
    if not os.getenv("BLOB_READ_WRITE_TOKEN"):
        raise RuntimeError("Private treasury storage is not configured")
    from backend.routers import treasury_router
    from backend.core.services_upload_limit import ServicesUploadLimit
    app.include_router(treasury_router.router)
    if os.getenv("AXS_SERVICES_ENABLED", "false").lower() != "true":
        app.add_middleware(ServicesUploadLimit)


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

