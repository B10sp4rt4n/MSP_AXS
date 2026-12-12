"""Read-only operational movements for the explicitly bound San Luis pilot.

The app keeps its Clerk instance and push subscriptions. A separate database
role can SELECT only two security-barrier views for one authorized household.
No production credentials, tokens, or QR values are returned to the browser.
"""
import copy
import os
from functools import lru_cache
from types import SimpleNamespace
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import create_engine, text

TENANT = "condo_b6b00ba13ba5"
HOUSE = "casa_727d0f6630"
RESIDENT = "8cc2f1dc-de70-4413-a3a0-3b70008e65af"
ROLE = "axs_p36_history"
ENDPOINT = "ep-rough-voice-b5vx4odv"


def selected(user):
    return bool(os.getenv("AXS_RESIDENT_LIVE_HISTORY_ENABLED", "").lower() == "true"
                and user and user.usuario_id == RESIDENT and user.rol == "RESIDENTE"
                and user.condominio_id == TENANT and user.casa_id == HOUSE
                and user.casa_unidad == "Pensamientos 36")


@lru_cache(maxsize=1)
def source_engine():
    url = os.environ["AXS_RESIDENT_HISTORY_DATABASE_URL"]
    parsed = urlsplit(url)
    host = (parsed.hostname or "").split(".")[0].removesuffix("-pooler")
    if (host != ENDPOINT or parsed.username != ROLE or parsed.path != "/neondb"
            or parsed.scheme != "postgresql+psycopg2"):
        raise RuntimeError("Operational history source mismatch")
    return create_engine(url, pool_pre_ping=True, pool_size=1, max_overflow=1,
                         connect_args={"connect_timeout": 5,
                                       "options": "-c default_transaction_read_only=on -c statement_timeout=5000"},
                         hide_parameters=True)


def read_source(engine=None):
    """One consistent read, including current production identity/scope binding."""
    with (engine or source_engine()).connect() as db:
        rows = db.execute(text("""
            SELECT h.usuario_id AS authorized_resident, v.*
            FROM axs_resident_p36.authorized_home h
            LEFT JOIN axs_resident_p36.movements v ON true
            ORDER BY v.created_at DESC, v.visita_id
        """)).mappings().all()
    if not rows:
        raise HTTPException(403, "La vinculación operativa de tu vivienda ya no está vigente")
    visits = []
    for row in rows:
        if row["authorized_resident"] != RESIDENT:
            raise RuntimeError("Operational history identity mismatch")
        if row["visita_id"] is None:
            continue
        if (row["condominio_id"] != TENANT or row["destino_id"] != HOUSE
                or row["destino_tipo"] != "vivienda" or row["casa_unidad"] != "Pensamientos 36"):
            raise RuntimeError("Operational history household mismatch")
        visits.append(SimpleNamespace(**{k: v for k, v in row.items() if k != "authorized_resident"}))
    return visits


def history(db, user):
    if not selected(user):
        return None
    from backend.services.webpush_notifications import authorized_resident
    authorized_resident(db, user, tenant=TENANT, house=HOUSE)
    try:
        return read_source()
    except HTTPException:
        raise
    except Exception:
        # Source failures must never masquerade as an empty history.
        raise HTTPException(503, "No pudimos consultar la bitácora de caseta. Vuelve a intentar.") from None


def enqueue_recent(db):
    from backend.db.core import Usuario
    from backend.services.webpush_notifications import enqueue_movement
    user = db.query(Usuario).filter_by(usuario_id=RESIDENT).first()
    if not selected(user):
        return
    visits = history(db, user)
    for visit in visits:
        # A visit may already have both movements by the next polling cycle.
        for kind in ("entrada", "salida"):
            if getattr(visit, f"{kind}_registrada_en", None):
                movement = copy.copy(visit)
                movement.estado = f"{kind}_registrada"
                enqueue_movement(db, movement)
    db.commit()


def check_source():
    engine = source_engine()
    with engine.connect() as db:
        safe = db.execute(text("""SELECT current_user=:role
            AND current_setting('transaction_read_only')='on'
            AND NOT has_table_privilege(current_user,'public.visitas','SELECT')
            AND NOT has_table_privilege(current_user,'public.visitas','INSERT,UPDATE,DELETE')
            AND NOT has_table_privilege(current_user,'public.usuarios','SELECT')
            AND NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=current_user
                            AND (rolsuper OR rolbypassrls))"""), {"role": ROLE}).scalar_one()
        if not safe:
            raise RuntimeError("Operational history role is not restricted")
    visits = read_source(engine)
    print(f"Operational household history verified: {len(visits)} visits; read-only role")


if __name__ == "__main__":
    check_source()
