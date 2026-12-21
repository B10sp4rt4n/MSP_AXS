"""Authenticated rehearsal only; intentionally no public WhatsApp webhook."""
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from backend.core.auth.dependencies import get_current_user
from backend.db.core import Usuario, get_core_db
from backend.db.gov import get_gov_db
from backend.schemas.whatsapp_pilot import PilotEnvelope
from backend.services import whatsapp_pilot

router = APIRouter(prefix="/whatsapp/piloto", tags=["WhatsApp: ensayo"])


@router.post("/preview")
def preview(data: PilotEnvelope, request: Request, response: Response,
            db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db),
            user: Usuario = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return whatsapp_pilot.preview(db, gov, user, data,
            request.headers.get("Authorization", "").removeprefix("Bearer "))
    except Exception:
        db.rollback()
        raise
