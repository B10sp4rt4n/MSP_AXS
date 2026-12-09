from dataclasses import dataclass
from datetime import datetime, timezone
from sqlalchemy import or_
from backend.core.tenant.context import _set_postgres_tenant
from backend.core.scope.provider_contract import current_contract, origin_is_current
from backend.core.security_denial import SecurityDenial
from backend.db.core import Condominio, MSPMembership, ScopeStatus, UserTenantScope, Usuario
from backend.db.gov import GovStatus, Policy, PolicyScope
from .models import TreasuryAccess, TreasurySettings

CACHE = {'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'}


def denied():
    raise SecurityDenial(404, 'Tesorería no está disponible para este acceso', headers=CACHE)


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@dataclass(frozen=True)
class Context:
    tenant_id: str
    access_id: str


def authorize(db, gov, actor_id, ctx, action='treasury.read'):
    if not ctx.tenant_id or not ctx.access_id or not actor_id:
        denied()
    _set_postgres_tenant(db,ctx.tenant_id)
    config = db.query(TreasurySettings).populate_existing().filter_by(condominio_id=ctx.tenant_id,enabled=True).one_or_none()
    grant = db.query(TreasuryAccess).populate_existing().filter_by(condominio_id=ctx.tenant_id,access_id=ctx.access_id,usuario_id=actor_id).one_or_none()
    now = datetime.now(timezone.utc)
    if (not config or not grant or grant.revoked_at is not None or utc(grant.valid_from)>now
            or (grant.valid_until and now>=utc(grant.valid_until)) or grant.role not in ('consulta','conciliador')
            or (action!='treasury.read' and grant.role!='conciliador')):
        denied()
    condo = db.query(Condominio).filter_by(condominio_id=ctx.tenant_id).one_or_none()
    if not condo or db.query(Usuario.usuario_id).filter_by(usuario_id=actor_id).one_or_none() is None:
        denied()
    if grant.origin_scope_id is not None:
        scope = db.query(UserTenantScope).populate_existing().filter_by(id=grant.origin_scope_id,tenant_id=ctx.tenant_id,usuario_id=actor_id,estado=ScopeStatus.ACTIVO,revoked_at=None).one_or_none()
        if not scope or not origin_is_current(db,scope,condo):
            denied()
    else:
        membership = db.query(MSPMembership).populate_existing().filter_by(usuario_id=actor_id,msp_id=grant.origin_msp_id,estado='activo',revoked_at=None).one_or_none()
        contract = current_contract(db,ctx.tenant_id)
        if (not membership or condo.msp_id!=grant.origin_msp_id
                or grant.origin_contract_id!=(contract.contract_id if contract else None)):
            denied()
    policies = gov.query(Policy).populate_existing().filter(Policy.ambito==PolicyScope.TENANT,
        Policy.target_tenant_id==ctx.tenant_id,Policy.accion_objetivo==action,Policy.estado==GovStatus.ACTIVO,
        Policy.valida_desde<=now.replace(tzinfo=None),or_(Policy.valida_hasta.is_(None),Policy.valida_hasta>now.replace(tzinfo=None))).all()
    if not policies:
        denied()
    for policy in policies:
        limits=policy.limites
        if (not isinstance(limits,dict) or set(limits)!={'treasury_enabled','version'} or limits['treasury_enabled'] is not True
                or type(limits['version']) is not int or limits['version']<1):
            denied()
    return config,grant,tuple((p.policy_id,p.limites['version']) for p in policies)
