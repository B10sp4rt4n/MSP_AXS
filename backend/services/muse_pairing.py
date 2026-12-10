"""Authenticated, time-limited resident pairing to the existing Muse channel."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging
import os
import secrets
import uuid

from fastapi import HTTPException
import httpx

from backend.core.scope.msp_boundary import require_condominio
from backend.core.tenant.context import _set_postgres_tenant
from backend.db.core import AccessLevel, Condominio, MuseBinding, MusePairing, Usuario
from backend.services.event_outbox import contexto_evento, encolar_evento
from backend.services.muse_github_publisher import (
    GithubPublisher, PublishConflict, PublishNotAttempted, PublishSuppressed,
)
from backend.services.solicitudes_acceso import residente_vigente

logger = logging.getLogger("axs.muse.pairing")


def authorize(db, gov, user, tenant, *, require_pilot=True):
    if user.rol != "RESIDENTE" or user.condominio_id != tenant or not user.casa_id:
        raise HTTPException(403, "Se requiere una sesión de residente de esta vivienda")
    require_condominio(db, gov, user, tenant, AccessLevel.RESIDENTE)
    _set_postgres_tenant(db, tenant)
    if not residente_vigente(db, user, tenant, user.casa_id):
        raise HTTPException(403, "La residencia ya no está vigente")
    if require_pilot:
        allowed = (os.getenv("AXS_MUSE_PAIRING_ENABLED", "").lower() == "true"
            and os.getenv("AXS_MUSE_PUBLISH_TENANT") == tenant
            and os.getenv("AXS_MUSE_PAIRING_USER") == user.usuario_id
            and os.getenv("AXS_MUSE_PAIRING_HOME") == user.casa_id
            and bool(os.getenv("AXS_MUSE_PUBLISH_BINDING")))
        if not allowed:
            raise HTTPException(404, "Vinculación no disponible")


def _digest(pairing_id, code):
    key = os.getenv("SECRET_KEY", "")
    if len(key) < 32:
        raise HTTPException(503, "Vinculación no configurada")
    return hmac.new(key.encode(), (pairing_id + ":" + code).encode(), hashlib.sha256).hexdigest()


def make_publisher():
    try:
        return GithubPublisher(os.getenv("AXS_MUSE_GITHUB_REPO"),
            os.getenv("AXS_MUSE_GITHUB_BRANCH"), os.getenv("AXS_MUSE_GITHUB_TOKEN"))
    except ValueError as exc:
        raise HTTPException(503, "Vinculación no configurada") from exc


def watcher_deadline():
    try:
        value = datetime.fromisoformat(os.environ["AXS_MUSE_WATCHER_UNTIL"])
        if value.tzinfo is None:
            raise ValueError("timezone required")
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    except (KeyError, ValueError) as exc:
        raise HTTPException(503, "La vigilancia de Muse aún no está confirmada") from exc


def _audit(db, user, tenant, session_token, action, entity_id):
    ctx = contexto_evento(user, session_token, entidad="muse_vinculo", accion=action)
    encolar_evento(db, tenant, entity_id, ctx,
        metadata={"canal": "muse_whatsapp", "duracion_horas": 48})


def start(db, gov, user, tenant, session_token):
    authorize(db, gov, user, tenant)
    now = datetime.utcnow()
    current = db.query(MuseBinding).filter_by(condominio_id=tenant,
        usuario_id=user.usuario_id, casa_id=user.casa_id).first()
    if current and not current.revoked_at and current.expires_at > now:
        raise HTTPException(409, "La vivienda ya tiene una vinculación activa")
    watch_end = watcher_deadline()
    if watch_end <= now + timedelta(minutes=1):
        raise HTTPException(503, "La vigilancia de Muse está por terminar")
    # Validate the HMAC key before opening a network client or persisting a code.
    _digest("configuration", "validation")
    row = db.query(MusePairing).filter_by(condominio_id=tenant,
        usuario_id=user.usuario_id, casa_id=user.casa_id).with_for_update().first()
    if row and row.status in ("awaiting", "uncertain") and row.created_at > now-timedelta(seconds=30):
        raise HTTPException(429, "Espera 30 segundos antes de solicitar otro código")
    publisher = make_publisher()
    if not row:
        row = MusePairing(pairing_id="pair_"+uuid.uuid4().hex, condominio_id=tenant,
            usuario_id=user.usuario_id, casa_id=user.casa_id)
        db.add(row)
    code = secrets.token_hex(5).upper()
    row.code_hash = _digest(row.pairing_id, code)
    row.created_at, row.expires_at = now, min(now+timedelta(minutes=10), watch_end)
    row.status, row.attempts = "awaiting", 0
    _audit(db, user, tenant, session_token, "solicitar", row.pairing_id)
    db.commit()
    pairing_id = row.pairing_id
    resident_id, house_id, expected_hash = user.usuario_id, user.casa_id, row.code_hash
    def still_pending():
        db.expire_all()
        try:
            _set_postgres_tenant(db, tenant)
            resident = db.query(Usuario).filter_by(usuario_id=resident_id).first()
            condo = db.query(Condominio).filter_by(condominio_id=tenant).first()
            current_pairing = db.query(MusePairing).filter_by(pairing_id=pairing_id,
                condominio_id=tenant, usuario_id=resident_id, casa_id=house_id).first()
            return bool(os.getenv("AXS_MUSE_PAIRING_ENABLED", "").lower() == "true"
                        and os.getenv("AXS_MUSE_PUBLISH_TENANT") == tenant
                        and os.getenv("AXS_MUSE_PAIRING_USER") == resident_id
                        and os.getenv("AXS_MUSE_PAIRING_HOME") == house_id
                        and condo and condo.modalidad == "residencial"
                        and residente_vigente(db, resident, tenant, house_id)
                        and current_pairing and current_pairing.status == "awaiting"
                        and hmac.compare_digest(current_pairing.code_hash, expected_hash)
                        and current_pairing.expires_at > datetime.utcnow()
                        and watcher_deadline() > datetime.utcnow())
        except HTTPException:
            return False
    def mark_current(state):
        db.expire_all()
        _set_postgres_tenant(db, tenant)
        current_pairing = db.query(MusePairing).filter_by(pairing_id=pairing_id,
            condominio_id=tenant, code_hash=expected_hash, status="awaiting").with_for_update().first()
        if current_pairing:
            current_pairing.status = state
            db.commit()
    try:
        publisher.publish_pairing("muse_"+uuid.uuid4().hex, code,
            row.expires_at.replace(tzinfo=timezone.utc), now=now.replace(tzinfo=timezone.utc),
            before_write=still_pending)
    except (PublishConflict, PublishNotAttempted, PublishSuppressed) as exc:
        # Report only a bounded failure category, never the challenge, token,
        # response body, authorization header, or exception text.
        cause = exc.__cause__
        if isinstance(exc, PublishNotAttempted) and isinstance(cause, httpx.HTTPStatusError):
            category = f"github_read_http_{cause.response.status_code}"
        elif isinstance(exc, PublishNotAttempted) and isinstance(cause, httpx.HTTPError):
            category = "github_read_network_error"
        elif isinstance(exc, PublishNotAttempted):
            category = "invalid_control_or_configuration"
        elif isinstance(exc, PublishConflict):
            category = "github_write_conflict"
        else:
            category = "pairing_no_longer_eligible"
        logger.warning("Muse pairing blocked (%s)", category)
        mark_current("blocked")
        raise HTTPException(503, "No se pudo preparar el código. Intenta nuevamente.") from None
    except Exception:
        # The commit may have been made. The code is still usable if it arrives.
        mark_current("uncertain")
        return {"estado": "esperando_codigo", "publicacion": "incierta",
                "expira_en": row.expires_at.replace(tzinfo=timezone.utc).isoformat()}
    finally:
        client = getattr(publisher, "client", None)
        if client is not None:
            client.close()
    return {"estado": "esperando_codigo", "publicacion": "preparada",
            "expira_en": row.expires_at.replace(tzinfo=timezone.utc).isoformat()}


def verify(db, gov, user, tenant, code, session_token):
    authorize(db, gov, user, tenant)
    row = db.query(MusePairing).filter_by(condominio_id=tenant,
        usuario_id=user.usuario_id, casa_id=user.casa_id).with_for_update().first()
    now = datetime.utcnow()
    if not row or row.status not in ("awaiting", "uncertain") or row.expires_at <= now or row.attempts >= 5:
        raise HTTPException(409, "El código ya no está vigente. Solicita otro.")
    watch_end = watcher_deadline()
    if watch_end <= now:
        raise HTTPException(503, "La vigilancia de Muse ha terminado")
    row.attempts += 1
    if not hmac.compare_digest(row.code_hash, _digest(row.pairing_id, code.upper())):
        db.commit()
        raise HTTPException(403, "Código incorrecto")
    binding_id = os.environ["AXS_MUSE_PUBLISH_BINDING"]
    binding = db.query(MuseBinding).filter_by(binding_id=binding_id, condominio_id=tenant).with_for_update().first()
    if binding and (binding.usuario_id != user.usuario_id or binding.casa_id != user.casa_id):
        raise HTTPException(409, "El canal ya corresponde a otro vínculo")
    if not binding:
        binding = MuseBinding(binding_id=binding_id, condominio_id=tenant,
            usuario_id=user.usuario_id, casa_id=user.casa_id)
        db.add(binding)
    binding.consented_at = row.created_at
    binding.verified_at = binding.starts_at = now
    binding.expires_at = min(now + timedelta(hours=48), watch_end)
    binding.revoked_at = None
    row.status = "verified"
    _audit(db, user, tenant, session_token, "vincular", binding_id)
    db.commit()
    return {"estado": "vinculado", "vence_en": binding.expires_at.replace(tzinfo=timezone.utc).isoformat()}


def status(db, gov, user, tenant):
    authorize(db, gov, user, tenant, require_pilot=False)
    if (os.getenv("AXS_MUSE_PAIRING_ENABLED", "").lower() != "true"
            and os.getenv("AXS_MUSE_SOURCE_ENABLED", "").lower() != "true"):
        return {"estado": "no_vinculado", "disponible": False}
    from backend.services.muse_event_source import _name_sharing_allowed, _names_enabled
    configured_names = _name_sharing_allowed(tenant, os.getenv("AXS_MUSE_PUBLISH_BINDING"),
        user.usuario_id, user.casa_id)
    binding = db.query(MuseBinding).filter_by(condominio_id=tenant,
        usuario_id=user.usuario_id, casa_id=user.casa_id).first()
    now = datetime.utcnow()
    if binding and not binding.revoked_at and binding.expires_at > now:
        return {"estado": "vinculado", "vence_en": binding.expires_at.replace(tzinfo=timezone.utc).isoformat(),
                "fuente_habilitada": os.getenv("AXS_MUSE_SOURCE_ENABLED", "").lower() == "true",
                "publicador_habilitado": os.getenv("AXS_MUSE_PUBLISH_ENABLED", "").lower() == "true",
                "nombre_visitante_incluido": _names_enabled(binding)}
    row = db.query(MusePairing).filter_by(condominio_id=tenant,
        usuario_id=user.usuario_id, casa_id=user.casa_id).first()
    if row and row.status in ("awaiting", "uncertain") and row.expires_at > now and row.attempts < 5:
        return {"estado": "esperando_codigo", "expira_en": row.expires_at.replace(tzinfo=timezone.utc).isoformat(),
                "nombre_visitante_incluido": configured_names}
    available = (os.getenv("AXS_MUSE_PAIRING_ENABLED", "").lower() == "true"
        and os.getenv("AXS_MUSE_PUBLISH_TENANT") == tenant
        and os.getenv("AXS_MUSE_PAIRING_USER") == user.usuario_id
        and os.getenv("AXS_MUSE_PAIRING_HOME") == user.casa_id
        and bool(os.getenv("AXS_MUSE_PUBLISH_BINDING")))
    return {"estado": "no_vinculado", "disponible": available,
            "nombre_visitante_incluido": bool(available and configured_names)}


def revoke(db, gov, user, tenant, session_token):
    authorize(db, gov, user, tenant, require_pilot=False)
    binding = db.query(MuseBinding).filter_by(condominio_id=tenant,
        usuario_id=user.usuario_id, casa_id=user.casa_id).with_for_update().first()
    pairing = db.query(MusePairing).filter_by(condominio_id=tenant,
        usuario_id=user.usuario_id, casa_id=user.casa_id).with_for_update().first()
    changed = False
    if binding and not binding.revoked_at:
        binding.revoked_at = datetime.utcnow()
        _audit(db, user, tenant, session_token, "revocar", binding.binding_id)
        changed = True
    if pairing and pairing.status in ("awaiting", "uncertain"):
        pairing.status = "blocked"
        _audit(db, user, tenant, session_token, "cancelar", pairing.pairing_id)
        changed = True
    if changed:
        db.commit()
    return {"estado": "no_vinculado"}
