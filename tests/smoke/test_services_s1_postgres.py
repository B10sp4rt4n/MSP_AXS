"""Actual S1 migration and read-only runtime role on disposable PostgreSQL.

Both URLs must point to the same explicitly disposable database. The owner
must be allowed to create schemas; axs_core_app must already exist, with no
superuser/BYPASSRLS. Tests drop only their uniquely named schema.
"""
import os
from pathlib import Path
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import Base_CORE, ScopeStatus, UserTenantScope
from backend.db.core.service_models import HousingRelationship, ServiceAccount, ServiceModuleSettings
from backend.services.services_schema import MIGRATED_TABLES
from tests.test_service_access import seed_service_data, add_grant, decide


TABLES = ("service_module_settings", "housing_relationships", "service_accounts", "service_access_grants")
pytestmark = pytest.mark.integration


@pytest.fixture
def pg_services(db_gov_session):
    owner_url = os.getenv("AXS_SERVICES_TEST_OWNER_URL")
    runtime_url = os.getenv("AXS_SERVICES_TEST_RUNTIME_URL")
    if not owner_url or not runtime_url:
        pytest.skip("Requires two disposable AXS_SERVICES_TEST_*_URL connections")
    schema = "axs_services_" + uuid.uuid4().hex[:16]
    owner = create_engine(owner_url, connect_args={"options": f"-csearch_path={schema}"})
    runtime = create_engine(runtime_url, connect_args={"options": f"-csearch_path={schema}"})
    assert owner.dialect.name == runtime.dialect.name == "postgresql"
    try:
        with owner.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {schema}'))
        # Existing identity models first; services tables must come from SQL.
        Base_CORE.metadata.create_all(owner, tables=[t for t in Base_CORE.metadata.sorted_tables if t.name not in MIGRATED_TABLES])
        migration = (Path(__file__).parents[2] / "migrations/20261130_services_s1.sql").read_text()
        migration = migration.replace("public.", f"{schema}.")
        with owner.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            # SQL has PL/pgSQL format('%I'); it is literal SQL, not DBAPI
            # interpolation. No-parameters execution preserves those tokens.
            conn.exec_driver_sql(migration, execution_options={"no_parameters": True})
            conn.exec_driver_sql(migration, execution_options={"no_parameters": True})
            conn.execute(text(f'GRANT USAGE ON SCHEMA {schema} TO axs_core_app'))
            conn.execute(text(f'GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO axs_core_app'))
        with runtime.connect() as conn:
            privileges = conn.execute(text("SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user")).one()
            assert privileges == ("axs_core_app", False, False)
            assert not conn.execute(text("SELECT count(*) FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=current_user)")).scalar_one()
            runtime_db = conn.execute(text("SELECT current_database()")).scalar_one()
        with owner.connect() as conn:
            assert conn.execute(text("SELECT current_database()")).scalar_one() == runtime_db
        with Session(owner) as control:
            data = seed_service_data(control, db_gov_session)
            add_grant(data)
            with Session(runtime) as client:
                from types import SimpleNamespace
                yield SimpleNamespace(data=data, client=SimpleNamespace(db=client, gov=db_gov_session),
                                      owner=owner, runtime=runtime, schema=schema)
    finally:
        runtime.dispose()
        with owner.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS {schema} CASCADE'))
        owner.dispose()


def test_actual_migration_forces_rls_and_runtime_is_read_only(pg_services):
    p = pg_services
    with p.runtime.connect() as conn:
        rows = conn.execute(text("""
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                   pg_get_userbyid(c.relowner) = current_user AS owner,
                   has_table_privilege(current_user,c.oid,'INSERT') OR
                   has_table_privilege(current_user,c.oid,'UPDATE') OR
                   has_table_privilege(current_user,c.oid,'DELETE') OR
                   has_table_privilege(current_user,c.oid,'TRUNCATE') AS can_write
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=:schema AND c.relname IN
              ('service_module_settings','housing_relationships','service_accounts','service_access_grants')
        """), {"schema": p.schema}).all()
        assert len(rows) == 4
        assert all(enabled and forced and not owned and not writes for _, enabled, forced, owned, writes in rows)
    for table in TABLES:
        assert p.client.db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
    _set_postgres_tenant(p.client.db, "a")
    assert p.client.db.query(ServiceAccount).count() == 3
    assert p.client.db.query(ServiceAccount).filter_by(account_id="private_b").one_or_none() is None
    _set_postgres_tenant(p.client.db, "b")
    assert p.client.db.query(ServiceAccount).count() == 1
    assert p.client.db.query(ServiceAccount).filter_by(account_id="alice_private").one_or_none() is None
    with pytest.raises(DBAPIError):
        p.client.db.execute(text("UPDATE service_module_settings SET enabled=true"))
    p.client.db.rollback()


def test_runtime_decisions_require_private_object_permission(pg_services):
    p = pg_services
    assert decide(p.client).allowed
    assert not decide(p.client, account_id="bob_private").allowed
    assert not decide(p.client, tenant_id="b", account_id="alice_private", relationship_id="rel_b").allowed
    assert decide(p.client, tenant_id="b", account_id="private_b", relationship_id="rel_b").allowed
    for user in ("owner", "guard", "msp", "committee"):
        assert not decide(p.client, actor_id=user, relationship_id=None).allowed
    assert decide(p.client, actor_id="admin", relationship_id=None).allowed  # explicit private grant only
    assert not decide(p.client, actor_id="admin", relationship_id=None, action="document.upload").allowed


@pytest.mark.parametrize("change", ["relationship", "issuer_scope", "recipient_scope", "module"])
def test_external_revocation_overrides_cached_session(pg_services, change):
    p = pg_services
    assert decide(p.client, actor_id="admin", relationship_id=None).allowed
    # Different committed connection; keep the runtime ORM session and its
    # already-loaded instances open to expose stale identity-map mistakes.
    with Session(p.owner) as other:
        _set_postgres_tenant(other, "a")
        if change == "relationship":
            other.get(HousingRelationship, "rel_alice").revoked_at = p.data.now
        elif change in {"issuer_scope", "recipient_scope"}:
            user = "alice" if change == "issuer_scope" else "admin"
            other.get(UserTenantScope, p.data.scopes[user]).estado = ScopeStatus.REVOCADO
        else:
            other.get(ServiceModuleSettings, "a").enabled = False
        other.commit()
    assert not decide(p.client, actor_id="admin", relationship_id=None).allowed


def test_actual_constraints_reject_cross_tenant_house(pg_services):
    p = pg_services
    with Session(p.owner) as control:
        _set_postgres_tenant(control, "b")
        control.add(HousingRelationship(relationship_id="bad", condominio_id="b", casa_id="home_a",
            usuario_id="alice", kind="ocupante", source_ref="synthetic", validated_by="admin", valid_from=p.data.now))
        with pytest.raises(IntegrityError):
            control.commit()
        control.rollback()
        _set_postgres_tenant(control, "b")
        assert control.query(HousingRelationship).filter_by(relationship_id="bad").count() == 0


def test_force_rls_rejects_owner_write_without_matching_context(pg_services):
    p = pg_services
    with Session(p.owner) as control:
        _set_postgres_tenant(control, "b")
        control.add(ServiceAccount(account_id="bad", condominio_id="a", scope="comun", alias="Blocked"))
        with pytest.raises(DBAPIError):
            control.commit()
        control.rollback()
        _set_postgres_tenant(control, "a")
        assert control.query(ServiceAccount).filter_by(account_id="bad").count() == 0


def test_migrated_settings_default_to_disabled(pg_services):
    p = pg_services
    # A missing row is also denied; SQL insertion without enabled must stay off.
    with Session(p.owner) as control:
        _set_postgres_tenant(control, 'a')
        control.execute(text("DELETE FROM service_module_settings WHERE condominio_id='a'"))
        control.execute(text("INSERT INTO service_module_settings (condominio_id) VALUES ('a')"))
        control.commit()
    assert decide(p.client).reason == 'MODULE_DISABLED'
    _set_postgres_tenant(p.client.db, 'a')
    row = p.client.db.get(ServiceModuleSettings, 'a', populate_existing=True)
    assert row.enabled is False and row.timezone_name == 'America/Mexico_City'
