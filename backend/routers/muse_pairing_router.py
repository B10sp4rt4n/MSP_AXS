"""Resident-only pairing, confirmation, status, and revocation."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints
from sqlalchemy.orm import Session
from typing import Annotated

from backend.core.auth.dependencies import get_current_user
from backend.db.core import Usuario, get_core_db
from backend.db.gov import get_gov_db
from backend.services import muse_pairing

router = APIRouter(prefix="/muse/piloto/{condominio_id}", tags=["Muse: vinculación"])


class StartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consentimiento: StrictBool


class VerifyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codigo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=10,
                                             pattern=r"^[0-9a-fA-F]{10}$")]


def session_token(request):
    return request.headers.get("Authorization", "").removeprefix("Bearer ")


def no_cache(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


@router.get("/vinculacion", dependencies=[Depends(no_cache)])
def status(condominio_id: str, db: Session = Depends(get_core_db),
           gov: Session = Depends(get_gov_db), user: Usuario = Depends(get_current_user)):
    return muse_pairing.status(db, gov, user, condominio_id)


@router.post("/vinculacion/iniciar", dependencies=[Depends(no_cache)])
def start(condominio_id: str, body: StartBody, request: Request,
          db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db),
          user: Usuario = Depends(get_current_user)):
    if body.consentimiento is not True:
        raise HTTPException(422, "Debes aceptar la vinculación de esta vivienda")
    return muse_pairing.start(db, gov, user, condominio_id, session_token(request))


@router.post("/vinculacion/confirmar", dependencies=[Depends(no_cache)])
def verify(condominio_id: str, body: VerifyBody, request: Request,
           db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db),
           user: Usuario = Depends(get_current_user)):
    return muse_pairing.verify(db, gov, user, condominio_id, body.codigo, session_token(request))


@router.post("/vinculacion/revocar", dependencies=[Depends(no_cache)])
def revoke(condominio_id: str, request: Request, db: Session = Depends(get_core_db),
           gov: Session = Depends(get_gov_db), user: Usuario = Depends(get_current_user)):
    return muse_pairing.revoke(db, gov, user, condominio_id, session_token(request))
