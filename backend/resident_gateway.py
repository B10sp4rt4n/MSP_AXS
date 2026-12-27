"""Explicit one-household pilot trust boundary over canonical operational APIs.

This app does not import backend.main, create schema, accept local HS tokens,
link Clerk identities by email, or expose guard/admin routes. The guard keeps
its existing service; both services operate on the same authoritative CORE.
"""
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Column, DateTime, ForeignKey, String
from sqlalchemy.orm import Session

from backend.core.auth.dependencies import get_current_user, oauth2_scheme
from backend.core.auth.jwt import verify_clerk_token
from backend.core.recovery_gate import RecoveryGuard
from backend.core.aup_runtime_blocks import AUPSessionGuard
from backend.core.security_denial import SecurityDenial
from backend.core.scope.validator import validar_scope
from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import AccessLevel, Casa, Usuario, get_core_db
from backend.db.core.engine import Base_CORE, engine_core
from backend.db.gov import get_gov_db
from backend.routers import preregistro_router, visitas_router, condominios_router, solicitudes_acceso_router
from backend.schemas.preregistro import PreregistroCreate

TENANT = "condo_b6b00ba13ba5"
HOUSE = "casa_727d0f6630"
RESIDENT = "8cc2f1dc-de70-4413-a3a0-3b70008e65af"
PILOT_SUBJECT = "user_3Jxx0xKxi59fgRM9YCEUPGXsuRb"
OPERATIONAL_SUBJECT = "user_3KvHKOeBiNlb6nuqETboYCfhN3V"
ISSUER = "https://vocal-bee-4163.clerk.accounts.dev"
ORIGIN = "https://axs-services-frontend-production.up.railway.app"


class InvitationOperation(Base_CORE):
    __tablename__ = "resident_gateway_operations"
    operation_id = Column(String(36), primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    usuario_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False)
    payload_hash = Column(String(64), nullable=False)
    visita_id = Column(String, ForeignKey("visitas.visita_id"))
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


def bound_resident(db, user):
    if (not user or user.usuario_id != RESIDENT or user.rol != "RESIDENTE"
            or user.clerk_id != OPERATIONAL_SUBJECT or user.condominio_id != TENANT
            or user.casa_id != HOUSE or user.casa_unidad != "Pensamientos 36"
            or not validar_scope(db, user, TENANT, AccessLevel.RESIDENTE)):
        raise SecurityDenial(403, "La vinculación operativa de tu vivienda no está vigente")
    _set_postgres_tenant(db, TENANT)
    if not db.query(Casa).filter_by(casa_id=HOUSE, condominio_id=TENANT).first():
        raise SecurityDenial(403, "La vivienda operativa no está disponible")
    return user


def pilot_resident(request: Request, token: str = Depends(oauth2_scheme), db: Session = Depends(get_core_db)):
    if os.getenv("AXS_RESIDENT_GATEWAY_ENABLED") != "true":
        raise HTTPException(503, "El enlace operativo no está habilitado")
    claims = verify_clerk_token(token)
    if (not claims or claims.get("iss") != ISSUER or claims.get("sub") != PILOT_SUBJECT
            or claims.get("azp") != ORIGIN):
        raise SecurityDenial(401, "La sesión no pertenece al residente vinculado")
    if (request.path_params.get("condominio_id", TENANT) != TENANT
            or request.query_params.get("condominio_id", TENANT) != TENANT):
        raise SecurityDenial(403, "El enlace sólo está habilitado para tu vivienda de San Luis")
    user = db.query(Usuario).filter_by(usuario_id=RESIDENT).first()
    bound_resident(db, user)
    request.state.verified_identity_id = user.usuario_id
    return user


@contextmanager
def atomic_creation():
    # Canonical services commit internally. Their commits release savepoints;
    # the request commits the outer transaction only after the operation map
    # and generated invitation/QR/outbox are all safely persisted.
    with engine_core.begin() as connection:
        with Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False) as db:
            yield db
            db.commit()


class InvitationInput(PreregistroCreate):
    operation_id: UUID | None = None


def create_invitation(data, request, db, db_gov, user):
    bound_resident(db, user)
    operation = str(data.operation_id or uuid4())
    canonical = PreregistroCreate(**data.model_dump(exclude={"operation_id"}))
    digest = hashlib.sha256(json.dumps(canonical.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    db.execute(insert(InvitationOperation).values(operation_id=operation, condominio_id=TENANT,
        usuario_id=user.usuario_id, payload_hash=digest, created_at=datetime.utcnow())
        .on_conflict_do_nothing(index_elements=["operation_id"]))
    row = db.query(InvitationOperation).filter_by(operation_id=operation).with_for_update().one()
    if row.usuario_id != user.usuario_id or row.condominio_id != TENANT or row.payload_hash != digest:
        raise HTTPException(409, "La solicitud ya se utilizó con otros datos")
    if row.visita_id:
        return preregistro_router.reenviar_qr(row.visita_id, request, db, db_gov, user, TENANT)
    result = preregistro_router.crear_preregistro(canonical, request, db, db_gov, user)
    row.visita_id = result["visita_id"]
    db.commit()
    return result


app = FastAPI(title="AXS · Resident operational gateway", docs_url=None, redoc_url=None, openapi_url=None)
app.dependency_overrides[get_current_user] = pilot_resident
app.add_middleware(AUPSessionGuard)
app.add_middleware(RecoveryGuard)


@app.exception_handler(SecurityDenial)
async def security_denial(request, exc):
    request.state.security_denial_reason = exc.security_reason
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.middleware("http")
async def private_responses(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/health")
def health():
    return {"status": "healthy", "service": "resident-operational-gateway"}


@app.post("/preregistro/crear")
def create(data: InvitationInput, request: Request, user: Usuario = Depends(pilot_resident),
           db_gov: Session = Depends(get_gov_db)):
    with atomic_creation() as db:
        current = db.query(Usuario).filter_by(usuario_id=user.usuario_id).one()
        result = create_invitation(data, request, db, db_gov, current)
    return result


# Include existing handlers only for resident operations. Route dependencies,
# GOV, own-unit checks, QR expiry and immutable access audit remain canonical.
ALLOWED = {
    ("GET", "/preregistro/reloj"), ("GET", "/preregistro/qr/{visita_id}"),
    ("GET", "/visitas/mis-visitas/{condominio_id}"), ("GET", "/visitas/{visita_id}"),
    ("PATCH", "/visitas/{visita_id}/cancelar"), ("PATCH", "/visitas/{visita_id}/autorizar"),
    ("GET", "/condominios/{condominio_id}/reglas-acceso"),
    ("GET", "/solicitudes-acceso/{condominio_id}"),
    ("GET", "/solicitudes-acceso/{condominio_id}/{solicitud_id}"),
    ("POST", "/solicitudes-acceso/{condominio_id}/{solicitud_id}/respuesta"),
}
resident_routes = APIRouter()
for router in (preregistro_router.router, visitas_router.router, condominios_router.router, solicitudes_acceso_router.router):
    for route in router.routes:
        if len(route.methods) == 1 and (next(iter(route.methods)), route.path) in ALLOWED:
            resident_routes.routes.append(route)
app.include_router(resident_routes)


# Optional signed post-request hint to the authoritative web worker.
from backend.services.ecc_demand_runtime import wire_gateway
wire_gateway(app)
