"""Gate read-only de la conexión CORE efectiva; no imprime URL ni contraseña."""

import json
import os
import sys

from sqlalchemy import create_engine, text


def check(connection):
    role = connection.execute(text("""
        SELECT current_user AS role, rolsuper, rolbypassrls, rolcreatedb,
               rolcreaterole, rolreplication
        FROM pg_roles WHERE rolname = current_user
    """)).mappings().one()
    if any(role[k] for k in ("rolsuper", "rolbypassrls", "rolcreatedb", "rolcreaterole", "rolreplication")):
        raise RuntimeError("El rol CORE tiene privilegios elevados")
    memberships = connection.execute(text("""
        SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member
        WHERE r.rolname=current_user
    """)).scalar_one()
    if memberships:
        raise RuntimeError("El rol CORE tiene membresías de rol; revisar posibilidad de SET ROLE")
    if connection.execute(text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")).scalar_one():
        raise RuntimeError("El rol CORE puede crear objetos en public")
    rows = connection.execute(text("""
        SELECT c.relname, c.relrowsecurity,
               pg_get_userbyid(c.relowner)=current_user AS owns_table,
               (has_table_privilege(current_user,c.oid,'SELECT') AND
                has_table_privilege(current_user,c.oid,'INSERT') AND
                has_table_privilege(current_user,c.oid,'UPDATE') AND
                has_table_privilege(current_user,c.oid,'DELETE')) AS has_crud,
               has_table_privilege(current_user,c.oid,'TRUNCATE') AS can_truncate,
               EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=c.oid) AS has_policy
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname IN ('visitas','casetas','evidencias')
    """)).mappings().all()
    if len(rows) != 3 or any(not r["relrowsecurity"] or r["owns_table"] or
                             not r["has_crud"] or r["can_truncate"] or not r["has_policy"] for r in rows):
        raise RuntimeError("CORE no tiene las tres tablas protegidas con RLS y permisos operativos")
    outbox = connection.execute(text("""
        SELECT c.relrowsecurity, c.relforcerowsecurity,
               pg_get_userbyid(c.relowner)=current_user AS owns_table,
               has_table_privilege(current_user,c.oid,'SELECT') AND
               has_table_privilege(current_user,c.oid,'INSERT') AS can_enqueue,
               has_table_privilege(current_user,c.oid,'DELETE') OR
               has_table_privilege(current_user,c.oid,'TRUNCATE') OR
               has_column_privilege(current_user,c.oid,'payload','UPDATE') OR
               has_column_privilege(current_user,c.oid,'event_uid','UPDATE') OR
               has_column_privilege(current_user,c.oid,'condominio_id','UPDATE') OR
               has_column_privilege(current_user,c.oid,'created_at','UPDATE') AS can_alter_fact,
               has_column_privilege(current_user,c.oid,'delivered_at','UPDATE') AND
               has_column_privilege(current_user,c.oid,'attempts','UPDATE') AND
               has_column_privilege(current_user,c.oid,'next_attempt_at','UPDATE') AND
               has_column_privilege(current_user,c.oid,'last_error','UPDATE') AS can_ack,
               EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=c.oid) AS has_policy
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='event_outbox'
    """)).mappings().one_or_none()
    if not outbox or not outbox["relrowsecurity"] or not outbox["relforcerowsecurity"] or \
            outbox["owns_table"] or not outbox["can_enqueue"] or outbox["can_alter_fact"] or \
            not outbox["can_ack"] or not outbox["has_policy"]:
        raise RuntimeError("La bandeja de auditoría no tiene RLS forzado y permisos limitados")
    security = connection.execute(text("""
        SELECT c.relrowsecurity, c.relforcerowsecurity,
               pg_get_userbyid(c.relowner)=current_user AS owns_table,
               has_table_privilege(current_user,c.oid,'SELECT') AND
               has_table_privilege(current_user,c.oid,'INSERT') AS can_enqueue,
               has_table_privilege(current_user,c.oid,'DELETE') OR
               has_table_privilege(current_user,c.oid,'TRUNCATE') OR
               has_column_privilege(current_user,c.oid,'payload','UPDATE') OR
               has_column_privilege(current_user,c.oid,'event_uid','UPDATE') OR
               has_column_privilege(current_user,c.oid,'created_at','UPDATE') AS can_alter_fact,
               has_column_privilege(current_user,c.oid,'delivered_at','UPDATE') AND
               has_column_privilege(current_user,c.oid,'attempts','UPDATE') AND
               has_column_privilege(current_user,c.oid,'next_attempt_at','UPDATE') AND
               has_column_privilege(current_user,c.oid,'last_error','UPDATE') AS can_ack,
               EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=c.oid) AS has_policy
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='security_outbox'
    """)).mappings().one_or_none()
    if not security or not security["relrowsecurity"] or not security["relforcerowsecurity"] or \
            security["owns_table"] or not security["can_enqueue"] or security["can_alter_fact"] or \
            not security["can_ack"] or not security["has_policy"]:
        raise RuntimeError("La bandeja de seguridad no tiene RLS forzado y permisos limitados")
    if os.getenv("AXS_ALEXA_LINKING_ENABLED", "").lower() == "true":
        for name in ("AXS_ALEXA_CLERK_CLIENT_ID", "AXS_ALEXA_CLERK_CLIENT_SECRET",
                     "CLERK_JWT_ISSUER", "AXS_ALEXA_BETA_CONDOMINIOS"):
            if not os.getenv(name, "").strip():
                raise RuntimeError("Falta configuración de vinculación Alexa: " + name)
        alexa = connection.execute(text("""
            SELECT pg_get_userbyid(c.relowner)=current_user AS owns_table,
                   has_table_privilege(current_user,c.oid,'SELECT') AND
                   has_table_privilege(current_user,c.oid,'INSERT') AND
                   has_table_privilege(current_user,c.oid,'UPDATE') AS can_link,
                   has_table_privilege(current_user,c.oid,'DELETE') OR
                   has_table_privilege(current_user,c.oid,'TRUNCATE') AS can_delete
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relname='alexa_accounts'
        """)).mappings().one_or_none()
        if not alexa or alexa["owns_table"] or not alexa["can_link"] or alexa["can_delete"]:
            raise RuntimeError("Falta migración o permisos limitados de vinculación Alexa")
    muse_source = os.getenv("AXS_MUSE_SOURCE_ENABLED", "").lower() == "true"
    muse_pairing = os.getenv("AXS_MUSE_PAIRING_ENABLED", "").lower() == "true"
    muse_publish = os.getenv("AXS_MUSE_PUBLISH_ENABLED", "").lower() == "true"
    if muse_publish and not muse_source:
        raise RuntimeError("Muse no puede publicar sin la fuente de eventos")
    if muse_source or muse_pairing or muse_publish:
        required = ["AXS_MUSE_SOURCE_TENANTS"] if muse_source else []
        if muse_pairing or muse_publish:
            required += ["AXS_MUSE_PUBLISH_TENANT", "AXS_MUSE_PUBLISH_BINDING",
                         "AXS_MUSE_GITHUB_REPO", "AXS_MUSE_GITHUB_BRANCH", "AXS_MUSE_GITHUB_TOKEN"]
        if muse_pairing:
            required += ["AXS_MUSE_PAIRING_USER", "AXS_MUSE_PAIRING_HOME", "AXS_MUSE_WATCHER_UNTIL"]
        if any(not os.getenv(key, "").strip() for key in required):
            raise RuntimeError("Falta configuración requerida para el piloto Muse")
        for table in ("muse_bindings", "muse_pairings", "muse_notices"):
            check = connection.execute(text("""
                SELECT c.relrowsecurity, c.relforcerowsecurity,
                  pg_get_userbyid(c.relowner)=current_user AS owns_table,
                  has_table_privilege(current_user,c.oid,'SELECT') AND
                  has_table_privilege(current_user,c.oid,'INSERT') AS can_write,
                  has_table_privilege(current_user,c.oid,'DELETE') OR
                  has_table_privilege(current_user,c.oid,'TRUNCATE') AS can_delete,
                  EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=c.oid) AS has_policy
                FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='public' AND c.relname=:table
            """), {"table": table}).mappings().one_or_none()
            if (not check or not check["relrowsecurity"] or not check["relforcerowsecurity"]
                    or check["owns_table"] or not check["can_write"]
                    or check["can_delete"] or not check["has_policy"]):
                raise RuntimeError("Muse requiere migración, RLS y permisos limitados en " + table)
    return {"role": role["role"], "tables": sorted([r["relname"] for r in rows] + ["event_outbox", "security_outbox"]), "gate": "PASS"}


def main():
    url = os.getenv("DATABASE_CORE_URL")
    if not url:
        raise RuntimeError("Falta DATABASE_CORE_URL")
    engine = create_engine(url)
    try:
        if engine.dialect.name != "postgresql":
            raise RuntimeError("CORE debe ser PostgreSQL")
        with engine.connect() as connection:
            print(json.dumps(check(connection)))
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        print(f"FAIL: no se pudo verificar CORE ({type(exc).__name__})", file=sys.stderr)
        sys.exit(1)
