"""Prepare resident-scoped Muse notices from AXS's existing audit outbox.

This module neither establishes channel ownership nor sends messages. A trusted
enrollment flow must establish consent and channel verification before inserting
a binding. The caller must establish the tenant RLS context. An external adapter
must revalidate immediately before each publish and record its own receipts.
"""

from datetime import datetime, timedelta, timezone
import asyncio
import logging
import os
import unicodedata
import uuid
from zoneinfo import ZoneInfo

from backend.core.tenant.context import _set_postgres_tenant
from backend.core.event.registry import calcular_hash_evento
from backend.db.core import Condominio, EventOutbox, MuseBinding, MuseNotice, SolicitudAcceso, Usuario, Visita
from backend.services.solicitudes_acceso import residente_vigente

MAX_WINDOW = timedelta(days=2)
MAX_SCAN = 10000
logger = logging.getLogger("axs.muse.source")


def _utc_naive(value):
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _active(db, binding, now):
    if (not binding or binding.revoked_at is not None or not binding.consented_at
            or not binding.verified_at or not binding.starts_at or not binding.expires_at):
        return False
    start, end = binding.starts_at, binding.expires_at
    if (binding.consented_at > start or binding.verified_at > start
            or end <= start or end - start > MAX_WINDOW or not start <= now < end):
        return False
    condo = db.query(Condominio).filter_by(condominio_id=binding.condominio_id).first()
    if not condo or condo.modalidad != "residencial":
        return False
    resident = db.query(Usuario).filter_by(usuario_id=binding.usuario_id).first()
    return residente_vigente(db, resident, binding.condominio_id, binding.casa_id)


def _candidate(db, binding, event, now, *, binding_checked=False):
    payload = event.payload if isinstance(event.payload, dict) else {}
    metadata = payload.get("metadata_json")
    if not isinstance(metadata, dict):
        return None
    if (event.condominio_id != binding.condominio_id
            or payload.get("tenant_id") != binding.condominio_id
            or payload.get("event_uid") != event.event_uid
            or payload.get("resultado") != "exito"
            or metadata.get("destino_id") != binding.casa_id
            or not binding.starts_at <= event.created_at <= now):
        return None

    entity = payload.get("entidad")
    if entity not in ("visita", "qr", "solicitud_acceso"):
        return None
    if not binding_checked and not _active(db, binding, now):
        return None
    try:
        recorded_at = datetime.fromisoformat(payload["timestamp"])
        expected_hash = calcular_hash_evento(
            payload["event_uid"], payload["identity_id"], payload["session_hash"],
            payload["tenant_id"], entity, payload["entidad_id"], payload["accion"],
            payload["resultado"], recorded_at)
        if recorded_at != event.created_at or payload["hash_evento"] != expected_hash:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    visit_id = payload.get("entidad_id") if entity in ("visita", "qr") else metadata.get("visita_id")
    if not visit_id:
        return None
    visit = db.query(Visita).filter_by(visita_id=visit_id,
        condominio_id=binding.condominio_id, destino_id=binding.casa_id,
        destino_tipo="vivienda").first()
    if not visit:
        return None

    expires_at = binding.expires_at
    if entity == "solicitud_acceso":
        request = db.query(SolicitudAcceso).filter_by(
            solicitud_id=payload.get("entidad_id"), condominio_id=binding.condominio_id,
            destino_id=binding.casa_id, visita_id=visit_id).first()
        if not request or binding.usuario_id not in (request.destinatarios or []):
            return None
        if payload.get("accion") == "solicitar":
            if (request.estado != "pendiente" or request.expira_en <= now
                    or visit.solicitud_remota_id != request.solicitud_id
                    or visit.entrada_registrada_en or visit.salida_registrada_en
                    or visit.estado not in ("pendiente", "activa")):
                return None
            expires_at = min(expires_at, request.expira_en)
            return "solicitud", expires_at, visit
        return "actualizacion", expires_at, visit

    if entity in ("visita", "qr") and metadata.get("estado") == "entrada_registrada":
        if not visit.entrada_registrada_en:
            return None
        if metadata.get("entrada_registrada_en") != visit.entrada_registrada_en.isoformat():
            return None
        return "entrada", expires_at, visit
    if entity in ("visita", "qr") and metadata.get("estado") == "salida_registrada":
        if not visit.entrada_registrada_en or not visit.salida_registrada_en:
            return None
        if metadata.get("salida_registrada_en") != visit.salida_registrada_en.isoformat():
            return None
        return "salida", expires_at, visit
    if entity == "visita" and payload.get("accion") == "crear":
        return "registro", expires_at, visit
    if entity == "qr" and payload.get("accion") == "crear":
        return "qr", expires_at, visit
    if entity == "visita" and payload.get("accion") == "revocar":
        return "cancelacion", expires_at, visit
    return "actualizacion", expires_at, visit


def _visitor_name(value):
    """Limit untrusted names to one readable line without markup or controls."""
    if not isinstance(value, str):
        return "nombre no disponible"
    value = unicodedata.normalize("NFKC", value)
    chars = []
    for char in value:
        if char.isspace():
            chars.append(" ")
        elif unicodedata.category(char)[0] in ("L", "M", "N") or char in "'’-.,&·":
            chars.append(char)
    safe = " ".join("".join(chars).split())
    if not safe:
        return "nombre no disponible"
    return safe if len(safe) <= 80 else safe[:79].rstrip() + "…"


def _named_message(kind, visit, event):
    labels = {"entrada": "Entrada registrada", "salida": "Salida registrada",
        "solicitud": "Solicitud de acceso registrada", "registro": "Visita registrada",
        "qr": "QR de visita generado", "cancelacion": "Visita cancelada",
        "actualizacion": "Actualización de visita"}
    label = labels[kind]
    timestamp = event.created_at.replace(tzinfo=timezone.utc).astimezone(
        ZoneInfo("America/Mexico_City")).strftime("%d/%m/%Y %H:%M")
    return (f"AXS: {label}.\nVisita: {_visitor_name(visit.nombre_visitante)}\n"
            f"Hora: {timestamp} (Ciudad de México).\nConsulta AXS para ver los detalles.")


def _name_sharing_allowed(tenant_id, binding_id, user_id, home_id):
    """Name sharing is restricted to the explicitly configured pilot binding."""
    return (bool(binding_id) and os.getenv("AXS_MUSE_INCLUDE_VISITOR_NAME", "").lower() == "true"
        and os.getenv("AXS_MUSE_PUBLISH_TENANT") == tenant_id
        and os.getenv("AXS_MUSE_PUBLISH_BINDING") == binding_id
        and os.getenv("AXS_MUSE_PAIRING_USER") == user_id
        and os.getenv("AXS_MUSE_PAIRING_HOME") == home_id)


def _names_enabled(binding):
    return _name_sharing_allowed(binding.condominio_id, binding.binding_id,
        binding.usuario_id, binding.casa_id)


def collect(db, tenant_id, *, now=None):
    """Queue eligible events idempotently, without publishing or changing visits.

    Overlap scans intentionally revisit the window so a late commit is not lost.
    Unique (binding,event) constraints prevent duplicate queue items. A bounded
    pilot refuses a saturated scan rather than silently skipping later events.
    """
    now = _utc_naive(now or datetime.utcnow())
    _set_postgres_tenant(db, tenant_id)
    bindings = db.query(MuseBinding).filter_by(condominio_id=tenant_id).all()
    bindings = [binding for binding in bindings if _active(db, binding, now)]
    if not bindings:
        return 0
    start = min(binding.starts_at for binding in bindings)
    events = db.query(EventOutbox).filter(
        EventOutbox.condominio_id == tenant_id,
        EventOutbox.created_at >= start, EventOutbox.created_at <= now,
    ).order_by(EventOutbox.created_at, EventOutbox.event_uid).limit(MAX_SCAN + 1).all()
    if len(events) > MAX_SCAN:
        raise RuntimeError("Muse pilot source window exceeds safe scan limit")

    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise RuntimeError("Unsupported database")
    count = 0
    for binding in bindings:
        existing = {row[0] for row in db.query(MuseNotice.event_uid).filter(
            MuseNotice.condominio_id == tenant_id, MuseNotice.binding_id == binding.binding_id,
            MuseNotice.created_at >= binding.starts_at).all()}
        for event in events:
            if event.event_uid in existing:
                continue
            # Capture is internal only. The actual publish revalidates residence.
            candidate = _candidate(db, binding, event, now, binding_checked=True)
            if not candidate:
                continue
            _, expires_at, _ = candidate
            stmt = insert(MuseNotice).values(
                notice_id="muse_" + uuid.uuid4().hex,
                condominio_id=tenant_id, binding_id=binding.binding_id,
                event_uid=event.event_uid, created_at=event.created_at, expires_at=expires_at,
                status="queued", attempts=0, next_attempt_at=now,
            ).on_conflict_do_nothing(index_elements=["binding_id", "event_uid"]).returning(MuseNotice.notice_id)
            count += int(db.execute(stmt).scalar_one_or_none() is not None)
    db.commit()
    return count


def prepare_notice(db, tenant_id, notice_id, *, now=None):
    """Recheck a queued notice and return an opaque, scoped envelope.

    Preparing this envelope is not publishing, sending, delivery, or reading.
    """
    now = _utc_naive(now or datetime.utcnow())
    _set_postgres_tenant(db, tenant_id)
    notice = db.query(MuseNotice).filter(
        MuseNotice.condominio_id == tenant_id, MuseNotice.notice_id == notice_id,
        MuseNotice.status.in_(["queued", "publishing"])).first()
    if not notice or notice.expires_at <= now:
        return None
    binding = db.query(MuseBinding).filter_by(
        binding_id=notice.binding_id, condominio_id=tenant_id).first()
    event = db.query(EventOutbox).filter_by(
        event_uid=notice.event_uid, condominio_id=tenant_id).first()
    if not binding or not event:
        return None
    candidate = _candidate(db, binding, event, now)
    if not candidate or candidate[1] <= now:
        return None
    kind, expires_at, visit = candidate
    messages = {
        "solicitud": "AXS: se registró una solicitud de visita. Consulta su estado en AXS.",
        "entrada": "AXS: se registró la entrada de una visita. Consulta AXS para ver los detalles.",
        "salida": "AXS: se registró la salida de una visita. Consulta AXS para ver los detalles.",
        "registro": "AXS: se registró una visita. Consulta AXS para ver los detalles.",
        "qr": "AXS: se generó un QR para una visita. Consulta AXS para ver los detalles.",
        "cancelacion": "AXS: se canceló una visita. Consulta AXS para ver los detalles.",
        "actualizacion": "AXS: se registró una actualización de una visita. Consulta AXS para ver los detalles.",
    }
    include_name = _names_enabled(binding)
    message = _named_message(kind, visit, event) if include_name else messages[kind]
    return {"version": "axs-muse-notice-v1", "event_id": notice.notice_id,
            "type": kind, "message": message,
            "name_included": include_name,
            "expires_at": expires_at.replace(tzinfo=timezone.utc).isoformat(),
            "business_actions_allowed": False}


def configured_tenants():
    if os.getenv("AXS_MUSE_SOURCE_ENABLED", "").lower() != "true":
        return ()
    return tuple(sorted({item.strip() for item in
        os.getenv("AXS_MUSE_SOURCE_TENANTS", "").split(",") if item.strip()}))


def capture_cycle(core_factory, tenants):
    from backend.core.recovery_gate import recovery_allowed
    if not recovery_allowed(core_factory=core_factory):
        return
    for tenant in tenants:
        try:
            with core_factory() as db:
                collect(db, tenant)
        except Exception as exc:
            # Never log visitor data, database connections, or the event body.
            logger.warning("Muse source pending (%s)", type(exc).__name__)


def configured_dispatch(tenants):
    if os.getenv("AXS_MUSE_PUBLISH_ENABLED", "").lower() != "true":
        return None
    tenant = os.getenv("AXS_MUSE_PUBLISH_TENANT", "").strip()
    binding_id = os.getenv("AXS_MUSE_PUBLISH_BINDING", "").strip()
    if tenant not in tenants or not binding_id:
        logger.warning("Muse publisher is missing its tenant or binding")
        return None
    try:
        from backend.services.muse_github_publisher import GithubPublisher
        publisher = GithubPublisher(os.getenv("AXS_MUSE_GITHUB_REPO"),
            os.getenv("AXS_MUSE_GITHUB_BRANCH"), os.getenv("AXS_MUSE_GITHUB_TOKEN"))
    except ValueError:
        logger.warning("Muse publisher is not fully configured")
        return None
    return tenant, binding_id, publisher


def dispatch_cycle(core_factory, config):
    from backend.core.recovery_gate import recovery_allowed
    from backend.services.muse_dispatch import (
        mark_abandoned_uncertain, publish_one, publisher_deferred, reconcile_one,
    )
    if not config or not recovery_allowed(core_factory=core_factory):
        return
    tenant, binding_id, publisher = config
    try:
        with core_factory() as db:
            mark_abandoned_uncertain(db, tenant)
            if publisher_deferred(db, tenant, binding_id):
                return
        for _ in range(20):
            with core_factory() as db:
                status = publish_one(db, tenant, binding_id, publisher)
            if status in ("blocked", "queued"):
                return
            if status == "idle":
                break
        with core_factory() as db:
            reconcile_one(db, tenant, binding_id, publisher)
    except Exception as exc:
        logger.warning("Muse publisher pending (%s)", type(exc).__name__)


async def run_worker(core_factory, tenants):
    dispatch = configured_dispatch(tenants)
    try:
        while True:
            await asyncio.to_thread(capture_cycle, core_factory, tenants)
            await asyncio.to_thread(dispatch_cycle, core_factory, dispatch)
            await asyncio.sleep(15)
    finally:
        if dispatch:
            dispatch[2].client.close()
