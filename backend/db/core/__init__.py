"""
AUP_CORE — Dominio de Identidad y Alcance

Exporta modelos, engine y session para AUP_CORE.
"""

from .engine import engine_core, Base_CORE
from .session import SessionLocal_CORE, get_core_db
from .models import (
    AlexaAccount,
    SolicitudAcceso,
    # Enums
    ScopeStatus,
    AccessLevel,
    # Modelos
    MSP,
    ProviderContract,
    Condominio,
    CorporateOrganization,
    CorporateSite,
    CorporateDestination,
    CorporateMembership,
    CorporateSiteAssignment,
    Casa,
    Usuario,
    MSPMembership,
    UserTenantScope,
    Caseta,
    Visita,
    Evidencia,
    EventOutbox,
    MuseBinding,
    MusePairing,
    MuseNotice,
    SecurityOutbox,
    IdentityRetention,
)

__all__ = [
    "AlexaAccount",
    # Engine y Session
    "engine_core",
    "Base_CORE",
    "SessionLocal_CORE",
    "get_core_db",
    # Enums
    "ScopeStatus",
    "AccessLevel",
    # Modelos
    "MSP",
    "ProviderContract",
    "Condominio",
    "CorporateOrganization",
    "CorporateSite",
    "CorporateDestination",
    "CorporateMembership",
    "CorporateSiteAssignment",
    "Casa",
    "Usuario",
    "MSPMembership",
    "UserTenantScope",
    "Caseta",
    "Visita",
    "Evidencia",
    "EventOutbox",
    "MuseBinding",
    "MusePairing",
    "MuseNotice",
    "SecurityOutbox",
    "IdentityRetention",
]
