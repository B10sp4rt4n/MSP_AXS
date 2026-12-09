"""Startup gate: schema is migration-owned and runtime privileges are bounded."""
from sqlalchemy import text

TABLES = ('treasury_settings','treasury_access','treasury_reports','treasury_documents','treasury_reviews')


def check_schema(engine):
    if engine.dialect.name != 'postgresql':
        raise RuntimeError('Treasury requires migrated PostgreSQL')
    with engine.connect() as conn:
        role = conn.execute(text('SELECT rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole OR rolreplication FROM pg_roles WHERE rolname=current_user')).scalar_one()
        memberships = conn.execute(text('SELECT count(*) FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=current_user)')).scalar_one()
        if role or memberships or conn.execute(text("SELECT has_schema_privilege(current_user,current_schema(),'CREATE')")).scalar_one():
            raise RuntimeError('Treasury runtime privileges are elevated')
        for name in TABLES:
            row = conn.execute(text('''SELECT c.relrowsecurity,c.relforcerowsecurity,
                pg_get_userbyid(c.relowner)=current_user AS owned,
                has_table_privilege(current_user,c.oid,'SELECT') AS readable,
                has_table_privilege(current_user,c.oid,'DELETE') OR has_table_privilege(current_user,c.oid,'TRUNCATE') AS can_delete,
                (SELECT count(*) FROM pg_policy p WHERE p.polrelid=c.oid) AS policies
                FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname=current_schema() AND c.relname=:name'''), {'name':name}).mappings().one_or_none()
            if not row or not row['relrowsecurity'] or not row['relforcerowsecurity'] or row['owned'] or not row['readable'] or row['can_delete'] or row['policies']!=1:
                raise RuntimeError('Treasury schema isolation is not ready')
            writable = name in ('treasury_reports','treasury_documents','treasury_reviews')
            if conn.execute(text("SELECT has_table_privilege(current_user,:name,'INSERT')"), {'name':name}).scalar_one() != writable:
                raise RuntimeError('Treasury insert permissions are not ready')
            if name != 'treasury_documents' and conn.execute(text("SELECT has_any_column_privilege(current_user,:name,'UPDATE')"), {'name':name}).scalar_one():
                raise RuntimeError('Treasury history or configuration is writable')
        if not conn.execute(text("SELECT has_column_privilege(current_user,'treasury_documents','state','UPDATE') AND NOT has_column_privilege(current_user,'treasury_documents','blob_key','UPDATE')")).scalar_one():
            raise RuntimeError('Treasury document permissions are not ready')
        if not conn.execute(text("SELECT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='treasury_documents'::regclass AND tgname='treasury_document_transition' AND tgenabled='O' AND NOT tgisinternal)")).scalar_one():
            raise RuntimeError('Treasury document guard is missing')
