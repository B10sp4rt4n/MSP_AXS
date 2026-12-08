"""
AUP_CORE — Modelos de Identidad y Alcance

Responsabilidad: Declarar existencia de identidades y sus alcances operativos.

Contiene:
- Usuario (AUP_IDENTITY)
- MSP (proveedor de servicios)
- Condominio (AUP_TENANT)
- UserTenantScope (AUP_SCOPE)
- Caseta (infraestructura operativa)
- Visita (entidad de negocio)
- Evidencia (artefactos de operación)
"""

from sqlalchemy import Boolean, CheckConstraint, Column, Integer, String, Text, DateTime, ForeignKey, ForeignKeyConstraint, JSON, Enum as SQLEnum, UniqueConstraint, Index
from datetime import datetime
import enum

from .engine import Base_CORE


class AlexaAccount(Base_CORE):
    """Control-plane: signed Amazon account events can precede tenant linkage.

    No visitor data or OAuth tokens. Tenant/house bindings are snapshots,
    reauthorized against current Usuario and AUP_SCOPE on every use.
    """
    __tablename__ = "alexa_accounts"
    __table_args__ = (CheckConstraint(
        "(usuario_id IS NULL AND condominio_id IS NULL AND casa_id IS NULL AND linked_at IS NULL) OR "
        "(usuario_id IS NOT NULL AND condominio_id IS NOT NULL AND casa_id IS NOT NULL AND linked_at IS NOT NULL)",
        name="alexa_complete_binding"),)
    account_key = Column(String(64), primary_key=True)
    amazon_user_id = Column(String(1024), unique=True, nullable=False)
    usuario_id = Column(String, ForeignKey("usuarios.usuario_id"), index=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), index=True)
    casa_id = Column(String, ForeignKey("casas.casa_id"))
    linked_at = Column(DateTime)
    disabled_at = Column(DateTime)
    permission_at = Column(DateTime)
    permission_granted = Column(Boolean, nullable=False, default=False)
    subscription_at = Column(DateTime)
    subscribed = Column(Boolean, nullable=False, default=False)


# ═══════════════════════════════════════════════════════════════════════════
# ENUMS
# ═══════════════════════════════════════════════════════════════════════════

class ScopeStatus(str, enum.Enum):
    """Estados posibles de AUP_SCOPE"""
    ACTIVO = "activo"
    INACTIVO = "inactivo"
    SUSPENDIDO = "suspendido"
    REVOCADO = "revocado"


class AccessLevel(str, enum.Enum):
    """
    Niveles de acceso en AUP_SCOPE.
    Define DÓNDE una identidad puede actuar, no QUÉ puede hacer.
    """
    MSP_ADMIN = "msp_admin"
    ADMIN_CONDOMINIO = "admin_condominio"
    GUARDIA = "guardia"
    RESIDENTE = "residente"
    LECTURA = "lectura"


# ═══════════════════════════════════════════════════════════════════════════
# MSP (Proveedor de Servicios)
# ═══════════════════════════════════════════════════════════════════════════

class MSP(Base_CORE):
    """Proveedor de servicios de seguridad."""
    __tablename__ = "msps_exo"
    
    id = Column(Integer, primary_key=True, index=True)
    msp_id = Column(String, unique=True, index=True)
    nombre = Column(String)


# ═══════════════════════════════════════════════════════════════════════════
# CONDOMINIO (AUP_TENANT)
# ═══════════════════════════════════════════════════════════════════════════

class Condominio(Base_CORE):
    """
    AUP_TENANT: Contexto de aislamiento operativo.
    Cada condominio es un tenant independiente.
    """
    __tablename__ = "condominios_exo"
    
    id = Column(Integer, primary_key=True, index=True)
    condominio_id = Column(String, unique=True, index=True)
    msp_id = Column(String, ForeignKey("msps_exo.msp_id"))
    nombre = Column(String)
    reglas_acceso = Column(JSON, nullable=True)
    # La tabla fisica conserva su nombre legacy. La modalidad es de negocio,
    # no se infiere de viviendas ni del proveedor MSP.
    modalidad = Column(String(16), nullable=False, default="residencial", server_default="residencial")
    corporativo_habilitado = Column(Boolean, nullable=False, default=False, server_default="false")
    __table_args__ = (
        UniqueConstraint("condominio_id", "modalidad", name="uq_condominios_modalidad"),
        CheckConstraint("modalidad IN ('residencial', 'corporativo')", name="ck_condominios_modalidad"),
        CheckConstraint("NOT corporativo_habilitado OR modalidad = 'corporativo'",
                        name="ck_condominios_corporativo_habilitado"),
    )


class ProviderContract(Base_CORE):
    """Control-plane contract history; mutations serialize on the condominium."""
    __tablename__ = "provider_contracts"
    contract_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    msp_id = Column(String, ForeignKey("msps_exo.msp_id"), nullable=False)
    version = Column(Integer, nullable=False)
    evidence_ref = Column(String, nullable=False)
    opened_by = Column(String, nullable=False)
    opened_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    closed_at = Column(DateTime)
    open_event_uid = Column(String, nullable=False)
    close_event_uid = Column(String)
    close_receipt = Column(JSON)
    __table_args__ = (
        UniqueConstraint("condominio_id", "version", name="uq_provider_contract_version"),
        Index("uq_provider_contract_active", "condominio_id", unique=True,
              postgresql_where=closed_at.is_(None), sqlite_where=closed_at.is_(None)),
    )



# ═══════════════════════════════════════════════════════════════════════════
# CASA (Unidad dentro de un condominio)
# ═══════════════════════════════════════════════════════════════════════════

class Casa(Base_CORE):
    """Unidad habitacional dentro de un condominio (casa, depto, local)."""
    __tablename__ = "casas"

    id = Column(Integer, primary_key=True, index=True)
    casa_id = Column(String, unique=True, index=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    numero = Column(String, nullable=False)          # "A-12", "101", "Local 3"
    tipo = Column(String, default="casa")            # casa / depto / local
    descripcion = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


# ═══════════════════════════════════════════════════════════════════════════
# USUARIO (AUP_IDENTITY)
# ═══════════════════════════════════════════════════════════════════════════

class Usuario(Base_CORE):
    """
    AUP_IDENTITY: Entidad que puede autenticarse y operar en el sistema.
    Requiere AUP_SCOPE válido para actuar en un tenant.
    """
    __tablename__ = "usuarios"
    
    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(String, unique=True, index=True)
    clerk_id = Column(String, unique=True, index=True, nullable=True)  # Clerk user_id
    msp_id = Column(String)
    condominio_id = Column(String)  # Tenant principal (legacy, usar scope)
    casa_id = Column(String, ForeignKey("casas.casa_id"), nullable=True)
    casa_unidad = Column(String)    # Denormalizado de casa.numero (compat legado)
    nombre = Column(String)
    email = Column(String, unique=True, index=True)
    rol = Column(String)  # MSP_ADMIN, ADMIN_CONDOMINIO, GUARDIA, RESIDENTE
    password_hash = Column(Text, nullable=True)  # Nullable para usuarios Clerk
    celular = Column(String(16), nullable=True)  # E.164; nunca credencial de acceso
    celular_verified_at = Column(DateTime, nullable=True)
    celular_consent_at = Column(DateTime, nullable=True)
    creado = Column(DateTime, default=datetime.utcnow)


class MSPMembership(Base_CORE):
    """Membresía explícita del administrador en un proveedor de seguridad."""
    __tablename__ = "msp_memberships"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False, index=True)
    msp_id = Column(String, ForeignKey("msps_exo.msp_id"), nullable=False, index=True)
    estado = Column(String, nullable=False, default="activo")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    revoked_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("usuario_id", "msp_id", name="uq_msp_membership"),)


# ═══════════════════════════════════════════════════════════════════════════
# USER_TENANT_SCOPE (AUP_SCOPE)
# ═══════════════════════════════════════════════════════════════════════════

class UserTenantScope(Base_CORE):
    """
    AUP_SCOPE: Materialización explícita del alcance de una identidad sobre un tenant.
    
    Axiomas:
      1. Una identidad sin scope válido no existe operativamente en el tenant
      2. El scope NO se serializa en JWT (es dinámico)
      3. El sistema NO infiere alcance, lo VALIDA
    """
    __tablename__ = "user_tenant_scope"
    
    id = Column(Integer, primary_key=True, index=True)
    
    # AUP_IDENTITY que posee este scope
    usuario_id = Column(
        String,
        ForeignKey("usuarios.usuario_id"),
        nullable=False,
        index=True
    )
    
    # AUP_TENANT sobre el que aplica este scope
    tenant_id = Column(
        String,
        ForeignKey("condominios_exo.condominio_id"),
        nullable=False,
        index=True
    )
    
    # Nivel de acceso (DÓNDE puede actuar)
    access_level = Column(
        SQLEnum(AccessLevel),
        nullable=False
    )
    
    # Estado del scope
    estado = Column(
        SQLEnum(ScopeStatus),
        nullable=False,
        default=ScopeStatus.ACTIVO
    )
    
    # Timestamps de auditoría
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    revoked_at = Column(DateTime, nullable=True)
    
    # Metadatos adicionales
    metadata_json = Column(JSON, nullable=True)


# ═══════════════════════════════════════════════════════════════════════════
# AXS CORPORATIVO — catálogo separado del dominio de viviendas
# ═══════════════════════════════════════════════════════════════════════════

class CorporateOrganization(Base_CORE):
    """Perfil corporativo; FK compuesta impide usar un condominio residencial."""
    __tablename__ = "corporate_organizations"
    tenant_id = Column(String, primary_key=True)
    modalidad = Column(String(16), nullable=False, default="corporativo", server_default="corporativo")
    # Datos operativos del aviso; no guardar evidencias de titulares aquí.
    privacy_contact = Column(String(254), nullable=True)
    privacy_notice_url = Column(String(500), nullable=True)
    privacy_notice_version = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        CheckConstraint("modalidad = 'corporativo'", name="ck_corporate_org_mode"),
        ForeignKeyConstraint(
            ["tenant_id", "modalidad"],
            ["condominios_exo.condominio_id", "condominios_exo.modalidad"],
            name="fk_corporate_org_tenant_mode",
        ),
    )


class CorporateSite(Base_CORE):
    """Sede de empresa; no representa una casa ni un punto residencial."""
    __tablename__ = "corporate_sites"
    site_id = Column(String(40), primary_key=True)
    tenant_id = Column(String, ForeignKey("corporate_organizations.tenant_id"), nullable=False, index=True)
    nombre = Column(String(120), nullable=False)
    zona_horaria = Column(String(80), nullable=False, default="America/Mexico_City")
    activa = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        UniqueConstraint("tenant_id", "site_id", name="uq_corporate_site_tenant_id"),
    )


class CorporateDestination(Base_CORE):
    """Área de destino con sede y empresa congruentes, incluso por FK."""
    __tablename__ = "corporate_destinations"
    destination_id = Column(String(40), primary_key=True)
    tenant_id = Column(String, nullable=False, index=True)
    site_id = Column(String(40), nullable=False)
    nombre = Column(String(120), nullable=False)
    activa = Column(Boolean, nullable=False, default=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "site_id"], ["corporate_sites.tenant_id", "corporate_sites.site_id"],
            name="fk_corporate_destination_site",
        ),
        UniqueConstraint("tenant_id", "site_id", "nombre", name="uq_corporate_destination_name"),
    )


class CorporateMembership(Base_CORE):
    """Rol corporativo explicito por empresa, nunca heredado de Usuario.rol."""
    __tablename__ = "corporate_memberships"
    membership_id = Column(String(40), primary_key=True)
    tenant_id = Column(String, ForeignKey("corporate_organizations.tenant_id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False, index=True)
    rol = Column(String(16), nullable=False)
    estado = Column(String(12), nullable=False, default="activo")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_corporate_member_tenant_user"),
        CheckConstraint("rol IN ('owner','admin','host','reception')", name="ck_corporate_member_role"),
        CheckConstraint("estado IN ('activo','revocado')", name="ck_corporate_member_state"),
    )


class CorporateSiteAssignment(Base_CORE):
    """Asignación a sede; se requieren empresa/miembro/sede coincidentes."""
    __tablename__ = "corporate_site_assignments"
    assignment_id = Column(String(40), primary_key=True)
    tenant_id = Column(String, nullable=False, index=True)
    site_id = Column(String(40), nullable=False)
    user_id = Column(String, nullable=False)
    estado = Column(String(12), nullable=False, default="activo")
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "site_id"], ["corporate_sites.tenant_id", "corporate_sites.site_id"],
            name="fk_corporate_assignment_site",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"], ["corporate_memberships.tenant_id", "corporate_memberships.user_id"],
            name="fk_corporate_assignment_member",
        ),
        UniqueConstraint("tenant_id", "site_id", "user_id", name="uq_corporate_assignment"),
        CheckConstraint("estado IN ('activo','revocado')", name="ck_corporate_assignment_state"),
    )


# ═══════════════════════════════════════════════════════════════════════════
# CASETA (Infraestructura)
# ═══════════════════════════════════════════════════════════════════════════

class Caseta(Base_CORE):
    """Punto de control de acceso físico en un condominio."""
    __tablename__ = "casetas"
    
    id = Column(Integer, primary_key=True, index=True)
    caseta_id = Column(String, unique=True, index=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"))
    nombre = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)


# ═══════════════════════════════════════════════════════════════════════════
# VISITA (Entidad de Negocio)
# ═══════════════════════════════════════════════════════════════════════════

class Visita(Base_CORE):
    """Registro de visita autorizada a un condominio."""
    __tablename__ = "visitas"
    
    id = Column(Integer, primary_key=True, index=True)
    visita_id = Column(String, unique=True, index=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"))
    nombre_visitante = Column(String)
    proposito = Column(Text, nullable=True)
    autorizada_por = Column(String, ForeignKey("usuarios.usuario_id"), nullable=True)
    autorizada_en = Column(DateTime, nullable=True)
    destino_id = Column(String, ForeignKey("casas.casa_id"), nullable=True)
    destino_tipo = Column(String, nullable=True)
    destino_motivo = Column(Text, nullable=True)
    casa_unidad = Column(String)
    tipo_visita = Column(String)  # frecuente, eventual, proveedor
    vigencia = Column(DateTime)
    solicitud_remota_id = Column(String, nullable=True)
    autorizacion_remota_hasta = Column(DateTime, nullable=True)
    qr_token = Column(String, unique=True, nullable=True)
    qr_vigencia = Column(DateTime, nullable=True)
    estado = Column(String, default="pendiente")  # pendiente, activa, completada, cancelada
    entrada_registrada_en = Column(DateTime, nullable=True)
    salida_registrada_en = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


# ═══════════════════════════════════════════════════════════════════════════
# EVIDENCIA (Artefactos)
# ═══════════════════════════════════════════════════════════════════════════

class Evidencia(Base_CORE):
    """Evidencia fotográfica de entrada/salida de visitas."""
    __tablename__ = "evidencias"
    
    id = Column(Integer, primary_key=True, index=True)
    evidencia_id = Column(String, unique=True, index=True)
    visita_id = Column(String, ForeignKey("visitas.visita_id"), index=True)
    categoria = Column(String)  # entrada / salida
    sub_tipo = Column(String)   # visitante, ine_frente, ine_reverso, placas, vehiculo, documento
    archivo_url = Column(Text)
    hash_sha256 = Column(Text)
    guardia_id = Column(String, ForeignKey("usuarios.usuario_id"))
    metadata_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class EventOutbox(Base_CORE):
    """Evento capturado en la transacción CORE; el envío a EVENT es reintentable."""
    __tablename__ = "event_outbox"
    event_uid = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    delivered_at = Column(DateTime, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_error = Column(String, nullable=True)
    __table_args__ = (Index("ix_event_outbox_pending", "condominio_id", "delivered_at", "next_attempt_at"),)


class MuseBinding(Base_CORE):
    """A time-limited, verified resident/channel binding; never a phone number."""
    __tablename__ = "muse_bindings"
    binding_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    casa_id = Column(String, ForeignKey("casas.casa_id"), nullable=False)
    usuario_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False)
    consented_at = Column(DateTime, nullable=False)
    verified_at = Column(DateTime, nullable=False)
    starts_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    __table_args__ = (
        UniqueConstraint("binding_id", "condominio_id", name="uq_muse_binding_tenant"),
        UniqueConstraint("condominio_id", "usuario_id", "casa_id", name="uq_muse_binding_resident_home"),
    )


class MusePairing(Base_CORE):
    """One expiring challenge for the authenticated resident; no raw code."""
    __tablename__ = "muse_pairings"
    pairing_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    casa_id = Column(String, ForeignKey("casas.casa_id"), nullable=False)
    usuario_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False)
    code_hash = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    status = Column(String, nullable=False, default="awaiting")
    __table_args__ = (
        UniqueConstraint("condominio_id", "usuario_id", "casa_id", name="uq_muse_pairing_resident_home"),
    )


class MuseNotice(Base_CORE):
    """Separate notification queue; EVENT delivery is not WhatsApp delivery."""
    __tablename__ = "muse_notices"
    notice_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    binding_id = Column(String, nullable=False)
    event_uid = Column(String, ForeignKey("event_outbox.event_uid"), nullable=False)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    status = Column(String, nullable=False, default="queued")
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False)
    attempted_at = Column(DateTime, nullable=True)
    published_at = Column(DateTime, nullable=True)
    published_commit = Column(String, nullable=True)
    error_code = Column(String, nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(["binding_id", "condominio_id"],
                             ["muse_bindings.binding_id", "muse_bindings.condominio_id"]),
        UniqueConstraint("binding_id", "event_uid", name="uq_muse_notice_binding_event"),
        Index("ix_muse_notices_pending", "condominio_id", "binding_id", "status", "created_at"),
    )


class SecurityOutbox(Base_CORE):
    """Auditoría global de sesión/alcance: deliberadamente sin FK de condominio."""
    __tablename__ = "security_outbox"
    event_uid = Column(String, primary_key=True)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    delivered_at = Column(DateTime, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_error = Column(String, nullable=True)
    __table_args__ = (Index("ix_security_outbox_pending", "delivered_at", "next_attempt_at"),)


class IdentityRetention(Base_CORE):
    """One durable lifecycle per immutable ID pair; private references stay server-side."""
    __tablename__ = "identity_retention"
    visita_id = Column(String, ForeignKey("visitas.visita_id"), primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    captura_id = Column(String, nullable=False)
    policy_version = Column(String, nullable=False)
    captured_at = Column(DateTime, nullable=False)
    base_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    state = Column(String, nullable=False, default="active")
    hold_until = Column(DateTime)
    hold_owner = Column(String)
    hold_incident = Column(String)
    hold_reason = Column(String)
    snapshots = Column(JSON, nullable=False)
    audit_context = Column(JSON, nullable=False)
    operation_id = Column(String)
    claim_token = Column(String)
    claim_until = Column(DateTime)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False)
    last_error = Column(String)
    purged_at = Column(DateTime)
    event_uid = Column(String)
    __table_args__ = (Index("ix_identity_retention_due", "condominio_id", "state", "next_attempt_at"),)


class RecoveryCheckpoint(Base_CORE):
    """Recovery audit/checkpoint; incident identifier comes from deployment config."""
    __tablename__ = 'recovery_checkpoints'
    incident_id = Column(String, primary_key=True)
    phase = Column(String, nullable=False, default='locked')
    release_nonce = Column(String, nullable=True)
    report = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class SolicitudAcceso(Base_CORE):
    """Durable resident inbox; authorization never represents physical entry."""
    __tablename__ = "solicitudes_acceso"
    solicitud_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False, index=True)
    visita_id = Column(String, ForeignKey("visitas.visita_id"), nullable=False, index=True)
    destino_id = Column(String, ForeignKey("casas.casa_id"), nullable=False)
    solicitada_por = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False)
    destinatarios = Column(JSON, nullable=False)
    fingerprint = Column(String, nullable=False)
    estado = Column(String, nullable=False, default="pendiente")
    creada_en = Column(DateTime, nullable=False, default=datetime.utcnow)
    expira_en = Column(DateTime, nullable=False)
    respondida_por = Column(String, ForeignKey("usuarios.usuario_id"), nullable=True)
    respondida_en = Column(DateTime, nullable=True)
    consentimiento_en = Column(DateTime, nullable=True)


class ExternalIdentity(Base_CORE):
    """Private, self-declared references. Never a credential or an AUP_SCOPE."""
    __tablename__ = "external_identities"
    identity_id = Column(String, primary_key=True)
    usuario_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False, index=True)
    provider = Column(String(16), nullable=False)
    reference = Column(String(300), nullable=True)
    consent_at = Column(DateTime, nullable=False)
    consent_version = Column(String(40), nullable=False)
    verified_at = Column(DateTime, nullable=True)
    verification_method = Column(String(80), nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        UniqueConstraint("usuario_id", "provider", name="uq_external_identity_provider"),
        CheckConstraint("provider IN ('whatsapp', 'facebook', 'instagram', 'amazon')", name="external_provider"),
        CheckConstraint("(verified_at IS NULL AND verification_method IS NULL) OR "
                        "(verified_at IS NOT NULL AND verification_method IS NOT NULL)",
                        name="external_verification"),
        CheckConstraint("(revoked_at IS NULL AND reference IS NOT NULL) OR "
                        "(revoked_at IS NOT NULL AND reference IS NULL AND verified_at IS NULL)",
                        name="external_revocation"),
    )


class ArcoCase(Base_CORE):
    """Private assisted dossier; only opaque evidence references, never ID images."""
    __tablename__ = "arco_cases"
    __table_args__ = (
        CheckConstraint("state IN ('recibida','verificada','resuelta','ejecutando','cerrada')", name="arco_state"),
        CheckConstraint("version > 0 AND pending_actions >= 0", name="arco_version"),
    )
    case_id = Column(String(36), primary_key=True)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False, index=True)
    received_at = Column(DateTime, nullable=False)
    determination_due = Column(DateTime, nullable=False)
    execution_due = Column(DateTime)
    right = Column(String(20), nullable=False)
    subject_ref = Column(String(100), nullable=False)
    owner_id = Column(String(100), nullable=False)
    state = Column(String(20), nullable=False)
    outcome = Column(String(20))
    version = Column(Integer, nullable=False)
    pending_actions = Column(Integer, nullable=False)
    history = Column(JSON, nullable=False)
