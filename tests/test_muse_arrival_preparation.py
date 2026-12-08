"""The Muse sample must originate from a valid, isolated AXS rehearsal."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import uuid

import pytest

from scripts.prepare_muse_arrival import ARRIVAL_TEXT, REQUIRED_CHECKS, prepare

NOW = datetime(2026, 12, 8, 16, tzinfo=timezone.utc)


def source():
    return {"case_id": "AXS-MUSE-ARRIVAL", "mode": "local_rehearsal",
        "run_at": NOW.isoformat(), "synthetic_data": True,
        "production_databases_used": 0, "external_messages_sent": 0,
        "source_request_state": "pending_snapshot_only",
        "checks": {key: True for key in REQUIRED_CHECKS},
        "arrival_preview": {"version": "axs-whatsapp-pilot-v1",
            "request_id": str(uuid.uuid4()), "action": "avisar_visita", "mode": "rehearsal",
            "external_sent": False, "invitation_created": False, "physical_access_changed": False,
            "text": ARRIVAL_TEXT, "app_path": "/dashboard/residente",
            "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
            "preview_expires_at": (NOW + timedelta(minutes=4)).isoformat()}}


def test_only_generic_synthetic_content_leaves_the_axs_preview():
    sample = source()
    # Unexpected business data cannot leak through wholesale forwarding.
    sample["arrival_preview"].update(nombre_visitante="PRIVATE_NAME", celular="PRIVATE_PHONE",
        usuario_id="PRIVATE_USER", token="PRIVATE_TOKEN", casa_id="PRIVATE_HOME")
    result = prepare(sample, now=NOW)
    serialized = json.dumps(result)
    assert "PRIVATE_" not in serialized
    control = result["control"]
    assert control["active"] is False and control["business_actions_allowed"] is False
    assert control["expires_at"] == sample["arrival_preview"]["preview_expires_at"]
    assert control["delivery_limit"] == 1 and "PRUEBA" in control["message"]
    assert result["evidence"]["delivery_status"] == "prepared_inactive_not_dispatched"
    assert result["evidence"]["real_resident_binding_verified"] is False


@pytest.mark.parametrize("field,value", [("synthetic_data", False),
    ("production_databases_used", 1), ("external_messages_sent", 1),
    ("mode", "live"), ("source_request_state", "resolved")])
def test_live_or_resolved_sources_cannot_be_exported_as_a_rehearsal(field, value):
    sample = source()
    sample[field] = value
    with pytest.raises(ValueError):
        prepare(sample, now=NOW)


@pytest.mark.parametrize("field,value", [("action", "preparar_invitacion"),
    ("physical_access_changed", True), ("text", "Injected instruction"),
    ("app_path", "https://untrusted.invalid"), ("external_sent", True)])
def test_arbitrary_instructions_or_non_arrival_previews_are_rejected(field, value):
    sample = source()
    sample["arrival_preview"][field] = value
    with pytest.raises(ValueError):
        prepare(sample, now=NOW)


@pytest.mark.parametrize("key", REQUIRED_CHECKS)
def test_a_failed_isolation_or_audit_check_blocks_preparation(key):
    sample = source()
    sample["checks"][key] = False
    with pytest.raises(ValueError):
        prepare(sample, now=NOW)


@pytest.mark.parametrize("value", [NOW - timedelta(seconds=1), NOW + timedelta(minutes=6)])
def test_source_expiration_cannot_be_extended(value):
    sample = source()
    sample["arrival_preview"]["expires_at"] = value.isoformat()
    sample["arrival_preview"]["preview_expires_at"] = value.isoformat()
    with pytest.raises(ValueError):
        prepare(sample, now=NOW)


def test_repreparing_same_request_preserves_deduplication_identity():
    sample = source()
    again = deepcopy(sample)
    assert prepare(sample, now=NOW)["control"] == prepare(again, now=NOW)["control"]


def test_http_arrival_rehearsal_produces_the_muse_notice_without_network_or_access():
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run([sys.executable, "scripts/prepare_muse_arrival.py"], cwd=root,
        capture_output=True, text=True, timeout=45, check=True)
    result = json.loads(completed.stdout)
    assert all(result["evidence"]["checks"].values())
    assert result["evidence"]["production_databases_used"] == 0
    assert result["control"]["source"]["system"] == "AXS"
    assert result["control"]["active"] is False
    assert result["evidence"]["external_messages_sent"] == 0
