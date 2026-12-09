"""Bounded private deployment import. No credentials or financial data in source.

The operator supplies a report envelope and PDF chunks in private environment
variables. An empty envelope is a no-op. Replays preserve report/review history.
No HTTP backdoor, synthetic login, global role, schema or access grant is created.
"""
import base64
import hashlib
import io
import json
import os
import sys
from urllib.parse import urlparse
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    raw=os.getenv('AXS_TREASURY_PILOT_DATA','')
    if not raw:
        print('Treasury: no deployment import requested')
        return
    if os.getenv('APP_ENV')!='development' or os.getenv('AXS_TREASURY_ENABLED')!='true':
        raise RuntimeError('Treasury deployment import requires the pilot environment')
    if len(raw)>64000:
        raise RuntimeError('Treasury deployment metadata exceeds the limit')
    envelope=json.loads(raw)
    if set(envelope)!={'tenant_id','access_id','actor_id','expected_endpoint','source_sha256','report'}:
        raise RuntimeError('Invalid treasury deployment envelope')
    expected=envelope['expected_endpoint']
    if expected!=os.getenv('NEON_DEV_ENDPOINT'):
        raise RuntimeError('Treasury deployment endpoint is not the selected pilot')
    for name in ('DATABASE_CORE_URL','DATABASE_GOV_URL','DATABASE_EVENT_URL'):
        hostname=urlparse(os.environ[name]).hostname or ''
        if not hostname.startswith(expected+'.') and not hostname.startswith(expected+'-pooler.'):
            raise RuntimeError('Treasury database is outside the selected pilot')
    count=int(os.environ['AXS_TREASURY_PILOT_PDF_PARTS'])
    if not 1<=count<=20:
        raise RuntimeError('Invalid treasury PDF chunk count')
    encoded=''.join(os.environ[f'AXS_TREASURY_PILOT_PDF_{i:02d}'] for i in range(count))
    data=base64.b64decode(encoded,validate=True)
    if hashlib.sha256(data).hexdigest()!=envelope['source_sha256']:
        raise RuntimeError('Treasury source PDF integrity mismatch')
    from fastapi import UploadFile
    from starlette.datastructures import Headers
    from backend.db.core import SessionLocal_CORE, Usuario
    from backend.db.gov import SessionLocal_GOV
    from backend.treasury.access import Context,authorize
    from backend.treasury.inputs import ReportInput
    from backend.treasury.schema import check_schema
    from backend.db.core import engine_core
    from backend.treasury import service
    check_schema(engine_core)
    ctx=Context(envelope['tenant_id'],envelope['access_id'])
    body=ReportInput.model_validate(envelope['report'])
    with SessionLocal_CORE() as db,SessionLocal_GOV() as gov:
        config,_,_=authorize(db,gov,envelope['actor_id'],ctx,'treasury.import')
        if config.release_stage!='piloto':
            raise RuntimeError('Treasury deployment import is limited to pilot releases')
        actor=db.query(Usuario).filter_by(usuario_id=envelope['actor_id']).one()
        # This is an authorized deployment migration, not a demonstrated Clerk session.
        audit={'identity_id':actor.usuario_id,'session_hash':hashlib.sha256(('treasury-deployment:'+os.getenv('RAILWAY_DEPLOYMENT_ID','configured-import')).encode()).hexdigest(),
               'entidad':'tesoreria','accion':'importar','motivo':'Importación autorizada para conciliación piloto','origin':'deployment_import'}
        upload=UploadFile(filename='Cuentas_Nov26.pdf',file=io.BytesIO(data),headers=Headers({'content-type':'application/pdf'}))
        result=service.import_report(db,gov,actor.usuario_id,ctx,body,upload,audit)
        report=service.read_report(db,gov,actor.usuario_id,ctx,result['report_id'],audit)
        fetched,_,_=service.read_document(db,gov,actor.usuario_id,ctx,result['report_id'],result['document_id'],audit)
        if hashlib.sha256(fetched).hexdigest()!=envelope['source_sha256']:
            raise RuntimeError('Treasury deployed PDF hash mismatch')
        print(json.dumps({'treasury_import':'verified','report_id':result['report_id'],'months':len(report['months']),
                          'observations':len(report['observations']),'source_sha256':envelope['source_sha256'],'origin':'deployment_import'}))


if __name__=='__main__':
    try:
        main()
    except Exception as error:
        # Do not echo environment data, database URLs or private report contents.
        print('Treasury deployment import failed: '+type(error).__name__,file=sys.stderr)
        raise SystemExit(1)
