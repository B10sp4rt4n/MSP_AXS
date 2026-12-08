#!/usr/bin/env python3
"""Prepare a synthetic AXS HTTP arrival for the existing Muse GitHub watcher.

No network, publishing, production databases, real resident binding or sends.
Run from the repository root. The generated control is INACTIVE; publishing and
arming a fresh, unexpired event are separate steps after Muse is watching.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ARRIVAL_TEXT = "Tienes una visita esperando en caseta. Abre AXS para revisar y responder."
REQUIRED_CHECKS = (
    "notice_did_not_authorize_or_enter", "other_tenant_cannot_preview_notice",
    "request_pending_for_original_resident", "arrival_audit_is_durable",
)


def aware(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("An explicit timezone is required")
    return parsed.astimezone(timezone.utc)


def prepare(result, *, now=None):
    """Convert only the known local rehearsal; never treat a file as authority."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("An explicit clock timezone is required")
    if (result.get("case_id") != "AXS-MUSE-ARRIVAL"
            or result.get("mode") != "local_rehearsal"
            or result.get("synthetic_data") is not True
            or result.get("production_databases_used") != 0
            or result.get("external_messages_sent") != 0
            or result.get("source_request_state") != "pending_snapshot_only"
            or any(result.get("checks", {}).get(key) is not True for key in REQUIRED_CHECKS)):
        raise ValueError("Only the successful disposable AXS arrival rehearsal is accepted")
    preview = result["arrival_preview"]
    if (preview.get("version") != "axs-whatsapp-pilot-v1"
            or preview.get("action") != "avisar_visita"
            or preview.get("mode") != "rehearsal"
            or preview.get("external_sent") is not False
            or preview.get("invitation_created") is not False
            or preview.get("physical_access_changed") is not False
            or preview.get("text") != ARRIVAL_TEXT
            or preview.get("app_path") != "/dashboard/residente"):
        raise ValueError("Unexpected arrival preview; no message prepared")
    request_id = uuid.UUID(preview["request_id"])
    expiry = min(aware(preview["expires_at"]), aware(preview["preview_expires_at"]))
    observed = aware(result["run_at"])
    if not timedelta(0) <= now - observed <= timedelta(minutes=5):
        raise ValueError("The AXS pending snapshot is stale or future-dated")
    if not now < expiry <= now + timedelta(minutes=5):
        raise ValueError("The AXS notice expired or has an unexpected lifetime")

    event_id = "evt_" + uuid.uuid5(uuid.NAMESPACE_URL, "axs-muse-arrival:" + str(request_id)).hex
    # Readback reference, not a credential. Repreparing the same source keeps
    # the event and message identical rather than creating conflicting retries.
    nonce = "AXS-MUSE-" + hashlib.sha256(b"muse-readback:" + request_id.bytes).hexdigest()[:12].upper()
    test_id = "AXS-MUSE-ARRIVAL-" + now.strftime("%Y%m%d") + "-" + request_id.hex[:8]
    control = {
        "version": "axs-dot-trigger-probe-v1", "test_id": test_id,
        "mode": "synthetic", "revision": 3, "active": False,
        "event_id": event_id, "nonce": nonce, "armed_at": None,
        "expires_at": expiry.isoformat(),
        "target": "existing_whatsapp_conversation_with_salvador",
        "message": "AXS · PRUEBA DE LLEGADA GENERADA POR AXS: " + ARRIVAL_TEXT
            + " Es una prueba con datos ficticios; no corresponde a una visita real."
            + f" Referencia: {event_id}. Código: {nonce}.",
        "business_actions_allowed": False, "watcher_configured": False,
        "delivery_limit": 1, "watcher_mechanism": "github_connector_polling",
        "poll_interval_seconds": 60, "watcher_status": "awaiting_muse_confirmation",
        "expected_receipt_fields": ["test_id", "event_id", "nonce", "source_commit", "detected_at"],
        "source": {"system": "AXS", "environment": "disposable_local_rehearsal",
            "creation_route": "POST /solicitudes-acceso/{condominio_id}",
            "preview_route": "POST /whatsapp/piloto/preview",
            "request_state": "pending_snapshot_only", "live_binding_verified": False},
    }
    digest = hashlib.sha256(json.dumps(preview, sort_keys=True,
        ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    evidence = {
        "version": "axs-muse-arrival-preparation-v1", "test_id": test_id,
        "prepared_at": now.isoformat(), "event_id": event_id, "nonce": nonce,
        "axs_preview_sha256": digest, "source_environment": "disposable_local_rehearsal",
        "checks": result["checks"], "external_messages_sent": 0,
        "production_databases_used": 0, "real_resident_binding_verified": False,
        "continuous_delivery_implemented": False, "whatsapp_received_at": None,
        "delivery_status": "prepared_inactive_not_dispatched",
        "limitation": "The disposable database closes after preparing this synthetic event. "
            "This cannot validate live pending state, channel binding or production delivery.",
    }
    return {"control": control, "evidence": evidence}


if __name__ == "__main__":
    from scripts.rehearsal_whatsapp_pilot import run
    print(json.dumps(prepare(run(arrival_only=True)), ensure_ascii=False, indent=2))
