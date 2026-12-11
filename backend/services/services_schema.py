"""Fail closed before mounting S2 on PostgreSQL; never creates service tables."""
import os

from sqlalchemy import text

TABLES = ('service_module_settings', 'housing_relationships', 'service_accounts', 'service_access_grants',
          'service_bills', 'service_uploads', 'service_document_versions', 'service_storage_limits')
READING_TABLE = 'service_receipt_readings'
REVIEW_TABLE = 'service_receipt_reading_reviews'
AMOUNT_GRANT_TABLE = 'service_receipt_amount_grants'
AMOUNT_OPENING_TABLE = 'service_receipt_amount_openings'
MIGRATED_TABLES = (*TABLES, READING_TABLE, REVIEW_TABLE, AMOUNT_GRANT_TABLE, AMOUNT_OPENING_TABLE)


def cfe_reading_enabled():
    return os.getenv('AXS_SERVICES_CFE_READING_ENABLED', 'false').lower() == 'true'


def cfe_review_enabled():
    return cfe_reading_enabled() and os.getenv('AXS_SERVICES_CFE_REVIEW_ENABLED', 'false').lower() == 'true'


def cfe_amount_demo_enabled():
    return (cfe_review_enabled() and os.getenv('APP_ENV') == 'test'
            and bool(os.getenv('AXS_SERVICES_AMOUNT_GRANT_DEMO')))


def check_schema(engine):
    if engine.dialect.name != 'postgresql':
        raise RuntimeError('Services require migrated PostgreSQL with a restricted runtime role')
    with engine.connect() as conn:
        elevated = conn.execute(text('SELECT rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole OR rolreplication FROM pg_roles WHERE rolname=current_user')).scalar_one()
        memberships = conn.execute(text('SELECT count(*) FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=current_user)')).scalar_one()
        if elevated or memberships or conn.execute(text("SELECT has_schema_privilege(current_user,current_schema(),'CREATE')")).scalar_one():
            raise RuntimeError('Services runtime has elevated permissions')
        append_only_tables = tuple(table for table, enabled in (
            (READING_TABLE, cfe_reading_enabled()), (REVIEW_TABLE, cfe_review_enabled()),
            (AMOUNT_GRANT_TABLE, cfe_amount_demo_enabled()), (AMOUNT_OPENING_TABLE, cfe_amount_demo_enabled()),
        ) if enabled)
        for name in TABLES + append_only_tables:
            row = conn.execute(text('''
                SELECT c.relrowsecurity, c.relforcerowsecurity,
                    pg_get_userbyid(c.relowner)=current_user AS owned,
                    has_table_privilege(current_user,c.oid,'SELECT') AS readable,
                    has_table_privilege(current_user,c.oid,'DELETE') OR
                    has_table_privilege(current_user,c.oid,'TRUNCATE') AS can_delete,
                    (SELECT count(*) FROM pg_policy p WHERE p.polrelid=c.oid) AS policies
                FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname=current_schema() AND c.relname=:name
            '''), {'name': name}).mappings().one_or_none()
            if not row or not row['relrowsecurity'] or not row['relforcerowsecurity'] or row['owned'] or not row['readable'] or row['can_delete'] or row['policies'] != 1:
                raise RuntimeError('Services schema or isolation is not ready')
        for table, column in [('service_bills','current_version'), ('service_uploads','state'),
                              ('housing_relationships','revoked_at'), ('housing_relationships','version')]:
            if not conn.execute(text("SELECT has_column_privilege(current_user,:table,:column,'UPDATE')"), {'table': table, 'column': column}).scalar_one():
                raise RuntimeError('Services operation permissions are missing')
        for table in ['service_accounts','service_bills','service_uploads','service_document_versions','housing_relationships']:
            if not conn.execute(text("SELECT has_table_privilege(current_user,:table,'INSERT')"), {'table': table}).scalar_one():
                raise RuntimeError('Services insertion permissions are missing')
        for table, column in [('housing_relationships','usuario_id'), ('housing_relationships','valid_from'),
                              ('service_accounts','custodian_relationship_id'), ('service_bills','amount'),
                              ('service_uploads','blob_key'), ('service_document_versions','version')]:
            if conn.execute(text("SELECT has_column_privilege(current_user,:table,:column,'UPDATE')"), {'table': table, 'column': column}).scalar_one():
                raise RuntimeError('Services immutable fields are writable')
        for table in ['service_access_grants','service_module_settings','service_storage_limits']:
            if conn.execute(text("SELECT has_table_privilege(current_user,:table,'INSERT') OR has_table_privilege(current_user,:table,'UPDATE')"), {'table': table}).scalar_one():
                raise RuntimeError('Services configuration must remain read-only')
        triggers = conn.execute(text("""SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=current_schema()
            AND t.tgname IN ('service_upload_transition','service_relationship_revoke','service_bill_version')
            AND NOT t.tgisinternal AND t.tgenabled='O'""")).scalar_one()
        if triggers != 3:
            raise RuntimeError('Services migration guards are missing')
        for table in append_only_tables:
            if not conn.execute(text("""
                SELECT has_table_privilege(current_user,:table,'INSERT')
                    AND NOT has_any_column_privilege(current_user,:table,'UPDATE')
            """), {'table': table}).scalar_one():
                raise RuntimeError('CFE runtime permissions are not ready')
