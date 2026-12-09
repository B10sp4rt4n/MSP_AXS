from sqlalchemy import Boolean, CheckConstraint, Column, Date, ForeignKey, ForeignKeyConstraint, Integer, JSON, String, Text, UniqueConstraint
from backend.db.core.engine import Base_CORE
from backend.db.core.service_models import UTCInstant, utcnow


class TreasurySettings(Base_CORE):
    __tablename__ = 'treasury_settings'
    condominio_id = Column(String, ForeignKey('condominios_exo.condominio_id'), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    release_stage = Column(String, nullable=False, default='piloto')
    timezone_name = Column(String, nullable=False, default='America/Mexico_City')
    version = Column(Integer, nullable=False, default=1)


class TreasuryAccess(Base_CORE):
    __tablename__ = 'treasury_access'
    access_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey('condominios_exo.condominio_id'), nullable=False)
    usuario_id = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    role = Column(String, nullable=False)
    origin_scope_id = Column(Integer)
    origin_msp_id = Column(String)
    origin_contract_id = Column(String)
    source_ref = Column(String, nullable=False)
    valid_from = Column(UTCInstant(), nullable=False, default=utcnow)
    valid_until = Column(UTCInstant())
    revoked_at = Column(UTCInstant())
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'origin_scope_id'], ['user_tenant_scope.tenant_id', 'user_tenant_scope.id']),
        UniqueConstraint('condominio_id', 'access_id', name='uq_treasury_access_tenant'),
        CheckConstraint("role IN ('consulta','conciliador')", name='ck_treasury_access_role'),
        CheckConstraint('(origin_scope_id IS NOT NULL AND origin_msp_id IS NULL AND origin_contract_id IS NULL) OR (origin_scope_id IS NULL AND origin_msp_id IS NOT NULL)', name='ck_treasury_access_origin'),
    )


class TreasuryReport(Base_CORE):
    __tablename__ = 'treasury_reports'
    report_id = Column(String, primary_key=True)
    condominio_id = Column(String, ForeignKey('condominios_exo.condominio_id'), nullable=False)
    reference_casa_id = Column(String)
    title = Column(String, nullable=False)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    currency = Column(String)
    snapshot = Column(JSON, nullable=False)
    fingerprint = Column(String, nullable=False)
    source_sha256 = Column(String, nullable=False)
    created_by = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    created_at = Column(UTCInstant(), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('condominio_id', 'report_id', name='uq_treasury_report_tenant'),
        UniqueConstraint('condominio_id', 'source_sha256', name='uq_treasury_report_source'),
        ForeignKeyConstraint(['condominio_id', 'reference_casa_id'], ['casas.condominio_id', 'casas.casa_id']),
    )


class TreasuryDocument(Base_CORE):
    __tablename__ = 'treasury_documents'
    document_id = Column(String, primary_key=True)
    condominio_id = Column(String, nullable=False)
    report_id = Column(String, nullable=False)
    case_id = Column(String)
    kind = Column(String, nullable=False)
    name = Column(String, nullable=False)
    mime_type = Column(String, nullable=False)
    size_bytes = Column(Integer, nullable=False)
    sha256 = Column(String, nullable=False)
    blob_key = Column(String, nullable=False)
    state = Column(String, nullable=False, default='pending')
    created_by = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    created_at = Column(UTCInstant(), nullable=False, default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'report_id'], ['treasury_reports.condominio_id', 'treasury_reports.report_id']),
        UniqueConstraint('condominio_id', 'report_id', 'document_id', name='uq_treasury_document_tenant'),
        CheckConstraint("state IN ('pending','ready')", name='ck_treasury_document_state'),
        CheckConstraint("(kind='source' AND case_id IS NULL) OR (kind='support' AND case_id IS NOT NULL)", name='ck_treasury_document_kind'),
    )


class TreasuryReview(Base_CORE):
    __tablename__ = 'treasury_reviews'
    review_id = Column(String, primary_key=True)
    condominio_id = Column(String, nullable=False)
    report_id = Column(String, nullable=False)
    case_id = Column(String, nullable=False)
    version = Column(Integer, nullable=False)
    status = Column(String, nullable=False)
    note = Column(Text, nullable=False)
    method = Column(String, nullable=False)
    document_ids = Column(JSON, nullable=False)
    fingerprint = Column(String, nullable=False)
    created_by = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    created_at = Column(UTCInstant(), nullable=False, default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'report_id'], ['treasury_reports.condominio_id', 'treasury_reports.report_id']),
        UniqueConstraint('condominio_id', 'report_id', 'case_id', 'version', name='uq_treasury_review_version'),
        CheckConstraint("status IN ('pendiente','en_revision','validada')", name='ck_treasury_review_status'),
        CheckConstraint('version > 0', name='ck_treasury_review_version'),
    )
