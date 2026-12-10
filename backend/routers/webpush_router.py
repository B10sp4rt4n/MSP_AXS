"""Authenticated device preferences; tenant and house always come from identity."""
import os
from datetime import datetime
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from backend.db.core import get_core_db, Usuario, WebPushSubscription
from backend.core.auth.dependencies import get_current_user
from backend.core.tenant.context import _set_postgres_tenant
from backend.services import webpush_notifications as push
from backend.services.event_outbox import contexto_evento, encolar_evento

router = APIRouter(prefix="/notificaciones", tags=["App residente"])


class Endpoint(BaseModel):
    endpoint: str = Field(min_length=1, max_length=2048)


class Subscribe(BaseModel):
    subscription: dict
    include_name: bool = False
    consent: Literal[True]


@router.get("/configuracion")
def configuration(db: Session = Depends(get_core_db), user: Usuario = Depends(get_current_user)):
    push.authorized_resident(db, user)
    active = push.enabled(user.condominio_id, user.casa_id)
    return {"enabled": active, "public_key": os.getenv("AXS_WEB_PUSH_VAPID_PUBLIC_KEY") if active else None}


@router.post("/suscripciones")
def subscribe(data: Subscribe, request: Request, db: Session = Depends(get_core_db), user: Usuario = Depends(get_current_user)):
    push.authorized_resident(db, user)
    if not push.enabled(user.condominio_id, user.casa_id):
        raise HTTPException(409, "Los avisos aún no están habilitados para este residencial")
    return push.subscribe(db, user, data.subscription, data.include_name, auditoria=contexto_evento(
        user, request.headers.get("Authorization", ""), entidad="webpush", accion="autorizar", motivo="Avisos activados con consentimiento"))


def owned_subscription(db, user, endpoint):
    # Revocation remains available after loss of scope; ownership is mandatory.
    if not user.condominio_id:
        return None
    _set_postgres_tenant(db, user.condominio_id)
    return db.query(WebPushSubscription).filter_by(subscription_id=push.endpoint_key(endpoint),
        usuario_id=user.usuario_id, condominio_id=user.condominio_id).with_for_update().first()


@router.post("/estado")
def status(data: Endpoint, db: Session = Depends(get_core_db), user: Usuario = Depends(get_current_user)):
    row = owned_subscription(db, user, data.endpoint)
    return {"active": bool(row and row.enabled and row.casa_id == user.casa_id),
            "include_name": bool(row and row.include_name)}


@router.post("/desactivar")
def unsubscribe(data: Endpoint, request: Request, db: Session = Depends(get_core_db), user: Usuario = Depends(get_current_user)):
    row = owned_subscription(db, user, data.endpoint)
    if row:
        row.enabled, row.disabled_at = False, datetime.utcnow()
        encolar_evento(db, row.condominio_id, row.subscription_id, contexto_evento(
            user, request.headers.get("Authorization", ""), entidad="webpush", accion="revocar", motivo="Avisos desactivados"),
            metadata={"canal": "webpush", "casa_id": row.casa_id})
        db.commit()
    return {"active": False}
