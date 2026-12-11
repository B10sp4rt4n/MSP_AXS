"""Services S2: authenticated metadata and private, audited file delivery."""
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.routing import APIRoute
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.core.auth.dependencies import get_current_user
from backend.db.core import get_core_db, Usuario
from backend.db.gov import get_gov_db
from backend.services.event_outbox import contexto_evento
from backend.services import service_receipts as service
from backend.services import service_receipt_readings as readings
from backend.services import service_receipt_amount_demo as amount_demo
from backend.services.service_inputs import AccountInput, AmountGrantInput, BillInput, ReadingReviewInput, RelationshipInput, RevocationInput, VersionInput


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def wrapped(request):
            try:
                response = await handler(request)
                response.headers.update(service.CACHE)
                return response
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), **service.CACHE}
                raise
            except RequestValidationError:
                raise HTTPException(422, 'Revisa los datos de la solicitud', headers=service.CACHE)
            except IntegrityError:
                raise HTTPException(409, 'Los datos cambiaron; actualiza la consulta y vuelve a intentar', headers=service.CACHE)
            except SQLAlchemyError as exc:
                logging.getLogger('axs.services').warning('Services database failure (%s)', type(exc).__name__)
                service.unavailable()
            except Exception as exc:
                logging.getLogger('axs.services').warning('Services operation failure (%s)', type(exc).__name__)
                service.unavailable()
        return wrapped


router = APIRouter(prefix='/servicios', tags=['Servicios y recibos'], route_class=PrivateRoute)


def context(condominio_id: str, relationship: str | None = Query(default=None, max_length=100),
            admin_scope_id: int | None = None, purpose: str = Query(default='gestion_personal', min_length=1, max_length=80)):
    return service.ServiceContext(condominio_id, relationship, admin_scope_id, purpose)


def actor_audit(request, actor):
    return contexto_evento(actor, request.headers.get('Authorization', '').removeprefix('Bearer '),
                          entidad='servicio', accion='consultar', motivo='Operación de servicios')


@router.get('/contextos')
def contexts(request: Request, db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db),
             actor: Usuario = Depends(get_current_user)):
    return service.contexts(db, gov, actor.usuario_id, actor_audit(request, actor))


@router.get('/{condominio_id}/catalogo-vinculos')
def catalog(request: Request, ctx=Depends(context), db: Session = Depends(get_core_db),
            gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return service.relationship_catalog(db, gov, actor.usuario_id, ctx, actor_audit(request, actor))


@router.get('/{condominio_id}/relaciones')
def relationships(request: Request, ctx=Depends(context), db: Session = Depends(get_core_db),
                  gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return service.list_relationships(db, gov, actor.usuario_id, ctx, actor_audit(request, actor))


@router.post('/{condominio_id}/relaciones')
def validate(body: RelationshipInput, request: Request, ctx=Depends(context), db: Session = Depends(get_core_db),
             gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return service.validate_relationship(db, gov, actor.usuario_id, ctx, body, actor_audit(request, actor))


@router.post('/{condominio_id}/relaciones/{relationship_id}/revocar')
def revoke(relationship_id: str, body: RevocationInput, request: Request, ctx=Depends(context),
           db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return service.revoke_relationship(db, gov, actor.usuario_id, ctx, relationship_id, body, actor_audit(request, actor))


@router.get('/{condominio_id}/expedientes')
def accounts(request: Request, ctx=Depends(context), db: Session = Depends(get_core_db),
             gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return service.list_accounts(db, gov, actor.usuario_id, ctx, actor_audit(request, actor))


@router.post('/{condominio_id}/expedientes')
def create_account(body: AccountInput, request: Request, ctx=Depends(context), db: Session = Depends(get_core_db),
                   gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return service.create_account(db, gov, actor.usuario_id, ctx, body, actor_audit(request, actor))


@router.get('/{condominio_id}/expedientes/{account_id}/recibos')
def bills(account_id: str, request: Request, ctx=Depends(context), db: Session = Depends(get_core_db),
          gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return service.list_bills(db, gov, actor.usuario_id, ctx, account_id, actor_audit(request, actor))


def parse_metadata(body_type, metadata):
    try:
        return body_type.model_validate_json(metadata)
    except ValidationError:
        raise HTTPException(422, 'Revisa las fechas, el importe y los datos del recibo', headers=service.CACHE)


@router.post('/{condominio_id}/expedientes/{account_id}/recibos')
def upload_bill(account_id: str, request: Request, metadata: str = Form(max_length=3000),
                archivo: UploadFile = File(), ctx=Depends(context), db: Session = Depends(get_core_db),
                gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    body = parse_metadata(BillInput, metadata)
    return service.save_document(db, gov, actor.usuario_id, ctx, account_id, str(body.bill_id), body,
                                 archivo, actor_audit(request, actor), new_bill=True)


@router.get('/{condominio_id}/expedientes/{account_id}/recibos/{bill_id}/versiones')
def versions(account_id: str, bill_id: str, request: Request, ctx=Depends(context),
             db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return service.list_versions(db, gov, actor.usuario_id, ctx, account_id, bill_id, actor_audit(request, actor))


@router.post('/{condominio_id}/expedientes/{account_id}/recibos/{bill_id}/versiones')
def replace(account_id: str, bill_id: str, request: Request, metadata: str = Form(max_length=3000),
            archivo: UploadFile = File(), ctx=Depends(context), db: Session = Depends(get_core_db),
            gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    body = parse_metadata(VersionInput, metadata)
    return service.save_document(db, gov, actor.usuario_id, ctx, account_id, bill_id, body,
                                 archivo, actor_audit(request, actor), new_bill=False)


@router.get('/{condominio_id}/expedientes/{account_id}/recibos/{bill_id}/versiones/{version_id}/archivo')
def download(account_id: str, bill_id: str, version_id: str, request: Request, ctx=Depends(context),
             db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    data, mime, version = service.read_document(db, gov, actor.usuario_id, ctx, account_id,
        bill_id, version_id, actor_audit(request, actor))
    extension = {'application/pdf': 'pdf', 'image/jpeg': 'jpg', 'image/png': 'png'}[mime]
    return Response(data, media_type=mime, headers={**service.CACHE, 'Content-Security-Policy': 'sandbox',
        'Content-Disposition': f'attachment; filename="recibo-v{version}.{extension}"'})


@router.get('/{condominio_id}/expedientes/{account_id}/recibos/{bill_id}/versiones/{version_id}/lectura')
def get_reading(account_id: str, bill_id: str, version_id: str, request: Request, ctx=Depends(context),
                db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db),
                actor: Usuario = Depends(get_current_user)):
    return readings.get(db, gov, actor.usuario_id, ctx, account_id, bill_id, version_id, actor_audit(request, actor))


@router.post('/{condominio_id}/expedientes/{account_id}/recibos/{bill_id}/versiones/{version_id}/lectura')
def create_reading(account_id: str, bill_id: str, version_id: str, request: Request, ctx=Depends(context),
                   db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db),
                   actor: Usuario = Depends(get_current_user)):
    return readings.create(db, gov, actor.usuario_id, ctx, account_id, bill_id, version_id, actor_audit(request, actor))


@router.post('/{condominio_id}/expedientes/{account_id}/recibos/{bill_id}/versiones/{version_id}/lectura/revision')
def review_reading(account_id: str, bill_id: str, version_id: str, body: ReadingReviewInput, request: Request,
                   ctx=Depends(context), db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db),
                   actor: Usuario = Depends(get_current_user)):
    return readings.record_review(db, gov, actor.usuario_id, ctx, account_id, bill_id, version_id,
                                  body.decision, actor_audit(request, actor))


@router.post('/{condominio_id}/expedientes/{account_id}/recibos/{bill_id}/versiones/{version_id}/lectura/permiso-importe')
def issue_amount_grant(account_id: str, bill_id: str, version_id: str, body: AmountGrantInput, request: Request,
                       ctx=Depends(context), db: Session = Depends(get_core_db), gov: Session = Depends(get_gov_db),
                       actor: Usuario = Depends(get_current_user)):
    return amount_demo.issue(db, gov, actor.usuario_id, ctx, account_id, bill_id, version_id, body, actor_audit(request, actor))


@router.get('/{condominio_id}/lecturas-compartidas/avisos')
def amount_grant_inbox(condominio_id: str, db: Session = Depends(get_core_db), actor: Usuario = Depends(get_current_user)):
    return amount_demo.inbox(db, actor.usuario_id, condominio_id)


@router.post('/{condominio_id}/lecturas-compartidas/{grant_id}/abrir')
def activate_amount_grant(condominio_id: str, grant_id: UUID, request: Request, db: Session = Depends(get_core_db),
                          gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return amount_demo.activate(db, gov, actor.usuario_id, condominio_id, str(grant_id), actor_audit(request, actor))


@router.post('/{condominio_id}/lecturas-compartidas/{grant_id}/importe')
def use_amount_grant(condominio_id: str, grant_id: UUID, request: Request, db: Session = Depends(get_core_db),
                     gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return amount_demo.use(db, gov, actor.usuario_id, condominio_id, str(grant_id), actor_audit(request, actor))


@router.post('/{condominio_id}/mantenimiento/cargas-huerfanas')
def cleanup(request: Request, ctx=Depends(context), db: Session = Depends(get_core_db),
            gov: Session = Depends(get_gov_db), actor: Usuario = Depends(get_current_user)):
    return service.cleanup_uploads(db, gov, actor.usuario_id, ctx, actor_audit(request, actor))
