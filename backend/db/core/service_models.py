"""Services S1 schema. Imported explicitly; not registered by application startup.

S1 has no public API and stores no receipt bytes, service account numbers or
payment data. Apply the SQL migration before any future runtime integration.
"""
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, CheckConstraint, Column, DateTime, ForeignKey,
    ForeignKeyConstraint, Index, Integer, String, UniqueConstraint,
)
from sqlalchemy.types import TypeDecorator

from .engine import Base_CORE
from . import models as _identity_models  # noqa: F401 — resolve identity FKs


def utcnow():
    return datetime.now(timezone.utc)


class UTCInstant(TypeDecorator):
    """Require an explicit offset on write, including in SQLite tests."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Service instants require an explicit timezone")
        return value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class ServiceModuleSettings(Base_CORE):
    __tablename__ = "service_module_settings"
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False, server_default="false")
    timezone_name = Column(String, nullable=False, default="America/Mexico_City",
                           server_default="America/Mexico_City")


class HousingRelationship(Base_CORE):
    __tablename__ = "housing_relationships"
    relationship_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    casa_id = Column(String, nullable=False)
    usuario_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False)
    kind = Column(String, nullable=False)
    source_ref = Column(String, nullable=False)
    validated_by = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False)
    valid_from = Column(UTCInstant(), nullable=False, default=utcnow)
    valid_until = Column(UTCInstant())
    revoked_at = Column(UTCInstant())
    version = Column(Integer, nullable=False, default=1, server_default="1")
    __table_args__ = (
        ForeignKeyConstraint(["condominio_id", "casa_id"],
                             ["casas.condominio_id", "casas.casa_id"]),
        UniqueConstraint("condominio_id", "relationship_id", name="uq_housing_tenant_relationship"),
        UniqueConstraint("condominio_id", "casa_id", "relationship_id", name="uq_housing_tenant_home_relationship"),
        CheckConstraint("kind IN ('propietario', 'ocupante', 'autorizado')", name="ck_housing_kind"),
        CheckConstraint("length(trim(source_ref)) > 0", name="ck_housing_source"),
        CheckConstraint("valid_until IS NULL OR valid_until > valid_from", name="ck_housing_period"),
        CheckConstraint("version > 0", name="ck_housing_version"),
        Index("ix_housing_person_tenant", "usuario_id", "condominio_id"),
    )


class ServiceAccount(Base_CORE):
    """Authorization envelope for one future service dossier.

    Private custody belongs to one declared relationship, never to everybody
    sharing a home. The provider's legal account holder will be separate in S2.
    """
    __tablename__ = "service_accounts"
    account_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    scope = Column(String, nullable=False)
    casa_id = Column(String)
    custodian_relationship_id = Column(String)
    alias = Column(String, nullable=False)
    archived_at = Column(UTCInstant())
    __table_args__ = (
        UniqueConstraint("condominio_id", "account_id", name="uq_service_tenant_account"),
        ForeignKeyConstraint(["condominio_id", "casa_id", "custodian_relationship_id"],
                             ["housing_relationships.condominio_id", "housing_relationships.casa_id",
                              "housing_relationships.relationship_id"]),
        CheckConstraint("(scope = 'comun' AND casa_id IS NULL AND custodian_relationship_id IS NULL) OR "
                        "(scope = 'particular' AND casa_id IS NOT NULL AND custodian_relationship_id IS NOT NULL)",
                        name="ck_service_custody"),
        Index("ix_service_tenant_home", "condominio_id", "casa_id"),
    )


class ServiceAccessGrant(Base_CORE):
    """One non-transferable action on one dossier, with explicit provenance.

    No grant chains. Every use revalidates the issuer's original scope and
    relationship, the recipient's optional relationship, and current GOV.
    S4 will provide audited issuance/revocation APIs; S1 only evaluates grants.
    """
    __tablename__ = "service_access_grants"
    grant_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    account_id = Column(String, nullable=False)
    recipient_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False)
    recipient_relationship_id = Column(String)
    issuer_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False)
    issuer_scope_id = Column(Integer, nullable=False)
    issuer_relationship_id = Column(String)
    action = Column(String, nullable=False)
    purpose = Column(String, nullable=False)
    valid_from = Column(UTCInstant(), nullable=False, default=utcnow)
    valid_until = Column(UTCInstant(), nullable=False)
    revoked_at = Column(UTCInstant())
    version = Column(Integer, nullable=False, default=1, server_default="1")
    __table_args__ = (
        ForeignKeyConstraint(["condominio_id", "account_id"],
                             ["service_accounts.condominio_id", "service_accounts.account_id"]),
        ForeignKeyConstraint(["condominio_id", "issuer_scope_id"],
                             ["user_tenant_scope.tenant_id", "user_tenant_scope.id"]),
        ForeignKeyConstraint(["condominio_id", "issuer_relationship_id"],
                             ["housing_relationships.condominio_id", "housing_relationships.relationship_id"]),
        ForeignKeyConstraint(["condominio_id", "recipient_relationship_id"],
                             ["housing_relationships.condominio_id", "housing_relationships.relationship_id"]),
        CheckConstraint("action IN ('service.read', 'document.read', 'document.upload', 'bill.register', 'payment.report')",
                        name="ck_service_grant_action"),
        CheckConstraint("length(trim(purpose)) > 0", name="ck_service_grant_purpose"),
        CheckConstraint("valid_until > valid_from", name="ck_service_grant_period"),
        CheckConstraint("version > 0", name="ck_service_grant_version"),
        Index("ix_service_grant_recipient", "condominio_id", "recipient_id", "account_id"),
    )
