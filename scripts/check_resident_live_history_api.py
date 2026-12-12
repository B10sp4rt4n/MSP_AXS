"""Read-only pre-deploy acceptance using normal API authentication and RLS.

No token, visitor name, endpoint or database credential is logged. The client
does not enter lifespan, so this check starts no delivery/audit workers.
"""
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    if (os.getenv("APP_ENV") != "development"
            or os.getenv("NEON_DEV_ENDPOINT") != "ep-young-cherry-b5d13jph"
            or os.getenv("AXS_RESIDENT_LIVE_HISTORY_ENABLED") != "true"
            or not os.getenv("SECRET_KEY") or os.getenv("SECRET_KEY") == "CHANGE_ME_IN_PRODUCTION"):
        raise RuntimeError("Resident acceptance environment mismatch")
    from backend.services.resident_live_history import TENANT, RESIDENT, check_source
    check_source()
    from backend.main import app
    from backend.core.auth.jwt import create_access_token
    from fastapi.testclient import TestClient
    # Never enable request/header debug logs in an acceptance run.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    client = TestClient(app)
    path = f"/visitas/movimientos-residente/{TENANT}"
    if client.get(path).status_code != 401:
        raise RuntimeError("Resident history must require authentication")
    token = create_access_token(RESIDENT, "RESIDENTE")
    response = client.get(path, headers={"Authorization": "Bearer " + token})
    if response.status_code != 200:
        raise RuntimeError(f"Authenticated operational history HTTP {response.status_code}")
    if "no-store" not in response.headers.get("cache-control", ""):
        raise RuntimeError("Operational history must not be cached")
    rows = response.json()
    entries = sum(bool(v["entrada_registrada_en"]) for v in rows)
    exits = sum(bool(v["salida_registrada_en"]) for v in rows)
    if entries < 24 or exits < 19 or any(v["condominio_id"] != TENANT for v in rows):
        raise RuntimeError("Operational history is incomplete or outside its tenant")
    if client.get("/visitas/movimientos-residente/axs_demo_condo_a",
                  headers={"Authorization": "Bearer " + token}).status_code not in (403, 404):
        raise RuntimeError("Resident history crossed household boundary")
    print(f"RESIDENT_LIVE_API PASS: {entries} entries, {exits} exits; authenticated, no-store, household-scoped")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        detail = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        print("Resident live API acceptance failed: " + detail, file=sys.stderr)
        raise SystemExit(1)
