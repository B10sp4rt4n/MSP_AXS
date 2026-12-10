"""Device consent and durable movement delivery. Both tables are tenant data."""
from datetime import datetime
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Index
from .engine import Base_CORE


class WebPushSubscription(Base_CORE):
    __tablename__ = "webpush_subscriptions"
    subscription_id = Column(String(64), primary_key=True)  # SHA-256 of endpoint
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False, index=True)
    usuario_id = Column(String, ForeignKey("usuarios.usuario_id"), nullable=False, index=True)
    casa_id = Column(String, ForeignKey("casas.casa_id"), nullable=False)
    subscription = Column(JSON, nullable=False)
    include_name = Column(Boolean, nullable=False, default=False)
    enabled = Column(Boolean, nullable=False, default=True)
    subscribed_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    disabled_at = Column(DateTime)


class WebPushDelivery(Base_CORE):
    __tablename__ = "webpush_deliveries"
    delivery_id = Column(String(64), primary_key=True)
    event_id = Column(String(64), nullable=False)
    subscription_id = Column(String(64), ForeignKey("webpush_subscriptions.subscription_id"), nullable=False)
    condominio_id = Column(String, ForeignKey("condominios_exo.condominio_id"), nullable=False)
    usuario_id = Column(String, nullable=False)
    casa_id = Column(String, nullable=False)
    subscribed_at = Column(DateTime, nullable=False)
    visita_id = Column(String, nullable=False)
    movimiento = Column(String(8), nullable=False)
    occurred_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    status = Column(String(16), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    accepted_at = Column(DateTime)
    last_error = Column(String(64))
    __table_args__ = (Index("ix_webpush_delivery_pending", "condominio_id", "status", "next_attempt_at"),)
