"""
AUP_CORE — Motor de Base de Datos (Identidad y Alcance)

Responsabilidad: Conectar con aup_core (identidades, alcances, operaciones)
"""

import os
from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.pool import NullPool
from backend.services.ecc_demand import demand_connections

# Variable de entorno específica para AUP_CORE
DATABASE_CORE_URL = os.getenv(
    "DATABASE_CORE_URL",
    "sqlite:///./axs_core.db"  # Fallback para desarrollo local
)

# Motor SQLAlchemy para AUP_CORE
_is_sqlite = "sqlite" in DATABASE_CORE_URL
engine_core = create_engine(
    DATABASE_CORE_URL,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    poolclass=NullPool if _is_sqlite or demand_connections() else None,
    pool_pre_ping=not _is_sqlite and not demand_connections(),
    pool_recycle=300 if not _is_sqlite and not demand_connections() else -1,
    echo=False
)

# Base declarativa para modelos CORE
Base_CORE = declarative_base()
