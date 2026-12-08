"""Real publisher classification and bounded read-only history reconciliation."""
import base64
from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest

from backend.services.muse_github_publisher import (
    GithubPublisher, PublishNotAttempted, PublishRetryable, PublishUncertain,
)

EVENT = "muse_" + "a" * 32


def publisher(handler):
    return GithubPublisher("test/private", "test/live", "TEST_ONLY",
        client=httpx.Client(transport=httpx.MockTransport(handler)))


def notice():
    return {"event_id": EVENT,
            "expires_at": (datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()}


def encoded_control(event_id=EVENT):
    body = {"version": "axs-muse-live-v1", "active": True,
        "mode": "resident_pilot", "event_id": event_id,
        "target": "existing_whatsapp_conversation",
        "business_actions_allowed": False, "delivery_limit": 1}
    return {"sha": "a" * 40, "content": base64.b64encode(json.dumps(body).encode()).decode()}


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_temporary_read_status_is_retryable_without_put(status):
    methods = []
    def handler(request):
        methods.append(request.method)
        return httpx.Response(status, headers={"Retry-After": "120"})
    with pytest.raises(PublishRetryable) as error:
        publisher(handler).publish(notice())
    assert error.value.retry_after == 120
    assert methods == ["GET"]


def test_network_read_timeout_is_retryable_without_put():
    methods = []
    def handler(request):
        methods.append(request.method)
        raise httpx.ReadTimeout("temporary", request=request)
    with pytest.raises(PublishRetryable):
        publisher(handler).publish(notice())
    assert methods == ["GET"]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_authentication_and_missing_control_require_intervention(status):
    methods = []
    def handler(request):
        methods.append(request.method)
        return httpx.Response(status)
    with pytest.raises(PublishNotAttempted) as error:
        publisher(handler).publish(notice())
    assert not isinstance(error.value, PublishRetryable)
    assert methods == ["GET"]


@pytest.mark.parametrize("status", [403, 429])
def test_explicit_github_rate_limit_is_retryable(status):
    reset = datetime.now(timezone.utc).timestamp() + 3600
    def handler(request):
        assert request.method == "GET"
        return httpx.Response(status, headers={"X-RateLimit-Remaining": "0",
                                          "X-RateLimit-Reset": str(reset)})
    with pytest.raises(PublishRetryable) as error:
        publisher(handler).publish(notice())
    assert 3590 < error.value.retry_after <= 3600


def test_rate_limit_without_wait_header_defers_at_least_one_minute():
    with pytest.raises(PublishRetryable) as error:
        publisher(lambda request: httpx.Response(429)).publish(notice())
    assert error.value.retry_after >= 60 and error.value.rate_limited is True


def test_retry_after_http_date_is_honored():
    from email.utils import format_datetime
    until = datetime.now(timezone.utc) + timedelta(minutes=2)
    def handler(request):
        return httpx.Response(429, headers={"Retry-After": format_datetime(until)})
    with pytest.raises(PublishRetryable) as error:
        publisher(handler).publish(notice())
    assert 110 < error.value.retry_after <= 120


def test_put_server_failure_remains_uncertain_instead_of_retryable():
    methods = []
    def handler(request):
        methods.append(request.method)
        return (httpx.Response(200, json=encoded_control()) if request.method == "GET"
                else httpx.Response(503))
    with pytest.raises(PublishUncertain):
        publisher(handler).publish(notice())
    assert methods == ["GET", "PUT"]


@pytest.mark.parametrize("payload", [[], {"sha": "a"*40, "content": "W10="},
    {"sha": "a"*40, "content": "bm90LWpzb24="}])
def test_malformed_read_is_blocked_without_a_write(payload):
    methods = []
    def handler(request):
        methods.append(request.method)
        return httpx.Response(200, json=payload)
    with pytest.raises(PublishNotAttempted) as error:
        publisher(handler).publish(notice())
    assert not isinstance(error.value, PublishRetryable)
    assert methods == ["GET"]


def test_history_second_page_is_pinned_and_finds_overwritten_control():
    shas = [f"{i:040x}" for i in range(1, 12)]
    pages = []
    reads = []
    now = datetime.now(timezone.utc)
    def handler(request):
        assert request.method == "GET"
        if request.url.path.endswith("/commits"):
            page = int(request.url.params["page"])
            pages.append((page, request.url.params["sha"]))
            values = shas[:10] if page == 1 else shas[10:]
            return httpx.Response(200, json=[{"sha": sha,
                "commit": {"committer": {"date": now.isoformat()}}} for sha in values])
        ref = request.url.params["ref"]
        reads.append(ref)
        return httpx.Response(200, json=encoded_control(EVENT if ref == shas[-1]
                                                       else "muse_" + "b"*32))
    found = publisher(handler).find_publication(EVENT, since=now)
    assert found.commit_sha == shas[-1]
    assert pages == [(1, "test/live"), (2, shas[0])]
    assert reads == shas


def test_history_budget_and_no_match_do_not_prove_that_publication_failed():
    pages = []
    now = datetime.now(timezone.utc)
    def handler(request):
        assert request.method == "GET"
        if request.url.path.endswith("/commits"):
            page = int(request.url.params["page"])
            pages.append(page)
            return httpx.Response(200, json=[{"sha": f"{page*10+i:040x}",
                "commit": {"committer": {"date": now.isoformat()}}} for i in range(10)])
        return httpx.Response(200, json=encoded_control("muse_"+"b"*32))
    assert publisher(handler).find_publication(EVENT, since=now, max_pages=1000) is None
    assert pages == [1, 2, 3]
