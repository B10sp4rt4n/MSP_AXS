"""Object authorization for services S1; no HTTP routes or document delivery.

The caller must authenticate actor_id via AUP_SESSION. A UI perspective is an
untrusted selector: scope, relationship, object and GOV are reread in CORE/GOV
on every decision. Do not cache decisions or use them as download tokens.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError

from backend.core.scope.provider_contract import origin_is_current
from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import AccessLevel, Condominio, ScopeStatus, UserTenantScope, Usuario
from backend.db.core.service_models import (
    HousingRelationship, ServiceAccessGrant, ServiceAccount, ServiceModuleSettings,
)
from backend.db.gov import GovStatus, Policy, PolicyScope


class ServiceAction(str, Enum):
    READ = "service.read"
    READ_DOCUMENT = "document.read"
    UPLOAD_DOCUMENT = "document.upload"
    REGISTER_BILL = "bill.register"
    SHARE = "document.share"
    REVOKE = "document.revoke"
    REPORT_PAYMENT = "payment.report"
    CONFIRM_PAYMENT = "payment.confirm"
    PUBLISH_COMMON = "common.publish"


PRIVATE_ACTIONS = frozenset(ServiceAction) - {ServiceAction.CONFIRM_PAYMENT, ServiceAction.PUBLISH_COMMON}
COMMON_ACTIONS = frozenset(ServiceAction)


@dataclass(frozen=True)
class ServiceDecision:
    allowed: bool
    reason: str
    policy_versions: tuple[tuple[str, int], ...] = ()
    relationship_id: str | None = None
    grant_id: str | None = None


def _utc(value):
    # SQLite drops offsets; every new module instant is written as UTC.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _live(row, now):
    return (row is not None and row.revoked_at is None and _utc(row.valid_from) <= now
            and (row.valid_until is None or now < _utc(row.valid_until)))


def _scopes(db, actor_id, tenant_id):
    condo = db.query(Condominio).populate_existing().filter_by(condominio_id=tenant_id).one_or_none()
    if condo is None:
        return []
    rows = db.query(UserTenantScope).populate_existing().filter_by(
        usuario_id=actor_id, tenant_id=tenant_id, estado=ScopeStatus.ACTIVO,
    ).all()
    return [row for row in rows if row.revoked_at is None and origin_is_current(db, row, condo)]


def _relationship(db, relationship_id, actor_id, tenant_id, now):
    if not relationship_id:
        return None
    row = db.query(HousingRelationship).populate_existing().filter_by(
        relationship_id=relationship_id, condominio_id=tenant_id, usuario_id=actor_id,
    ).one_or_none()
    return row if _live(row, now) else None


def _policies(gov, tenant_id, action, now):
    # An explicit, versioned tenant policy is required. Existing generic/global
    # policies do not silently enable the module. Unknown limits fail closed.
    legacy_utc = now.replace(tzinfo=None)  # GOV stores naive UTC, independently of DB TimeZone.
    policies = gov.query(Policy).populate_existing().filter(
        Policy.ambito == PolicyScope.TENANT, Policy.target_tenant_id == tenant_id,
        Policy.accion_objetivo == action, Policy.estado == GovStatus.ACTIVO,
        Policy.valida_desde <= legacy_utc, or_(Policy.valida_hasta.is_(None), Policy.valida_hasta > legacy_utc),
    ).order_by(Policy.policy_id).all()
    if not policies:
        return ()
    versions = []
    for row in policies:
        limits = row.limites
        if (not isinstance(limits, dict) or set(limits) != {"services_enabled", "version"}
                or limits["services_enabled"] is not True
                or type(limits["version"]) is not int or limits["version"] < 1):
            return ()
        versions.append((row.policy_id, limits["version"]))
    return tuple(versions)


def _direct_access(db, account, action, actor_id, scopes, relationship_id, admin_scope_id, now):
    if account.scope == "particular":
        relation = _relationship(db, relationship_id, actor_id, account.condominio_id, now)
        return bool(relation and scopes and relation.relationship_id == account.custodian_relationship_id
                    and relation.casa_id == account.casa_id and action in PRIVATE_ACTIONS)
    # ADMIN_CONDOMINIO is an exact operational scope, not a minimum level.
    # MSP_ADMIN/GLOBAL/GUARDIA grant no documentary authority by themselves.
    return (account.scope == "comun" and relationship_id is None and action in COMMON_ACTIONS
            and any(s.id == admin_scope_id and s.access_level == AccessLevel.ADMIN_CONDOMINIO for s in scopes))


def decide_service_access(db, gov, *, actor_id, tenant_id, account_id, action, purpose,
                          relationship_id=None, admin_scope_id=None):
    """Evaluate one dossier/action. Failure never grants access or returns data.

    A committee member uses an explicit temporary grant. A property owner has
    no implicit access to a tenant's private dossier. S1 grants cover an entire
    dossier; per-document version grants and common publication belong to S4.
    SQL errors leave the caller responsible for rolling back the failed session.
    """
    deny = lambda reason: ServiceDecision(False, reason)
    try:
        action = ServiceAction(action)
    except (ValueError, TypeError):
        return deny("UNKNOWN_ACTION")
    if (not actor_id or not tenant_id or not account_id or not isinstance(purpose, str) or not purpose.strip()
            or (relationship_id is not None and admin_scope_id is not None)):
        return deny("INVALID_CONTEXT")
    try:
        # Never accept a user object/role or a residence from a submitted body.
        if db.query(Usuario.usuario_id).filter_by(usuario_id=actor_id).one_or_none() is None:
            return deny("IDENTITY_REQUIRED")
        scopes = _scopes(db, actor_id, tenant_id)
        if not scopes:
            return deny("SCOPE_REQUIRED")
        _set_postgres_tenant(db, tenant_id)
        settings = db.query(ServiceModuleSettings).populate_existing().filter_by(condominio_id=tenant_id).one_or_none()
        if not settings or not settings.enabled:
            return deny("MODULE_DISABLED")
        now = datetime.now(timezone.utc)
        versions = _policies(gov, tenant_id, action.value, now)
        if not versions:
            return deny("POLICY_REQUIRED")
        account = db.query(ServiceAccount).populate_existing().filter_by(
            account_id=account_id, condominio_id=tenant_id,
        ).one_or_none()
        if account is None or account.archived_at is not None:
            return deny("OBJECT_UNAVAILABLE")
        if _direct_access(db, account, action, actor_id, scopes, relationship_id, admin_scope_id, now):
            return ServiceDecision(True, "DIRECT", versions, relationship_id)
        # An invalid selected perspective must not fall back to a grant from a
        # different relationship. Such grants must be requested in that context.
        if relationship_id and not _relationship(db, relationship_id, actor_id, tenant_id, now):
            return deny("RELATIONSHIP_REQUIRED")
        if admin_scope_id is not None and not any(s.id == admin_scope_id for s in scopes):
            return deny("SCOPE_REQUIRED")
        grants = db.query(ServiceAccessGrant).populate_existing().filter_by(
            condominio_id=tenant_id, account_id=account_id, recipient_id=actor_id,
            action=action.value, purpose=purpose, recipient_relationship_id=relationship_id,
        ).order_by(ServiceAccessGrant.grant_id).all()
        for grant in grants:
            if not _live(grant, now):
                continue
            issuer_scopes = _scopes(db, grant.issuer_id, tenant_id)
            issuer_scopes = [s for s in issuer_scopes if s.id == grant.issuer_scope_id]
            if not issuer_scopes:
                continue
            if not _direct_access(db, account, action, grant.issuer_id, issuer_scopes,
                                  grant.issuer_relationship_id, grant.issuer_scope_id, now):
                continue
            if not _direct_access(db, account, ServiceAction.SHARE, grant.issuer_id, issuer_scopes,
                                  grant.issuer_relationship_id, grant.issuer_scope_id, now):
                continue
            share_versions = _policies(gov, tenant_id, ServiceAction.SHARE.value, now)
            if share_versions:
                return ServiceDecision(True, "EXPLICIT_GRANT", tuple(sorted(set(versions + share_versions))),
                                       relationship_id, grant.grant_id)
        return deny("OBJECT_PERMISSION_REQUIRED")
    except SQLAlchemyError as exc:
        logging.getLogger("axs.services").warning("Services authorization dependency failure (%s)", type(exc).__name__)
        return deny("DEPENDENCY_UNAVAILABLE")
