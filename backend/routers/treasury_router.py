from uuid import UUID
from urllib.parse import quote
import csv
import io
from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from backend.core.auth.dependencies import get_current_user
from backend.db.core import get_core_db
from backend.db.gov import get_gov_db
from backend.routers.services_router import PrivateRoute, parse_metadata
from backend.services.event_outbox import contexto_evento
from backend.treasury.access import CACHE, Context
from backend.treasury.inputs import ReportInput, ReviewInput
from backend.treasury import service

router=APIRouter(prefix='/tesoreria',tags=['Tesorería'],route_class=PrivateRoute)


def context(condominio_id:str,access_id:str=Query(min_length=1,max_length=100)):
    return Context(condominio_id,access_id)


def audit_context(request,actor):
    return contexto_evento(actor,request.headers.get('Authorization','').removeprefix('Bearer '),entidad='tesoreria',accion='consultar',motivo='Conciliación de tesorería')


@router.get('/contextos')
def contexts(request:Request,db=Depends(get_core_db),gov=Depends(get_gov_db),actor=Depends(get_current_user)):
    return service.contexts(db,gov,actor.usuario_id,audit_context(request,actor))


@router.get('/{condominio_id}/reportes')
def reports(request:Request,ctx=Depends(context),db=Depends(get_core_db),gov=Depends(get_gov_db),actor=Depends(get_current_user)):
    return service.list_reports(db,gov,actor.usuario_id,ctx,audit_context(request,actor))


@router.post('/{condominio_id}/reportes')
def import_report(request:Request,metadata:str=Form(max_length=64000),archivo:UploadFile=File(),ctx=Depends(context),
                  db=Depends(get_core_db),gov=Depends(get_gov_db),actor=Depends(get_current_user)):
    body=parse_metadata(ReportInput,metadata)
    return service.import_report(db,gov,actor.usuario_id,ctx,body,archivo,audit_context(request,actor))


@router.get('/{condominio_id}/reportes/{report_id}')
def report(report_id:UUID,request:Request,ctx=Depends(context),db=Depends(get_core_db),gov=Depends(get_gov_db),actor=Depends(get_current_user)):
    return service.read_report(db,gov,actor.usuario_id,ctx,str(report_id),audit_context(request,actor))


@router.post('/{condominio_id}/reportes/{report_id}/observaciones/{case_id}/aclaraciones')
def review(report_id:UUID,case_id:str,body:ReviewInput,request:Request,ctx=Depends(context),db=Depends(get_core_db),gov=Depends(get_gov_db),actor=Depends(get_current_user)):
    return service.record_review(db,gov,actor.usuario_id,ctx,str(report_id),case_id,body,audit_context(request,actor))


@router.post('/{condominio_id}/reportes/{report_id}/observaciones/{case_id}/documentos')
def upload(report_id:UUID,case_id:str,request:Request,document_id:UUID=Form(),archivo:UploadFile=File(),ctx=Depends(context),
           db=Depends(get_core_db),gov=Depends(get_gov_db),actor=Depends(get_current_user)):
    return service.upload_support(db,gov,actor.usuario_id,ctx,str(report_id),case_id,str(document_id),archivo,audit_context(request,actor))


@router.get('/{condominio_id}/reportes/{report_id}/documentos/{document_id}/archivo')
def download(report_id:UUID,document_id:UUID,request:Request,ctx=Depends(context),db=Depends(get_core_db),gov=Depends(get_gov_db),actor=Depends(get_current_user)):
    data,mime,name=service.read_document(db,gov,actor.usuario_id,ctx,str(report_id),str(document_id),audit_context(request,actor))
    return Response(data,media_type=mime,headers={**CACHE,'Content-Disposition':f"attachment; filename*=UTF-8''{quote(name,safe='')}",'Content-Security-Policy':'sandbox'})


@router.get('/{condominio_id}/reportes/{report_id}/exportar')
def export(report_id:UUID,request:Request,formato:str=Query(default='json',pattern='^(json|csv)$'),ctx=Depends(context),
           db=Depends(get_core_db),gov=Depends(get_gov_db),actor=Depends(get_current_user)):
    data=service.read_report(db,gov,actor.usuario_id,ctx,str(report_id),audit_context(request,actor))
    if formato=='json':
        from fastapi.responses import JSONResponse
        return JSONResponse(jsonable_encoder(data),headers={**CACHE,'Content-Disposition':'attachment; filename="conciliacion.json"'})
    output=io.StringIO();writer=csv.writer(output)
    writer.writerow(['Mes','Saldo anterior','Ingresos nuevos','Egresos','Fondos desglose','Fondos PDF','Flujo del mes','Cierre calculado','Cierre PDF'])
    for row in data['months']:
        label=row['label'];label="'"+label if label.startswith(('=','+','-','@','\t','\r')) else label
        c=row['calculated']
        writer.writerow([label,*[f'{v/100:.2f}' for v in (row['opening'],c['income'],row['expenses'],c['funds'],row['reportedFunds'],c['monthly_flow'],c['closing'],row['reportedClosing'])]])
    return Response('\ufeff'+output.getvalue(),media_type='text/csv',headers={**CACHE,'Content-Disposition':'attachment; filename="comparativo.csv"'})
