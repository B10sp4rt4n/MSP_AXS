"""AXS-backed previews only: no provider, sender binding, queue or physical access.

The caller must supply a current AUP session. A repository file is untrusted
input, never an identity, consent, confirmation or instruction to create a visit.
"""
from datetime import datetime, timedelta, timezone
import os
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func

from backend.core.scope.msp_boundary import require_condominio
from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import AccessLevel, SolicitudAcceso, Visita
from backend.schemas.whatsapp_pilot import ArrivalCommand, InvitationCommand
from backend.services import qr_service, solicitudes_acceso
from backend.services.event_outbox import contexto_evento, encolar_evento
from backend.services.reglas_acceso import validar_reglas

LOCAL_ZONE = ZoneInfo("America/Mexico_City")


def local_time(value):
    return qr_service.as_utc(value).astimezone(LOCAL_ZONE).strftime("%d/%m/%Y %H:%M CDMX")


def authorize(db, gov, user):
    if os.getenv("AXS_WHATSAPP_PILOT_ENABLED", "").lower() != "true":
        raise HTTPException(503, "Ensayo de WhatsApp no habilitado")
    allowed = {s.strip() for s in os.getenv("AXS_WHATSAPP_PILOT_CONDOMINIOS", "").split(",") if s.strip()}
    if user.rol != "RESIDENTE" or not user.condominio_id or user.condominio_id not in allowed:
        raise HTTPException(403, "Cuenta fuera del piloto")
    # GLOBAL authority or an admin-level scope is not a substitute for residency.
    require_condominio(db, gov, user, user.condominio_id, AccessLevel.RESIDENTE)
    _set_postgres_tenant(db, user.condominio_id)
    if not solicitudes_acceso.residente_vigente(db, user, user.condominio_id, user.casa_id):
        raise HTTPException(403, "Vivienda o residencia no vigente")


def preview_arrival(db, user, command, now):
    row = db.query(SolicitudAcceso).filter_by(
        condominio_id=user.condominio_id, solicitud_id=str(command.solicitud_id)).first()
    if not row or not solicitudes_acceso.visible(db, row, user):
        raise HTTPException(404, "Solicitud no disponible")
    if row.estado != "pendiente" or qr_service.as_utc(row.expira_en) <= now:
        raise HTTPException(409, "La solicitud ya fue atendida o venció")
    visit = db.query(Visita).filter_by(visita_id=row.visita_id,
        condominio_id=user.condominio_id, destino_id=user.casa_id,
        destino_tipo="vivienda").first()
    if (not visit or visit.solicitud_remota_id != row.solicitud_id
            or visit.entrada_registrada_en or visit.salida_registrada_en
            or visit.estado not in ("pendiente", "activa")):
        raise HTTPException(409, "La visita ya no requiere este aviso")
    return {
        "text": "Tienes una visita esperando en caseta. Abre AXS para revisar y responder.",
        "app_path": "/dashboard/residente",
        "expires_at": qr_service.as_utc(row.expira_en).isoformat(),
        "next_step": "Revisar la bandeja de solicitudes en AXS con sesión vigente.",
    }


def preview_invitation(db, user, command, now):
    scheduled = command.fecha_visita.astimezone(timezone.utc)
    if not now < scheduled <= now + timedelta(days=7):
        raise HTTPException(422, "En este piloto la visita debe ser futura y dentro de siete días")
    validar_reglas(db, user.condominio_id, command.tipo_visita, command.proposito)
    start, end = qr_service.ventana_visita(scheduled)
    return {
        "text": f"Preparar invitación para {command.nombre_visitante}, el {local_time(scheduled)}. "
                "Revisa los datos y confirma su creación dentro de AXS.",
        "app_path": "/dashboard/residente/nueva",
        # This is review material, not a persisted invitation or a token.
        "draft": {
            "nombre_visitante": command.nombre_visitante,
            "fecha_visita": scheduled.isoformat(),
            "tipo_visita": command.tipo_visita,
            "proposito": command.proposito,
        },
        "qr_window": {"from": start.isoformat(), "until": end.isoformat()},
        "next_step": "Ingresar estos datos en el formulario existente y confirmar en AXS. "
                     "El enlace no precarga el formulario; el borrador no crea un QR.",
    }


def preview_movements(db, user, command, now):
    movement = func.coalesce(Visita.salida_registrada_en, Visita.entrada_registrada_en)
    query = db.query(Visita).filter(
        Visita.condominio_id == user.condominio_id,
        Visita.destino_id == user.casa_id, Visita.destino_tipo == "vivienda",
        Visita.estado.in_(["entrada_registrada", "salida_registrada"]),
        movement >= (now - timedelta(hours=24)).replace(tzinfo=None),
        movement <= now.replace(tzinfo=None),
    )
    if command.visita_id:
        query = query.filter(Visita.visita_id == command.visita_id)
    rows = query.order_by(movement.desc(), Visita.visita_id).limit(5).all()
    items = []
    for row in rows:
        # Never publish a partial, future-dated or inverted movement as a fact.
        entry, exit_ = row.entrada_registrada_en, row.salida_registrada_en
        if (not entry or qr_service.as_utc(entry) > now
                or (exit_ and (qr_service.as_utc(exit_) < qr_service.as_utc(entry)
                              or qr_service.as_utc(exit_) > now))):
            continue
        name = " ".join((row.nombre_visitante or "Visita sin nombre registrado").split())[:120]
        text = f"{name}: entrada registrada el {local_time(entry)}. "
        text += f"Salida registrada el {local_time(exit_)}." if exit_ else "Sin salida registrada."
        items.append({"visita_id": row.visita_id, "text": text,
                      "entry_at": qr_service.as_utc(entry).isoformat(),
                      "exit_at": qr_service.as_utc(exit_).isoformat() if exit_ else None})
    return {
        "text": "\n".join(row["text"] for row in items) if items else
                "No hay movimientos disponibles para tu vivienda en las últimas 24 horas.",
        "movements": items, "window_hours": 24, "limit": 5,
        "next_step": "Consultar el detalle en AXS si necesitas ampliar el periodo.",
    }


def preview(db, gov, user, envelope, session_token):
    authorize(db, gov, user)
    now = datetime.now(timezone.utc)
    if not now < envelope.expires_at <= now + timedelta(minutes=5):
        raise HTTPException(422, "La vigencia del ensayo debe ser de hasta cinco minutos")
    command = envelope.command
    if isinstance(command, ArrivalCommand):
        result = preview_arrival(db, user, command, now)
    elif isinstance(command, InvitationCommand):
        result = preview_invitation(db, user, command, now)
    else:
        result = preview_movements(db, user, command, now)
    # Use the established transactional audit path. No message bodies, names,
    # phones, QR material, raw chat content or credentials enter EVENT.
    ctx = contexto_evento(user, session_token, entidad="whatsapp_piloto", accion="simular")
    encolar_evento(db, user.condominio_id, str(envelope.request_id), ctx,
        metadata={"canal": "app", "modo": "rehearsal", "action": command.action,
                  "casa_id": user.casa_id, "external_sent": False})
    db.commit()
    return {"version": envelope.version, "request_id": str(envelope.request_id),
            "action": command.action, "preview_expires_at": envelope.expires_at.isoformat(),
            "mode": "rehearsal", "external_sent": False,
            "invitation_created": False, "physical_access_changed": False, **result}
