"""Read-only operational-link release gate; never creates a test invitation."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    import httpx
    from backend.core.resident_operation_proxy import gateway_url
    from backend.db.core import Usuario
    from backend.db.core.session import SessionLocal_CORE
    from backend.services.resident_live_history import RESIDENT, TENANT, HOUSE
    from backend.services.webpush_notifications import authorized_resident
    if os.getenv("AXS_RESIDENT_OPERATIONS_ENABLED") != "true":
        raise RuntimeError("Operational invitations must be explicitly enabled")
    with SessionLocal_CORE() as db:
        user = db.query(Usuario).filter_by(usuario_id=RESIDENT).one()
        authorized_resident(db, user, tenant=TENANT, house=HOUSE)
        if user.clerk_id != "user_3Jxx0xKxi59fgRM9YCEUPGXsuRb":
            raise RuntimeError("Pilot identity binding changed")
    url = gateway_url()
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        if client.get(url + "/health").status_code != 200:
            raise RuntimeError("Operational gateway is not healthy")
        denied = client.get(url + "/preregistro/reloj")
        if denied.status_code != 401 or "no-store" not in denied.headers.get("cache-control", ""):
            raise RuntimeError("Operational gateway must require a private session")
    print("RESIDENT_OPERATIONS PASS: installed identity and household; operational gateway healthy; authentication required")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        detail = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        print("Resident operations gate failed: " + detail, file=sys.stderr)
        raise SystemExit(1)
