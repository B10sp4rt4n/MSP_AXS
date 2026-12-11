"""S1 permission contract with synthetic identities, no live services."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError, StatementError

from backend.db.core import (
    AccessLevel, Casa, Condominio, MSP, ProviderContract, ScopeStatus, UserTenantScope, Usuario,
)
from backend.db.core.service_models import (
    HousingRelationship, ServiceAccessGrant, ServiceAccount, ServiceModuleSettings,
)
from backend.db.gov import GovStatus, Policy, PolicyScope
from backend.core.tenant.context import _set_postgres_tenant
from backend.services import service_access as access
from backend.services.service_access import ServiceAction


def seed_service_data(db, gov):
    now = datetime.now(timezone.utc)
    db.add(MSP(msp_id="service_msp", nombre="Synthetic services"))
    db.flush()
    for tenant in ("a", "b"):
        db.add(Condominio(condominio_id=tenant, nombre=tenant, msp_id="service_msp"))
    db.flush()
    for tenant in ("a", "b"):
        db.add(Casa(casa_id=f"home_{tenant}", condominio_id=tenant, numero="101"))
    db.flush()
    levels = {"alice": AccessLevel.RESIDENTE, "bob": AccessLevel.RESIDENTE,
              "owner": AccessLevel.RESIDENTE, "admin": AccessLevel.ADMIN_CONDOMINIO,
              "guard": AccessLevel.GUARDIA, "msp": AccessLevel.MSP_ADMIN,
              "committee": AccessLevel.LECTURA}
    for name, level in levels.items():
        db.add(Usuario(usuario_id=name, email=f"{name}@services.invalid", rol=level.name,
                       casa_id="home_a", condominio_id="a"))
    db.flush()
    scopes = {}
    for name, level in levels.items():
        row = UserTenantScope(usuario_id=name, tenant_id="a", access_level=level, estado=ScopeStatus.ACTIVO)
        db.add(row)
        db.flush()
        scopes[name] = row.id
    db.add(UserTenantScope(usuario_id="alice", tenant_id="b", access_level=AccessLevel.RESIDENTE,
                           estado=ScopeStatus.ACTIVO))
    db.commit()
    _set_postgres_tenant(db, "a")
    db.add(ServiceModuleSettings(condominio_id="a", enabled=True))
    for name, kind in (("alice", "ocupante"), ("bob", "ocupante"), ("owner", "propietario")):
        db.add(HousingRelationship(relationship_id=f"rel_{name}", condominio_id="a", casa_id="home_a",
            usuario_id=name, kind=kind, source_ref="synthetic-validation", validated_by="admin",
            valid_from=now-timedelta(days=1), valid_until=now+timedelta(days=30)))
    db.flush()
    db.add_all([
        ServiceAccount(account_id="alice_private", condominio_id="a", scope="particular", casa_id="home_a",
                       custodian_relationship_id="rel_alice", alias="Private Alice"),
        ServiceAccount(account_id="bob_private", condominio_id="a", scope="particular", casa_id="home_a",
                       custodian_relationship_id="rel_bob", alias="Private Bob"),
        ServiceAccount(account_id="common_a", condominio_id="a", scope="comun", alias="Common water"),
    ])
    db.commit()
    _set_postgres_tenant(db, "b")
    db.add(ServiceModuleSettings(condominio_id="b", enabled=True))
    db.add(HousingRelationship(relationship_id="rel_b", condominio_id="b", casa_id="home_b",
        usuario_id="alice", kind="propietario", source_ref="synthetic-validation", validated_by="admin",
        valid_from=now-timedelta(days=1)))
    db.flush()
    db.add(ServiceAccount(account_id="private_b", condominio_id="b", scope="particular", casa_id="home_b",
                          custodian_relationship_id="rel_b", alias="Private B"))
    db.commit()
    _set_postgres_tenant(db, "a")
    for tenant in ("a", "b"):
        for action in ServiceAction:
            gov.add(Policy(policy_id=f"{tenant}:{action.value}", nombre="Synthetic services policy",
                ambito=PolicyScope.TENANT, target_tenant_id=tenant, accion_objetivo=action.value,
                limites={"services_enabled": True, "version": 1}, estado=GovStatus.ACTIVO,
                valida_desde=(now-timedelta(days=1)).replace(tzinfo=None)))
    gov.commit()
    return SimpleNamespace(db=db, gov=gov, scopes=scopes, now=now)


@pytest.fixture
def service_data(db_core_session, db_gov_session):
    db_core_session.execute(text("PRAGMA foreign_keys=ON"))
    return seed_service_data(db_core_session, db_gov_session)


def decide(data, **changes):
    return access.decide_service_access(data.db, data.gov, **{
        "actor_id": "alice", "tenant_id": "a", "account_id": "alice_private",
        "action": "document.read", "purpose": "review", "relationship_id": "rel_alice", **changes,
    })


def add_grant(data, **changes):
    row = ServiceAccessGrant(**{
        "grant_id": "grant_1", "condominio_id": "a", "account_id": "alice_private",
        "recipient_id": "admin", "issuer_id": "alice", "issuer_scope_id": data.scopes["alice"],
        "issuer_relationship_id": "rel_alice", "action": "document.read", "purpose": "review",
        "valid_from": data.now-timedelta(hours=1), "valid_until": data.now+timedelta(hours=1), **changes,
    })
    data.db.add(row)
    data.db.commit()
    return row


def test_explicit_custody_and_policy_versions(service_data):
    result = decide(service_data)
    assert result.allowed and result.reason == "DIRECT" and result.relationship_id == "rel_alice"
    assert result.policy_versions == (("a:document.read", 1),)
    assert not decide(service_data, relationship_id=None).allowed
    assert not decide(service_data, account_id="bob_private").allowed


@pytest.mark.parametrize("user", ["bob", "owner", "admin", "guard", "msp", "committee"])
def test_household_property_and_technical_roles_do_not_read_private(service_data, user):
    assert not decide(service_data, actor_id=user, relationship_id=f"rel_{user}").allowed
    assert not decide(service_data, actor_id=user, relationship_id=None,
                      admin_scope_id=service_data.scopes[user]).allowed


def test_user_can_use_different_relationship_in_each_tenant(service_data):
    assert decide(service_data, tenant_id="b", account_id="private_b", relationship_id="rel_b").allowed
    assert not decide(service_data, tenant_id="b", account_id="alice_private", relationship_id="rel_b").allowed
    assert not decide(service_data, account_id="private_b").allowed
    assert not decide(service_data, relationship_id="rel_b").allowed


def test_legacy_role_house_and_scope_do_not_infer_relationship(service_data):
    db = service_data.db
    db.get(HousingRelationship, "rel_alice").revoked_at = service_data.now
    db.commit()
    assert not decide(service_data).allowed
    assert db.get(HousingRelationship, "rel_alice").revoked_at is not None


@pytest.mark.parametrize("change", ["missing", "disabled"])
def test_module_is_opt_in(service_data, change):
    settings = service_data.db.get(ServiceModuleSettings, "a")
    if change == "missing":
        service_data.db.delete(settings)
    else:
        settings.enabled = False
    service_data.db.commit()
    assert decide(service_data).reason == "MODULE_DISABLED"


@pytest.mark.parametrize("change", ["missing", "revoked", "expired", "future", "disabled", "unversioned", "unknown_limit", "global"])
def test_government_is_explicit_current_and_fail_closed(service_data, change):
    policy = service_data.gov.get(Policy, "a:document.read")
    if change == "missing":
        service_data.gov.delete(policy)
    elif change == "revoked":
        policy.estado = GovStatus.REVOCADO
    elif change == "expired":
        policy.valida_hasta = (service_data.now-timedelta(seconds=1)).replace(tzinfo=None)
    elif change == "future":
        policy.valida_desde = (service_data.now+timedelta(days=1)).replace(tzinfo=None)
    elif change == "disabled":
        policy.limites = {"services_enabled": False, "version": 1}
    elif change == "unversioned":
        policy.limites = {"services_enabled": True}
    elif change == "unknown_limit":
        policy.limites = {"services_enabled": True, "version": 1, "max_count": 0}
    elif change == "global":
        policy.ambito = PolicyScope.GLOBAL
        policy.target_tenant_id = None
    service_data.gov.commit()
    assert decide(service_data).reason == "POLICY_REQUIRED"


def test_gov_unavailable_fails_closed(service_data, monkeypatch):
    def unavailable(*args, **kwargs):
        raise OperationalError("not logged", None, Exception("private connection"))
    monkeypatch.setattr(service_data.gov, "query", unavailable)
    result = decide(service_data)
    assert not result.allowed and result.reason == "DEPENDENCY_UNAVAILABLE"
    assert "private connection" not in repr(result)


def test_common_administration_requires_exact_selected_scope(service_data):
    assert decide(service_data, actor_id="admin", relationship_id=None, account_id="common_a",
                  admin_scope_id=service_data.scopes["admin"]).allowed
    for user in ("alice", "guard", "msp", "committee"):
        assert not decide(service_data, actor_id=user, relationship_id=None, account_id="common_a",
                          admin_scope_id=service_data.scopes[user]).allowed
    assert not decide(service_data, actor_id="admin", relationship_id=None, account_id="common_a").allowed


def test_explicit_grant_limited_to_action_purpose_and_expiry(service_data):
    row = add_grant(service_data)
    assert decide(service_data, actor_id="admin", relationship_id=None).grant_id == row.grant_id
    assert not decide(service_data, actor_id="admin", relationship_id=None, purpose="other").allowed
    assert not decide(service_data, actor_id="admin", relationship_id=None, action="document.upload").allowed
    assert not decide(service_data, actor_id="admin", relationship_id=None, action="document.share").allowed
    row.valid_until = service_data.now-timedelta(minutes=1)
    service_data.db.commit()
    assert not decide(service_data, actor_id="admin", relationship_id=None).allowed


@pytest.mark.parametrize("change", ["grant", "issuer_relation", "issuer_scope", "recipient_scope", "share_policy"])
def test_grant_loses_authority_when_provenance_is_revoked(service_data, change):
    row = add_grant(service_data)
    assert decide(service_data, actor_id="admin", relationship_id=None).allowed
    if change == "grant":
        row.revoked_at = service_data.now
    elif change == "issuer_relation":
        service_data.db.get(HousingRelationship, "rel_alice").revoked_at = service_data.now
    elif change in {"issuer_scope", "recipient_scope"}:
        user = "alice" if change == "issuer_scope" else "admin"
        service_data.db.get(UserTenantScope, service_data.scopes[user]).estado = ScopeStatus.REVOCADO
    else:
        service_data.gov.get(Policy, "a:document.share").estado = GovStatus.REVOCADO
    service_data.db.commit()
    service_data.gov.commit()
    assert not decide(service_data, actor_id="admin", relationship_id=None).allowed


def test_grant_bound_to_recipient_relationship(service_data):
    add_grant(service_data, recipient_id="bob", recipient_relationship_id="rel_bob")
    assert decide(service_data, actor_id="bob", relationship_id="rel_bob").allowed
    assert not decide(service_data, actor_id="bob", relationship_id=None).allowed
    service_data.db.get(HousingRelationship, "rel_bob").revoked_at = service_data.now
    service_data.db.commit()
    assert not decide(service_data, actor_id="bob", relationship_id="rel_bob").allowed


def test_grantee_cannot_amplify_or_redistribute(service_data):
    add_grant(service_data)
    add_grant(service_data, grant_id="forged_redistribution", recipient_id="committee", issuer_id="admin",
              issuer_scope_id=service_data.scopes["admin"], issuer_relationship_id=None)
    assert not decide(service_data, actor_id="committee", relationship_id=None).allowed
    row = service_data.db.get(ServiceAccessGrant, "forged_redistribution")
    row.issuer_id = "bob"
    row.issuer_relationship_id = "rel_bob"
    row.issuer_scope_id = service_data.scopes["bob"]
    service_data.db.commit()
    assert not decide(service_data, actor_id="committee", relationship_id=None).allowed


def test_common_committee_requires_temporary_grant(service_data):
    add_grant(service_data, account_id="common_a", issuer_id="admin", issuer_scope_id=service_data.scopes["admin"],
              issuer_relationship_id=None, recipient_id="committee")
    assert decide(service_data, actor_id="committee", relationship_id=None, account_id="common_a").allowed
    assert not decide(service_data, actor_id="committee", relationship_id=None,
                      account_id="common_a", action="payment.confirm").allowed


def test_provider_origin_is_revalidated(service_data):
    scope = service_data.db.get(UserTenantScope, service_data.scopes["alice"])
    scope.metadata_json = {"grant_origin": {"kind": "msp", "msp_id": "service_msp", "contract_id": "old"}}
    service_data.db.add(ProviderContract(contract_id="old", condominio_id="a", msp_id="service_msp",
        version=1, evidence_ref="synthetic", opened_by="admin", open_event_uid="synthetic"))
    service_data.db.commit()
    assert decide(service_data).allowed
    service_data.db.get(ProviderContract, "old").closed_at = datetime.utcnow()
    service_data.db.commit()
    assert not decide(service_data).allowed


@pytest.mark.parametrize("change", ["future", "expired", "at_expiry"])
def test_relationship_time_window_is_start_inclusive_end_exclusive(service_data, change, monkeypatch):
    now = service_data.now
    monkeypatch.setattr(access, "datetime", SimpleNamespace(now=lambda tz: now))
    row = service_data.db.get(HousingRelationship, "rel_alice")
    row.valid_from = now
    service_data.db.commit()
    assert decide(service_data).allowed
    if change == "future":
        row.valid_from = now+timedelta(seconds=1)
    else:
        row.valid_from = now-timedelta(days=1)
        row.valid_until = now if change == "at_expiry" else now-timedelta(seconds=1)
    service_data.db.commit()
    assert not decide(service_data).allowed


def test_new_occupant_or_new_relationship_never_inherits_old_custody(service_data):
    db = service_data.db
    db.get(HousingRelationship, "rel_alice").revoked_at = service_data.now
    db.add(HousingRelationship(relationship_id="rel_alice_new", condominio_id="a", casa_id="home_a",
        usuario_id="alice", kind="propietario", source_ref="new-validation", validated_by="admin",
        valid_from=service_data.now))
    db.commit()
    assert not decide(service_data, relationship_id="rel_alice_new").allowed
    assert db.get(ServiceAccount, "alice_private").custodian_relationship_id == "rel_alice"


def test_timezone_offsets_normalized_and_naive_instants_rejected(service_data):
    row = service_data.db.get(HousingRelationship, "rel_alice")
    cdmx = timezone(timedelta(hours=-6))
    local = datetime(2026, 11, 30, 9, 30, tzinfo=cdmx)
    row.valid_from = local
    service_data.db.commit()
    assert row.valid_from == local.astimezone(timezone.utc)
    assert row.valid_from.hour == 15 and row.valid_from.utcoffset() == timedelta(0)
    row.valid_from = datetime(2026, 11, 30)
    with pytest.raises(StatementError):
        service_data.db.commit()
    service_data.db.rollback()


@pytest.mark.parametrize("kind", ["home", "account", "scope", "relation", "transfer"])
def test_schema_rejects_cross_tenant_links_and_delegated_sharing(service_data, kind):
    db = service_data.db
    with pytest.raises(IntegrityError):
        if kind == "home":
            db.add(HousingRelationship(relationship_id="bad", condominio_id="b", casa_id="home_a",
                usuario_id="alice", kind="ocupante", source_ref="test", validated_by="admin", valid_from=service_data.now))
            db.commit()
        elif kind == "account":
            db.add(ServiceAccount(account_id="bad", condominio_id="a", scope="particular", casa_id="home_a",
                                  custodian_relationship_id="rel_b", alias="Bad"))
            db.commit()
        else:
            changes = {"issuer_scope_id": 999999} if kind == "scope" else (
                {"issuer_relationship_id": "rel_b"} if kind == "relation" else {"action": "document.share"})
            add_grant(service_data, **changes)
    db.rollback()


def test_invalid_inputs_and_archived_object(service_data):
    assert decide(service_data, action="made.up").reason == "UNKNOWN_ACTION"
    assert decide(service_data, purpose=" ").reason == "INVALID_CONTEXT"
    assert decide(service_data, actor_id="unknown").reason == "IDENTITY_REQUIRED"
    assert decide(service_data, admin_scope_id=service_data.scopes["admin"]).reason == "INVALID_CONTEXT"
    service_data.db.get(ServiceAccount, "alice_private").archived_at = service_data.now
    service_data.db.commit()
    assert not decide(service_data).allowed


def test_existing_startup_does_not_autocreate_services_without_migration(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys
    root = str(Path(__file__).parents[1])
    env = {**os.environ, 'PYTHONPATH': root}
    for domain in ('CORE', 'EVENT', 'GOV'):
        env[f'DATABASE_{domain}_URL'] = f'sqlite:///{tmp_path}/{domain}.db'
    env['DATABASE_URL'] = f'sqlite:///{tmp_path}/legacy.db'
    result = subprocess.run([sys.executable, '-c',
        "from backend.main import app; from backend.db.core import Base_CORE; "
        "assert not {'service_accounts','housing_relationships','service_access_grants','service_module_settings'} "
        ".intersection(Base_CORE.metadata.tables)"],
        cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr[-2000:]
