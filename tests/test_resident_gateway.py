from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import BackgroundTasks, HTTPException, Request
from fastapi.testclient import TestClient
from jose import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption
from sqlalchemy.orm import Session, sessionmaker

from backend import resident_gateway as gateway
from backend.db.core import Condominio, Casa, Usuario, UserTenantScope, ScopeStatus, AccessLevel, Visita, EventOutbox, get_core_db
from backend.db.gov import get_gov_db
from backend.routers import preregistro_router, qr_router, visitas_router
from backend.services import qr_service
from backend.core.auth import jwt as auth_jwt


@pytest.fixture
def linked(db_session, db_gov_session, msp_base, monkeypatch):
    home = Condominio(condominio_id=gateway.TENANT, nombre="Synthetic San Luis", msp_id=msp_base.msp_id)
    house = Casa(casa_id=gateway.HOUSE, condominio_id=home.condominio_id, numero="Pensamientos 36")
    user = Usuario(usuario_id=gateway.RESIDENT, email="synthetic@example.test", nombre="Synthetic Resident",
        rol="RESIDENTE", condominio_id=home.condominio_id, casa_id=house.casa_id, casa_unidad=house.numero,
        msp_id=msp_base.msp_id, clerk_id=gateway.OPERATIONAL_SUBJECT)
    scope = UserTenantScope(usuario_id=user.usuario_id, tenant_id=home.condominio_id,
        access_level=AccessLevel.RESIDENTE, estado=ScopeStatus.ACTIVO)
    db_session.add_all([home, house, user, scope]); db_session.commit()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
    public = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
    monkeypatch.setenv("CLERK_JWT_ISSUER", gateway.ISSUER)
    monkeypatch.setenv("CLERK_JWT_PUBLIC_KEY", public)
    monkeypatch.setenv("AXS_RESIDENT_GATEWAY_ENABLED", "true")
    from backend.services import security_outbox
    monkeypatch.setattr(security_outbox, "SessionFactory", sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(preregistro_router, "puede_ejecutar_accion", lambda **kw: (True, "synthetic policy"))
    monkeypatch.setattr(qr_router, "puede_ejecutar_accion", lambda **kw: (True, "synthetic policy"))
    def token(**overrides):
        now = datetime.now(timezone.utc)
        claims = dict(sub=gateway.PILOT_SUBJECT, iss=gateway.ISSUER, azp=gateway.ORIGIN,
                      iat=now, exp=now+timedelta(minutes=5))
        claims.update(overrides)
        return jwt.encode(claims, private, algorithm="RS256")
    gateway.app.dependency_overrides[get_core_db] = lambda: db_session
    gateway.app.dependency_overrides[get_gov_db] = lambda: db_gov_session
    @contextmanager
    def atomic():
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback(); raise
    monkeypatch.setattr(gateway, "atomic_creation", atomic)
    with TestClient(gateway.app) as client:
        yield SimpleNamespace(user=user, scope=scope, token=token, client=client, db=db_session)
    gateway.app.dependency_overrides.pop(get_core_db, None)
    gateway.app.dependency_overrides.pop(get_gov_db, None)


def headers(linked, **claims):
    return {"Authorization": "Bearer " + linked.token(**claims)}


@pytest.mark.parametrize("claims", [{"sub":"other"}, {"azp":"https://attacker.test"}, {"iss":"https://other.clerk.accounts.dev"}])
def test_gateway_rejects_other_subject_origin_or_issuer(linked, claims):
    assert linked.client.get("/preregistro/reloj", headers=headers(linked, **claims)).status_code == 401


def test_gateway_never_exposes_guard_admin_or_local_login_routes(linked):
    for method, path in [("POST","/auth/login"), ("POST",f"/visitas/entrada/{gateway.TENANT}"),
                         ("GET","/qr/validar/any/any"), ("PUT",f"/condominios/{gateway.TENANT}/reglas-acceso")]:
        assert linked.client.request(method, path, headers=headers(linked)).status_code in (404, 405)
    assert linked.client.get("/health").status_code == 200
    assert linked.client.get("/preregistro/reloj").status_code == 401
    token = auth_jwt.create_access_token(gateway.RESIDENT, "RESIDENTE")
    assert linked.client.get("/preregistro/reloj", headers={"Authorization":"Bearer "+token}).status_code == 401


def test_gateway_rechecks_binding_and_scope(linked):
    linked.scope.estado = ScopeStatus.REVOCADO; linked.db.commit()
    assert linked.client.get("/preregistro/reloj", headers=headers(linked)).status_code == 403


def test_gateway_rejects_foreign_tenant_path_and_query(linked):
    assert linked.client.get("/visitas/mis-visitas/foreign", headers=headers(linked)).status_code == 403
    assert linked.client.get("/preregistro/qr/any?condominio_id=foreign", headers=headers(linked)).status_code == 403


def test_invitation_qr_replay_and_cancellation_use_canonical_visit(linked):
    data = {"nombre_visitante":"Synthetic QR Visit", "tipo_visita":"visita_personal", "operation_id":str(uuid4())}
    first = linked.client.post("/preregistro/crear", json=data, headers=headers(linked))
    assert first.status_code == 200, first.text
    repeat = linked.client.post("/preregistro/crear", json=data, headers=headers(linked))
    assert repeat.status_code == 200, repeat.text
    assert first.json()["visita_id"] == repeat.json()["visita_id"]
    assert first.json()["qr_base64"] == repeat.json()["qr_base64"]
    assert linked.db.query(Visita).count() == 1
    visit = linked.db.query(Visita).one()
    assert visit.destino_id == gateway.HOUSE and visit.autorizada_por == gateway.RESIDENT
    assert visit.qr_token and visit.qr_vigencia and visit.estado == "pendiente"
    assert linked.db.query(EventOutbox).count() == 2
    assert "no-store" in first.headers["cache-control"]
    response = linked.client.post("/preregistro/crear", json={**data,"nombre_visitante":"Changed"}, headers=headers(linked))
    assert response.status_code == 409
    listed = linked.client.get(f"/visitas/mis-visitas/{gateway.TENANT}", headers=headers(linked))
    assert listed.json()[0]["visita_id"] == visit.visita_id
    cancelled = linked.client.patch(f"/visitas/{visit.visita_id}/cancelar", headers=headers(linked))
    assert cancelled.status_code == 200, cancelled.text
    assert linked.db.query(Visita).one().estado == "cancelada"
    assert linked.client.get(f"/preregistro/qr/{visit.visita_id}", headers=headers(linked)).status_code == 400


def test_create_rejects_other_house_and_government_denial(linked, monkeypatch):
    data = {"nombre_visitante":"Synthetic", "tipo_visita":"visita_personal", "operation_id":str(uuid4())}
    assert linked.client.post("/preregistro/crear", json={**data,"destino_id":"foreign"}, headers=headers(linked)).status_code == 403
    monkeypatch.setattr(preregistro_router, "puede_ejecutar_accion", lambda **kw: (False, "synthetic denial"))
    assert linked.client.post("/preregistro/crear", json=data, headers=headers(linked)).status_code == 403
    assert linked.db.query(Visita).count() == 0


def test_guard_consumes_the_exact_app_qr_once_and_records_exit(linked, db_gov_session):
    data = {"nombre_visitante":"Synthetic Full Cycle", "tipo_visita":"visita_personal", "operation_id":str(uuid4())}
    created = linked.client.post("/preregistro/crear",json=data,headers=headers(linked))
    assert created.status_code == 200, created.text
    visit = linked.db.query(Visita).one()
    guard = Usuario(usuario_id="synthetic-guard",email="guard@example.test",rol="GUARDIA",condominio_id=gateway.TENANT)
    linked.db.add(guard); linked.db.flush()
    linked.db.add(UserTenantScope(usuario_id=guard.usuario_id, tenant_id=gateway.TENANT,
        access_level=AccessLevel.GUARDIA,estado=ScopeStatus.ACTIVO)); linked.db.commit()
    request = Request({"type":"http","headers":[(b"authorization",b"Bearer synthetic-guard-session")]})
    args = (visit.visita_id, visit.qr_token, request, BackgroundTasks(), linked.db, db_gov_session, guard, gateway.TENANT)
    result = qr_router.validar_qr(*args)
    assert result["status"] == "aprobado"
    linked.db.refresh(visit)
    assert visit.entrada_registrada_en and visit.estado == "entrada_registrada"
    with pytest.raises(HTTPException) as duplicate:
        qr_router.validar_qr(*args)
    assert duplicate.value.status_code == 400
    visitas_router.registrar_salida(visit.visita_id, request, BackgroundTasks(), linked.db, db_gov_session, guard, gateway.TENANT)
    linked.db.refresh(visit)
    assert visit.estado == "salida_registrada" and visit.salida_registrada_en
