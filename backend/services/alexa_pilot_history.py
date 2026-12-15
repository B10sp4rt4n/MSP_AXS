"""Read the San Luis pilot guard log for the explicitly linked Alexa resident."""
import os
from functools import lru_cache

import certifi
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

DATABASE_URL_VAR = "AXS_ALEXA_P36_HISTORY_DATABASE_URL"
HOST = "ep-young-cherry-b5d13jph.c-7.us-east-2.aws.neon.tech"
ROLE = "axs_alexa_p36_reader"
RESIDENT = "8cc2f1dc-de70-4413-a3a0-3b70008e65af"
TENANT = "condo_b6b00ba13ba5"
HOUSE = "casa_727d0f6630"

MOVEMENT = text("""
    SELECT visita_id, nombre_visitante, entrada_registrada_en, salida_registrada_en
    FROM axs_alexa_p36.latest_movement
""")


def selected(usuario, tenant, house):
    return (usuario.usuario_id, usuario.rol, tenant, house) == (RESIDENT, "RESIDENTE", TENANT, HOUSE) and bool(
        os.getenv(DATABASE_URL_VAR)
    )


@lru_cache(maxsize=1)
def source_engine():
    url = make_url(os.environ[DATABASE_URL_VAR])
    if (url.drivername != "postgresql+psycopg2" or url.host != HOST or url.port not in (None, 5432)
            or url.database != "neondb" or url.username != ROLE or not url.password or url.query):
        raise RuntimeError("Invalid Alexa pilot history source")
    return create_engine(
        url, pool_size=1, max_overflow=1, pool_timeout=2, pool_pre_ping=True, hide_parameters=True,
        connect_args={
            "connect_timeout": 3, "sslmode": "verify-full", "sslrootcert": certifi.where(),
            "options": "-c default_transaction_read_only=on -c statement_timeout=2500",
        },
    )


def latest_movement():
    try:
        with source_engine().connect() as connection:
            row = connection.execute(MOVEMENT).one_or_none()
    except (SQLAlchemyError, RuntimeError, ValueError):
        raise HTTPException(503, "No pudimos consultar la bitácora del piloto") from None
    if row is None:
        raise HTTPException(403, "La vinculación del piloto ya no está vigente")
    return row if row.visita_id is not None else None


def check_source():
    if not os.getenv(DATABASE_URL_VAR):
        return
    try:
        with source_engine().connect() as connection:
            restricted = connection.execute(text("""
                SELECT current_user = :role
                  AND current_setting('transaction_read_only') = 'on'
                  AND NOT has_table_privilege(current_user, 'public.visitas', 'SELECT,INSERT,UPDATE,DELETE')
                  AND NOT has_table_privilege(current_user, 'public.usuarios', 'SELECT')
                  AND NOT EXISTS (
                    SELECT 1 FROM pg_roles
                    WHERE rolname = current_user AND (rolsuper OR rolbypassrls)
                  )
            """), {"role": ROLE}).scalar_one()
        if not restricted:
            raise RuntimeError("Unexpected Alexa pilot role privileges")
        movement = latest_movement()
    except Exception:
        raise SystemExit("AXS Alexa pilot history verification failed") from None
    print("AXS Alexa pilot history verified: read-only, linked household, " +
          ("recent movement available" if movement is not None else "no recent movement"))


if __name__ == "__main__":
    check_source()
