"""Optional Web Push. Never performs network I/O in an access transaction.

An accepted push is not proof of display on a phone. Delivery is at least once
after uncertain network outcomes; stable notification tags coalesce repeats.
"""
import asyncio
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.exc import IntegrityError
from backend.db.core import Casa, Usuario, AccessLevel, WebPushSubscription, WebPushDelivery, Visita
from backend.core.scope.validator import validar_scope
from backend.core.tenant.context import _set_postgres_tenant

logger = logging.getLogger("axs.webpush")


def pilot_tenants():
    return {value.strip() for value in os.getenv("AXS_WEB_PUSH_CONDOMINIOS", "").split(",") if value.strip()}


def enabled(tenant=None, house=None):
    houses = {value.strip() for value in os.getenv("AXS_WEB_PUSH_CASAS", "").split(",") if value.strip()}
    return bool(os.getenv("AXS_WEB_PUSH_ENABLED", "").lower() == "true"
                and os.getenv("AXS_WEB_PUSH_VAPID_PUBLIC_KEY")
                and os.getenv("AXS_WEB_PUSH_VAPID_PRIVATE_KEY")
                and os.getenv("AXS_WEB_PUSH_VAPID_SUBJECT", "").startswith(("mailto:", "https://"))
                and pilot_tenants() and (tenant is None or tenant in pilot_tenants())
                and (house is None or not houses or house in houses))


def endpoint_key(endpoint):
    return hashlib.sha256(endpoint.encode()).hexdigest()


def validate_subscription(subscription):
    """Only browser push-service hosts; endpoints must never become arbitrary SSRF."""
    try:
        endpoint = subscription["endpoint"]
        if not isinstance(endpoint, str) or len(endpoint) > 2048:
            raise ValueError()
        parsed = urlsplit(endpoint)
        host = parsed.hostname or ""
        allowed = host == "fcm.googleapis.com" or any(host == suffix or host.endswith("." + suffix) for suffix in (
            "push.apple.com", "push.services.mozilla.com", "notify.windows.com"))
        if not allowed or parsed.scheme != "https" or parsed.port not in (None, 443) or parsed.username or parsed.password or parsed.fragment:
            raise ValueError()
        keys = subscription["keys"]
        def decode(value):
            if not isinstance(value, str) or len(value) > 256:
                raise ValueError()
            return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        public, auth = decode(keys["p256dh"]), decode(keys["auth"])
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public)
        if len(auth) != 16:
            raise ValueError()
        return {"endpoint": endpoint, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]}}
    except (KeyError, ValueError, TypeError, AttributeError):
        raise HTTPException(422, "Suscripción push inválida") from None


def authorized_resident(db, user, *, tenant=None, house=None):
    if (not user or user.rol != "RESIDENTE" or not user.condominio_id or not user.casa_id
            or (tenant and user.condominio_id != tenant) or (house and user.casa_id != house)):
        raise HTTPException(403, "Se requiere una cuenta de residente vinculada a su vivienda")
    if not validar_scope(db, user, user.condominio_id, AccessLevel.RESIDENTE):
        raise HTTPException(403, "Tu cuenta no tiene acceso vigente al residencial")
    _set_postgres_tenant(db, user.condominio_id)
    if not db.query(Casa).filter_by(casa_id=user.casa_id, condominio_id=user.condominio_id).first():
        raise HTTPException(403, "La vivienda ya no está disponible")
    return user


def subscribe(db, user, subscription, include_name, *, auditoria=None):
    subscription = validate_subscription(subscription)
    # Serialize the per-identity device limit, including concurrent registrations.
    db.query(Usuario).filter_by(usuario_id=user.usuario_id).with_for_update().one()
    key = endpoint_key(subscription["endpoint"])
    row = db.query(WebPushSubscription).filter_by(subscription_id=key).with_for_update().first()
    if row and row.usuario_id != user.usuario_id:
        raise HTTPException(409, "Este navegador está vinculado a otra cuenta. Retira el permiso de notificaciones del sitio y vuelve a activarlo.")
    if not row or not row.enabled:
        count = db.query(WebPushSubscription).filter_by(usuario_id=user.usuario_id, enabled=True).count()
        if count >= 5:
            raise HTTPException(409, "Ya tienes cinco dispositivos con avisos activos")
    if not row:
        row = WebPushSubscription(subscription_id=key, usuario_id=user.usuario_id,
                                  condominio_id=user.condominio_id, casa_id=user.casa_id)
        db.add(row)
    if not row.enabled or row.casa_id != user.casa_id:
        row.subscribed_at = datetime.utcnow()
    row.casa_id, row.subscription = user.casa_id, subscription
    row.enabled, row.disabled_at, row.include_name = True, None, include_name
    if auditoria:
        from backend.services.event_outbox import encolar_evento
        encolar_evento(db, user.condominio_id, key, auditoria,
                      metadata={"canal": "webpush", "casa_id": user.casa_id, "include_name": include_name})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Este dispositivo ya está vinculado. Retira el permiso del sitio antes de volver a activarlo.") from None
    return {"active": True, "include_name": include_name}


def enqueue_movement(db, visita):
    """Called under a savepoint after the access audit is flushed, before commit."""
    movement = {"entrada_registrada": "entrada", "salida_registrada": "salida"}.get(visita.estado)
    if not movement or visita.destino_tipo != "vivienda" or not visita.destino_id:
        return
    stamp = getattr(visita, f"{movement}_registrada_en", None)
    if not stamp or not visita.entrada_registrada_en:
        return
    if stamp.tzinfo:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    now = datetime.utcnow()
    if stamp < now - timedelta(minutes=10) or stamp > now + timedelta(seconds=30):
        return
    event_id = endpoint_key(f"{visita.condominio_id}:{visita.visita_id}:{movement}:{stamp.isoformat()}")
    subscriptions = db.query(WebPushSubscription).filter_by(
        condominio_id=visita.condominio_id, casa_id=visita.destino_id, enabled=True).filter(
            WebPushSubscription.subscribed_at <= stamp).all()
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    for sub in subscriptions:
        db.execute(insert(WebPushDelivery).values(
            delivery_id=endpoint_key(event_id + ":" + sub.subscription_id), event_id=event_id,
            subscription_id=sub.subscription_id, condominio_id=visita.condominio_id,
            usuario_id=sub.usuario_id, casa_id=sub.casa_id, subscribed_at=sub.subscribed_at,
            visita_id=visita.visita_id, movimiento=movement, occurred_at=stamp,
            expires_at=stamp + timedelta(minutes=10), status="pending", attempts=0,
            next_attempt_at=now).on_conflict_do_nothing(index_elements=["delivery_id"]))
    if subscriptions:
        from backend.services.idle_worker import mark_after_commit
        mark_after_commit(db, "push")


def try_enqueue(db, visita):
    if not enabled(visita.condominio_id, visita.destino_id):
        return
    try:
        with db.begin_nested():
            enqueue_movement(db, visita)
    except Exception as exc:
        # Notification schema/config failure must not reject an access movement.
        logger.warning("Aviso no encolado (%s)", type(exc).__name__)


def send(subscription, payload, ttl):
    from pywebpush import webpush
    from requests import Session
    class NoRedirectSession(Session):
        def request(self, *args, **kwargs):
            kwargs["allow_redirects"] = False
            return super().request(*args, **kwargs)
    info = validate_subscription(subscription)
    with NoRedirectSession() as session:
        response = webpush(subscription_info=info, data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=os.environ["AXS_WEB_PUSH_VAPID_PRIVATE_KEY"],
            vapid_claims={"sub": os.environ["AXS_WEB_PUSH_VAPID_SUBJECT"]},
            timeout=5, ttl=ttl, requests_session=session)
    if not 200 <= response.status_code < 300:
        raise RuntimeError("PushNotAccepted")


def deliver_pending(db, tenant, *, now=None, sender=send, limit=10, activity=None):
    fixed_now = now
    now = now or datetime.utcnow()
    if not enabled(tenant):
        return 0
    _set_postgres_tenant(db, tenant)
    rows = db.query(WebPushDelivery).filter_by(condominio_id=tenant, status="pending").filter(
        WebPushDelivery.next_attempt_at <= now).order_by(WebPushDelivery.next_attempt_at).limit(limit).with_for_update(skip_locked=True).all()
    if activity is not None and rows:
        activity["busy"] = True
    accepted = 0
    for row in rows:
        now = fixed_now or datetime.utcnow()
        if not enabled(tenant, row.casa_id):
            row.status = "revoked"
            continue
        if row.expires_at <= now:
            row.status = "expired"
            continue
        sub = db.query(WebPushSubscription).filter_by(subscription_id=row.subscription_id, condominio_id=tenant).populate_existing().with_for_update().first()
        user = db.query(Usuario).filter_by(usuario_id=row.usuario_id).populate_existing().first()
        if (not sub or not sub.enabled or sub.usuario_id != row.usuario_id or sub.casa_id != row.casa_id
                or sub.subscribed_at != row.subscribed_at):
            row.status = "revoked"
            continue
        try:
            authorized_resident(db, user, tenant=tenant, house=row.casa_id)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            row.status = "revoked"
            continue
        from backend.services.resident_live_history import history, selected
        if selected(user):
            try:
                visita = next((v for v in history(db, user) if v.visita_id == row.visita_id), None)
            except HTTPException as exc:
                if exc.status_code != 403:
                    raise
                row.status = "revoked"
                continue
        else:
            visita = db.query(Visita).filter_by(visita_id=row.visita_id, condominio_id=tenant, destino_id=row.casa_id, destino_tipo="vivienda").first()
        if not visita:
            row.status = "revoked"
            continue
        # The preference is read again for each attempt, including retries.
        body = f"Visita: {visita.nombre_visitante[:120]}. " if sub.include_name else "Tienes un nuevo movimiento. "
        time = row.occurred_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/Mexico_City"))
        payload = {"event_id": row.event_id, "visita_id": row.visita_id, "movimiento": row.movimiento,
                   "body": body + time.strftime("%d/%m/%Y %H:%M") + " (CDMX)."}
        row.attempts += 1
        try:
            sender(sub.subscription, payload, max(1, int((row.expires_at - now).total_seconds())))
            row.status, row.accepted_at, row.last_error = "accepted", datetime.utcnow(), None
            accepted += 1
        except Exception as exc:
            response = getattr(exc, "response", None)
            status = getattr(response, "status_code", None)
            row.last_error = f"HTTP_{status}" if isinstance(status, int) else type(exc).__name__[:64]
            if status in (404, 410):
                sub.enabled, sub.disabled_at, row.status = False, now, "revoked"
            elif row.attempts >= 6 or (status and 400 <= status < 500 and status != 429):
                row.status = "failed"
            else:
                row.next_attempt_at = now + timedelta(seconds=min(300, 15 * 2 ** (row.attempts - 1)))
    db.query(WebPushDelivery).filter(WebPushDelivery.condominio_id == tenant,
        WebPushDelivery.expires_at < now - timedelta(days=7)).delete(synchronize_session=False)
    db.commit()
    return accepted


def delivery_cycle(core_factory, activity=None):
    from backend.core.recovery_gate import recovery_allowed
    if not enabled() or not recovery_allowed(core_factory=core_factory):
        if activity is not None:
            activity["busy"] = True
        return
    if os.getenv("AXS_RESIDENT_LIVE_HISTORY_ENABLED", "").lower() == "true":
        from backend.services.resident_live_history import enqueue_recent
        try:
            with core_factory() as db:
                enqueue_recent(db)
        except Exception as exc:
            logger.warning("Bitácora operativa pendiente de consulta (%s)", type(exc).__name__)
    for tenant in pilot_tenants():
        try:
            with core_factory() as db:
                if activity is None:
                    deliver_pending(db, tenant)
                else:
                    deliver_pending(db, tenant, activity=activity)
        except Exception as exc:
            if activity is not None:
                activity["busy"] = True
            logger.warning("Avisos pendientes de reintento (%s)", type(exc).__name__)


async def worker(core_factory):
    from backend.services.idle_worker import enabled as adaptive_enabled, run_adaptive
    # The resident pilot reads an independent source. Without an upstream
    # wakeup, slowing those reads could miss its notification latency/TTL.
    if adaptive_enabled() and os.getenv("AXS_RESIDENT_LIVE_HISTORY_ENABLED", "").lower() != "true":
        def cycle():
            activity = {"busy": False}
            delivery_cycle(core_factory, activity)
            return activity["busy"]
        await run_adaptive("push", cycle, hot_seconds=5, idle_seconds=420)
        return
    if adaptive_enabled():
        logger.info("FinOps push: external live-history cadence preserved")
    while True:
        await asyncio.to_thread(delivery_cycle, core_factory)
        await asyncio.sleep(5)

