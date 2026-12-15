"""Read-only pre-deploy acceptance using normal API authentication and RLS.

No token, visitor name, endpoint or database credential is logged. The client
does not enter lifespan, so this check starts no delivery/audit workers.
"""
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def latest_closed_pilot_visit(tenant, house, unit):
    from backend.core.tenant.context import _set_postgres_tenant
    from backend.db.core import Visita
    from backend.db.core.session import SessionLocal_CORE

    with SessionLocal_CORE() as db:
        _set_postgres_tenant(db, tenant)
        visit = db.query(
            Visita.visita_id, Visita.entrada_registrada_en, Visita.salida_registrada_en,
        ).filter(
            Visita.condominio_id == tenant,
            Visita.destino_id == house,
            Visita.destino_tipo == "vivienda",
            Visita.casa_unidad == unit,
            Visita.estado == "salida_registrada",
            Visita.entrada_registrada_en.is_not(None),
            Visita.salida_registrada_en.is_not(None),
        ).order_by(Visita.salida_registrada_en.desc(), Visita.visita_id).first()
    if visit is None:
        raise RuntimeError("No completed visit found for the pilot household in the guard log")
    return visit


def main():
    external_history = os.getenv("AXS_RESIDENT_LIVE_HISTORY_ENABLED")
    if (os.getenv("APP_ENV") != "development"
            or os.getenv("NEON_DEV_ENDPOINT") != "ep-young-cherry-b5d13jph"
            or external_history not in {"true", "false"}
            or not os.getenv("SECRET_KEY") or os.getenv("SECRET_KEY") == "CHANGE_ME_IN_PRODUCTION"):
        raise RuntimeError("Resident acceptance environment mismatch")
    from backend.services.resident_live_history import HOUSE, TENANT, RESIDENT, check_source
    unit = "Pensamientos 36"
    if external_history == "true":
        check_source()
    else:
        pilot_visit = latest_closed_pilot_visit(TENANT, HOUSE, unit)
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
    if any(v["condominio_id"] != TENANT or v["casa_unidad"] != unit
           or v["destino_id"] not in {None, HOUSE} or v["destino_tipo"] not in {None, "vivienda"}
           for v in rows):
        raise RuntimeError("Resident history crossed household boundary")
    if external_history == "true":
        if entries < 24 or exits < 19:
            raise RuntimeError("Operational history is incomplete")
    else:
        actual = next((v for v in rows if v["visita_id"] == pilot_visit.visita_id), None)
        if (actual is None or not actual["entrada_registrada_en"] or not actual["salida_registrada_en"]
                or datetime.fromisoformat(actual["entrada_registrada_en"]) != pilot_visit.entrada_registrada_en.replace(tzinfo=timezone.utc)
                or datetime.fromisoformat(actual["salida_registrada_en"]) != pilot_visit.salida_registrada_en.replace(tzinfo=timezone.utc)):
            raise RuntimeError("Resident history does not match the pilot guard log")
    if client.get("/visitas/movimientos-residente/axs_demo_condo_a",
                  headers={"Authorization": "Bearer " + token}).status_code not in (403, 404):
        raise RuntimeError("Resident history crossed household boundary")
    source = "external" if external_history == "true" else "pilot guard log"
    print(f"RESIDENT_LIVE_API PASS: {source}; {entries} entries, {exits} exits; authenticated, no-store, household-scoped")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        detail = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        print("Resident live API acceptance failed: " + detail, file=sys.stderr)
        raise SystemExit(1)
