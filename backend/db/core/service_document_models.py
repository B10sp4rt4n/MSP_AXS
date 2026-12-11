"""S2 receipt metadata, immutable versions and durable upload intents."""
from sqlalchemy import (
    BigInteger, CheckConstraint, Column, Date, ForeignKey, ForeignKeyConstraint,
    Index, Integer, JSON, Numeric, String, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from .engine import Base_CORE
from .service_models import UTCInstant, utcnow


class ServiceBill(Base_CORE):
    __tablename__ = 'service_bills'
    bill_id = Column(String, primary_key=True)
    condominio_id = Column(String, nullable=False)
    account_id = Column(String, nullable=False)
    reference = Column(String, nullable=False)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    issued_on = Column(Date, nullable=False)
    due_on = Column(Date, nullable=False)
    amount = Column(Numeric(16, 2), nullable=False)
    currency = Column(String, nullable=False)
    current_version = Column(Integer, nullable=False, default=1)
    created_by = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    created_at = Column(UTCInstant(), nullable=False, default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'account_id'], ['service_accounts.condominio_id', 'service_accounts.account_id']),
        UniqueConstraint('condominio_id', 'account_id', 'bill_id', name='uq_bill_tenant_account'),
        CheckConstraint('period_end >= period_start', name='ck_bill_period'),
        CheckConstraint('amount >= 0', name='ck_bill_amount'),
        CheckConstraint("currency IN ('MXN','USD')", name='ck_bill_currency'),
        CheckConstraint('current_version > 0', name='ck_bill_version'),
        Index('ix_bill_account_period', 'condominio_id', 'account_id', 'period_start'),
    )


class ServiceUpload(Base_CORE):
    __tablename__ = 'service_uploads'
    operation_id = Column(String, primary_key=True)
    condominio_id = Column(String, nullable=False)
    account_id = Column(String, nullable=False)
    bill_id = Column(String, nullable=False)  # bill may not exist until final commit
    actor_id = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    blob_key = Column(String, nullable=False, unique=True)
    sha256 = Column(String(64), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    mime_type = Column(String, nullable=False)
    state = Column(String, nullable=False, default='staged')
    created_at = Column(UTCInstant(), nullable=False, default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'account_id'], ['service_accounts.condominio_id', 'service_accounts.account_id']),
        UniqueConstraint('condominio_id', 'account_id', 'operation_id', name='uq_upload_tenant_account'),
        CheckConstraint("state IN ('staged','attached','cleanup_pending','deleted')", name='ck_upload_state'),
        CheckConstraint('size_bytes > 0 AND size_bytes <= 10485760', name='ck_upload_size'),
        CheckConstraint("mime_type IN ('application/pdf','image/jpeg','image/png')", name='ck_upload_mime'),
        Index('ix_service_upload_cleanup', 'condominio_id', 'state', 'created_at'),
    )


class ServiceDocumentVersion(Base_CORE):
    __tablename__ = 'service_document_versions'
    version_id = Column(String, primary_key=True)  # operation_id is the stable retry key
    condominio_id = Column(String, nullable=False)
    account_id = Column(String, nullable=False)
    bill_id = Column(String, nullable=False)
    version = Column(Integer, nullable=False)
    created_by = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    created_at = Column(UTCInstant(), nullable=False, default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'account_id', 'bill_id'],
                             ['service_bills.condominio_id', 'service_bills.account_id', 'service_bills.bill_id']),
        ForeignKeyConstraint(['condominio_id', 'account_id', 'version_id'],
                             ['service_uploads.condominio_id', 'service_uploads.account_id', 'service_uploads.operation_id']),
        UniqueConstraint('condominio_id', 'bill_id', 'version', name='uq_document_bill_version'),
        CheckConstraint('version > 0', name='ck_document_version'),
    )


class ServiceStorageLimit(Base_CORE):
    __tablename__ = 'service_storage_limits'
    condominio_id = Column(String, ForeignKey('condominios_exo.condominio_id'), primary_key=True)
    max_bytes = Column(BigInteger, nullable=False)
    max_files = Column(Integer, nullable=False)
    __table_args__ = (CheckConstraint('max_bytes > 0 AND max_files > 0', name='ck_service_storage_limit'),)


class ServiceReceiptReading(Base_CORE):
    """Append-only draft, keyed to an existing private document version."""
    __tablename__ = 'service_receipt_readings'
    condominio_id = Column(String, primary_key=True)
    bill_id = Column(String, primary_key=True)
    source_version = Column(Integer, primary_key=True)
    account_id = Column(String, nullable=False)
    parser_version = Column(String(40), nullable=False)
    data = Column(JSON().with_variant(JSONB(), 'postgresql'), nullable=False)
    created_by = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    created_at = Column(UTCInstant(), nullable=False, default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'account_id', 'bill_id'],
                             ['service_bills.condominio_id', 'service_bills.account_id', 'service_bills.bill_id']),
        ForeignKeyConstraint(['condominio_id', 'bill_id', 'source_version'],
                             ['service_document_versions.condominio_id', 'service_document_versions.bill_id',
                              'service_document_versions.version']),
    )


class ServiceReceiptReadingReview(Base_CORE):
    """One immutable human decision per reading and PDF version."""
    __tablename__ = 'service_receipt_reading_reviews'
    condominio_id = Column(String, primary_key=True)
    bill_id = Column(String, primary_key=True)
    source_version = Column(Integer, primary_key=True)
    decision = Column(String(20), nullable=False)
    reviewed_by = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    reviewed_at = Column(UTCInstant(), nullable=False, default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'bill_id', 'source_version'],
                             ['service_receipt_readings.condominio_id', 'service_receipt_readings.bill_id',
                              'service_receipt_readings.source_version']),
        CheckConstraint("decision IN ('confirmed', 'needs_review')", name='ck_service_receipt_review_decision'),
    )


class ServiceReceiptAmountGrant(Base_CORE):
    """Append-only invitation for one recipient, PDF version, and fixed action."""
    __tablename__ = 'service_receipt_amount_grants'
    condominio_id = Column(String, primary_key=True)
    grant_id = Column(String, primary_key=True)
    bill_id = Column(String, nullable=False)
    account_id = Column(String, nullable=False)
    source_version = Column(Integer, nullable=False)
    document_id = Column(String, nullable=False)
    issuer_id = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    issuer_relationship_id = Column(String, nullable=False)
    recipient_id = Column(String, ForeignKey('usuarios.usuario_id'), nullable=False)
    issued_at = Column(UTCInstant(), nullable=False)
    expires_at = Column(UTCInstant(), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'bill_id', 'source_version'],
                             ['service_receipt_reading_reviews.condominio_id', 'service_receipt_reading_reviews.bill_id',
                              'service_receipt_reading_reviews.source_version']),
        ForeignKeyConstraint(['condominio_id', 'account_id', 'bill_id'],
                             ['service_bills.condominio_id', 'service_bills.account_id', 'service_bills.bill_id']),
        CheckConstraint('issuer_id <> recipient_id AND expires_at > issued_at', name='ck_service_receipt_amount_grant'),
    )


class ServiceReceiptAmountOpening(Base_CORE):
    """One explicit activation; subsequent views never mutate its deadline."""
    __tablename__ = 'service_receipt_amount_openings'
    condominio_id = Column(String, primary_key=True)
    grant_id = Column(String, primary_key=True)
    opened_at = Column(UTCInstant(), nullable=False)
    expires_at = Column(UTCInstant(), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(['condominio_id', 'grant_id'],
                             ['service_receipt_amount_grants.condominio_id', 'service_receipt_amount_grants.grant_id']),
        CheckConstraint('expires_at > opened_at', name='ck_service_receipt_amount_opening'),
    )
