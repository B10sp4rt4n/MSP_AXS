"""Read-only release gate for the explicitly selected resident pilot."""
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    expected = os.environ["AXS_WEB_PUSH_EXPECTED_ENDPOINT"]
    if os.getenv("APP_ENV") != "development" or os.getenv("NEON_DEV_ENDPOINT") != expected:
        raise RuntimeError("Web Push pilot environment mismatch")
    for name in ("DATABASE_CORE_URL", "DATABASE_EVENT_URL", "DATABASE_GOV_URL"):
        host = (urlsplit(os.environ[name]).hostname or "").split(".")[0].removesuffix("-pooler")
        if host != expected:
            raise RuntimeError("Web Push database is outside the selected pilot")
    from sqlalchemy import create_engine, text
    with create_engine(os.environ["DATABASE_CORE_URL"]).connect() as db:
        for table in ("webpush_subscriptions", "webpush_deliveries"):
            row = db.execute(text("SELECT c.relrowsecurity,c.relforcerowsecurity,pg_get_userbyid(c.relowner)=current_user AS owns_table,has_table_privilege(current_user,c.oid,'SELECT') AND has_table_privilege(current_user,c.oid,'INSERT') AND has_table_privilege(current_user,c.oid,'UPDATE') AND has_table_privilege(current_user,c.oid,'DELETE') AS can_operate FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname=:table"), {"table": table}).mappings().one()
            if not row["relrowsecurity"] or not row["relforcerowsecurity"] or row["owns_table"] or not row["can_operate"]:
                raise RuntimeError("Web Push migration or runtime permissions missing")
    print("Web Push pilot endpoint, schema and runtime permissions verified")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Web Push pilot gate failed: " + type(error).__name__, file=sys.stderr)
        raise SystemExit(1)
