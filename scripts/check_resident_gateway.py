"""Read-only deployment checks; no startup DDL or synthetic access records."""
import base64
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    from sqlalchemy import text
    from backend.resident_gateway import ISSUER, RESIDENT, bound_resident
    if os.getenv("AXS_RESIDENT_GATEWAY_ENABLED") != "true":
        raise RuntimeError("Gateway must be explicitly enabled")
    pk = os.environ["CLERK_PUBLISHABLE_KEY"].split("_", 2)[-1]
    domain = base64.b64decode(pk + "=" * (-len(pk) % 4)).decode().rstrip("$")
    if ("https://" + domain != ISSUER or os.getenv("CLERK_JWT_ISSUER") != ISSUER
            or os.getenv("CLERK_JWKS_URL") != ISSUER + "/.well-known/jwks.json"
            or os.getenv("CLERK_JWT_PUBLIC_KEY")):
        raise RuntimeError("Pilot issuer must be explicitly pinned")
    for name, database in (("CORE", "neondb"), ("EVENT", "aup_event"), ("GOV", "aup_gov")):
        parsed = urlsplit(os.environ[f"DATABASE_{name}_URL"])
        host = (parsed.hostname or "").split(".")[0].removesuffix("-pooler")
        if host != "ep-rough-voice-b5vx4odv" or parsed.path != "/" + database:
            raise RuntimeError("Gateway database endpoint mismatch")
    from backend.db.core import Usuario
    from backend.db.core.session import SessionLocal_CORE
    from backend.db.gov.session import SessionLocal_GOV
    from backend.core.gov.policy import evaluar_politica
    from backend.core.scope.msp_boundary import require_condominio
    from backend.db.core import AccessLevel
    from backend.core.auth.jwt import _fetch_clerk_jwks
    from scripts.check_runtime_permissions import check_connection
    from backend.db.event import engine_event
    from backend.db.gov import engine_gov
    for name, engine in (("EVENT", engine_event), ("GOV", engine_gov)):
        with engine.connect() as db:
            check_connection(db, name)
    with SessionLocal_CORE() as db, SessionLocal_GOV() as gov:
        user = bound_resident(db, db.query(Usuario).filter_by(usuario_id=RESIDENT).one())
        require_condominio(db, gov, user, "condo_b6b00ba13ba5", AccessLevel.RESIDENTE)
        safe = db.execute(text("""SELECT current_user='axs_core_app'
          AND c.relrowsecurity AND c.relforcerowsecurity
          AND pg_get_userbyid(c.relowner)<>current_user
          AND has_table_privilege(current_user,c.oid,'SELECT')
          AND has_table_privilege(current_user,c.oid,'INSERT')
          AND has_table_privilege(current_user,c.oid,'UPDATE')
          FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='public' AND c.relname='resident_gateway_operations'""")).scalar_one()
        if not safe:
            raise RuntimeError("Gateway operation migration or runtime RLS missing")
        allowed, _ = evaluar_politica(gov, "generar_qr", "condo_b6b00ba13ba5", None, {"dias_vigencia": 7})
        if not allowed:
            raise RuntimeError("Operational QR policy does not allow this request")
    if not _fetch_clerk_jwks():
        raise RuntimeError("Pilot verification keys are not available")
    print("RESIDENT_GATEWAY PASS: operational CORE/EVENT/GOV; scoped resident; QR policy; forced RLS; no DDL")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        detail = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        print("Resident gateway gate failed: " + detail, file=sys.stderr)
        raise SystemExit(1)
