#!/usr/bin/env python3
"""Reproduce all three journeys in disposable SQLite databases, without network.

Run from the repository root: python scripts/rehearsal_whatsapp_pilot.py
Stdout is synthetic evidence JSON. No credentials, QR images or visitor tokens
are written to the output. No production URL is accepted as an argument.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(*, arrival_only=False):
    with TemporaryDirectory(prefix="axs-whatsapp-rehearsal-") as folder:
        # Set BEFORE importing any backend engine; override inherited endpoints.
        for key in ("DATABASE_URL", "DATABASE_CORE_URL", "DATABASE_EVENT_URL", "DATABASE_GOV_URL"):
            os.environ[key] = f"sqlite:///{folder}/{key.lower()}.db"
        for key in tuple(os.environ):
            if key.startswith(("CLERK_", "AXS_ALEXA_")) or key == "AXS_RECOVERY_INCIDENT":
                del os.environ[key]
        os.environ.update(TESTING="1", ENVIRONMENT="testing", SECRET_KEY=uuid.uuid4().hex * 2,
            AXS_WHATSAPP_PILOT_ENABLED="true", AXS_WHATSAPP_PILOT_CONDOMINIOS="demo-a,demo-b")

        from fastapi.testclient import TestClient
        from backend.main import app
        from backend.core.auth.jwt import create_access_token
        from backend.db.core import (Base_CORE, engine_core, SessionLocal_CORE, MSP, Condominio,
            Casa, Usuario, UserTenantScope, AccessLevel, ScopeStatus, Visita, SolicitudAcceso, EventOutbox)
        from backend.db.gov import Base_GOV, engine_gov, SessionLocal_GOV, Policy, PolicyScope, GovStatus
        from backend.db.event import Base_EVENT, engine_event

        Base_CORE.metadata.create_all(engine_core)
        Base_GOV.metadata.create_all(engine_gov)
        Base_EVENT.metadata.create_all(engine_event)
        with SessionLocal_CORE() as db:
            db.add(MSP(msp_id="demo-msp", nombre="Proveedor sintético"))
            db.flush()
            for tenant in ("demo-a", "demo-b"):
                db.add(Condominio(condominio_id=tenant, msp_id="demo-msp", nombre=tenant))
                db.flush()
                house = tenant + "-home"
                db.add(Casa(casa_id=house, condominio_id=tenant, numero="101", tipo="casa"))
                db.flush()
                db.add(Usuario(usuario_id=tenant + "-resident", email=tenant + "@example.invalid",
                    rol="RESIDENTE", condominio_id=tenant, casa_id=house, casa_unidad="101"))
                db.flush()
                db.add(UserTenantScope(usuario_id=tenant + "-resident", tenant_id=tenant,
                    access_level=AccessLevel.RESIDENTE, estado=ScopeStatus.ACTIVO))
            db.add(Usuario(usuario_id="demo-guard", email="guard@example.invalid", rol="GUARDIA", condominio_id="demo-a"))
            db.flush()
            db.add(UserTenantScope(usuario_id="demo-guard", tenant_id="demo-a",
                access_level=AccessLevel.GUARDIA, estado=ScopeStatus.ACTIVO))
            db.commit()
        with SessionLocal_GOV() as gov:
            for action in ("crear_visita", "generar_qr"):
                gov.add(Policy(policy_id=action, nombre=action, ambito=PolicyScope.GLOBAL,
                    accion_objetivo=action, limites={}, estado=GovStatus.ACTIVO))
            gov.commit()

        def headers(user, role="RESIDENTE"):
            return {"Authorization": "Bearer " + create_access_token(user, role)}

        def command(action, **data):
            return {"version": "axs-whatsapp-pilot-v1", "mode": "rehearsal",
                "request_id": str(uuid.uuid4()),
                "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=4)).isoformat(),
                "command": {"action": action, **data}}

        transcript, checks = [], {}
        # Any accidentally introduced external HTTP request fails the rehearsal.
        with patch("httpx.HTTPTransport.handle_request", side_effect=AssertionError("External network forbidden")), \
             patch("httpx.AsyncHTTPTransport.handle_async_request", side_effect=AssertionError("External network forbidden")), \
             TestClient(app) as client:
            resident = headers("demo-a-resident")
            guard = headers("demo-guard", "GUARDIA")

            def post(path, body, auth, expected=200):
                response = client.post(path, json=body, headers=auth)
                if response.status_code != expected:
                    raise AssertionError(f"{path}: expected {expected}, got {response.status_code}")
                return response.json()

            request = post("/solicitudes-acceso/demo-a", {
                "solicitud_id": str(uuid.uuid4()), "destino_id": "demo-a-home",
                "nombre_visitante": "Visitante Demo", "tipo_visita": "proveedor",
                "proposito": "Ensayo sintético"}, guard)
            notice_command = command("avisar_visita", solicitud_id=request["solicitud_id"])
            notice = post("/whatsapp/piloto/preview", notice_command, resident)
            transcript.append({"journey": "aviso", "channel": "simulated", "text": notice["text"]})
            with SessionLocal_CORE() as db:
                visit = db.query(Visita).filter_by(visita_id=request["visita_id"]).one()
                checks["notice_did_not_authorize_or_enter"] = visit.autorizada_por is None and visit.entrada_registrada_en is None
            other = headers("demo-b-resident")
            post("/whatsapp/piloto/preview", notice_command, other, 404)
            checks["other_tenant_cannot_preview_notice"] = True

            if arrival_only:
                # Capture a still-pending request. Do not authorize it or record
                # entry/exit merely to demonstrate an outgoing notification.
                with SessionLocal_CORE() as db:
                    row = db.query(SolicitudAcceso).filter_by(solicitud_id=request["solicitud_id"]).one()
                    checks["request_pending_for_original_resident"] = (
                        row.estado == "pendiente" and row.destinatarios == ["demo-a-resident"])
                    checks["arrival_audit_is_durable"] = any(
                        event.payload.get("entidad_id") == row.solicitud_id
                        and event.payload.get("accion") == "solicitar"
                        for event in db.query(EventOutbox).filter_by(condominio_id="demo-a").all())
                assert all(checks.values()), checks
                result = {"case_id": "AXS-MUSE-ARRIVAL", "mode": "local_rehearsal",
                    "run_at": datetime.now(timezone.utc).isoformat(), "synthetic_data": True,
                    "external_messages_sent": 0, "production_databases_used": 0,
                    "source_request_state": "pending_snapshot_only",
                    "checks": checks, "arrival_preview": notice}
                engine_core.dispose()
                engine_gov.dispose()
                engine_event.dispose()
                return result

            draft = post("/whatsapp/piloto/preview", command("preparar_invitacion",
                nombre_visitante="Invitada Demo", tipo_visita="visita_personal",
                fecha_visita=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()), resident)
            transcript.append({"journey": "invitacion", "channel": "simulated", "text": draft["text"]})
            with SessionLocal_CORE() as db:
                checks["draft_did_not_create_visit"] = db.query(Visita).count() == 1
            # Explicit app confirmation through the canonical creation endpoint.
            created = post("/preregistro/crear", draft["draft"], resident)
            checks["explicit_app_confirmation_created_invitation"] = bool(created.get("visita_id") and created.get("qr_base64"))

            post(f'/solicitudes-acceso/demo-a/{request["solicitud_id"]}/respuesta',
                {"decision": "permitida", "consentimiento": True}, resident)
            entry = client.patch(f'/visitas/{request["visita_id"]}/entrada', headers=guard)
            assert entry.status_code == 200
            movement_command = command("consultar_movimientos", visita_id=request["visita_id"])
            entry_preview = post("/whatsapp/piloto/preview", movement_command, resident)
            transcript.append({"journey": "entrada", "channel": "simulated", "text": entry_preview["text"]})
            checks["entry_does_not_claim_physical_presence"] = "Sin salida registrada" in entry_preview["text"]
            exit_ = client.patch(f'/visitas/{request["visita_id"]}/salida', headers=guard)
            assert exit_.status_code == 200
            exit_preview = post("/whatsapp/piloto/preview", movement_command, resident)
            transcript.append({"journey": "salida", "channel": "simulated", "text": exit_preview["text"]})
            checks["exit_uses_recorded_timestamp"] = bool(exit_preview["movements"][0]["exit_at"])
            post("/whatsapp/piloto/preview", notice_command, resident, 409)
            checks["attended_notice_is_suppressed"] = True
            checks["all_previews_explicitly_unsent"] = all(p["external_sent"] is False for p in (notice, draft, entry_preview, exit_preview))

        assert all(checks.values()), checks
        result = {"case_id": "AXS-WHATSAPP-PILOT", "mode": "local_rehearsal",
            "run_at": datetime.now(timezone.utc).isoformat(), "synthetic_data": True,
            "external_messages_sent": 0, "production_databases_used": 0,
            "dot_capabilities_verified": False, "checks": checks, "transcript": transcript}
        engine_core.dispose()
        engine_gov.dispose()
        engine_event.dispose()
        return result


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
