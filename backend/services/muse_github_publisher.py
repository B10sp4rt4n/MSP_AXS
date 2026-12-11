"""Publish one minimized notice per GitHub commit, never a WhatsApp receipt."""
import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
import re
import unicodedata

import httpx

PATH = "pilots/axs-whatsapp/trigger-probe.json"
MESSAGE = "AXS: hay una actualización para tu vivienda. Consulta AXS para ver los detalles."
SHA = re.compile(r"^[0-9a-f]{40}$")


class PublishConflict(Exception):
    """The contents API explicitly rejected a stale file SHA; no write occurred."""


class PublishNotAttempted(Exception):
    """A failure before a write was attempted; require operator intervention."""


class PublishRetryable(PublishNotAttempted):
    """A temporary GET failure: no PUT was attempted and retry is safe."""

    def __init__(self, message, *, retry_after=0, rate_limited=False):
        super().__init__(message)
        self.retry_after = retry_after
        self.rate_limited = rate_limited


@dataclass(frozen=True)
class PublicationMatch:
    commit_sha: str
    committed_at: datetime


class PublishUncertain(Exception):
    """The write may have occurred; do not automatically retry this notice."""


class PublishSuppressed(Exception):
    """The source became ineligible before any write was attempted."""


class GithubPublisher:
    def __init__(self, repository, branch, token, *, client=None):
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository or "")
                or not re.fullmatch(r"[A-Za-z0-9_./-]+", branch or "") or not token):
            raise ValueError("Invalid Muse repository, branch or credential")
        self.repository = repository
        self.branch = branch
        self._token = token
        self.client = client or httpx.Client(timeout=httpx.Timeout(12, connect=4), follow_redirects=False)

    def _get_json(self, url, params):
        headers = {"Authorization": "Bearer " + self._token,
                   "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        try:
            response = self.client.get(url, params=params, headers=headers)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            response = exc.response
            limited = (response.status_code == 403 and
                       (response.headers.get("X-RateLimit-Remaining") == "0"
                        or "Retry-After" in response.headers))
            if response.status_code in (408, 429) or response.status_code >= 500 or limited:
                delay = 0
                try:
                    value = response.headers.get("Retry-After", "0")
                    try:
                        delay = float(value)
                    except ValueError:
                        delay = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
                    if not math.isfinite(delay):
                        delay = 0
                except (ValueError, TypeError, OverflowError):
                    delay = 0
                try:
                    if response.headers.get("X-RateLimit-Remaining") == "0":
                        reset = (float(response.headers["X-RateLimit-Reset"])
                                 - datetime.now(timezone.utc).timestamp())
                        if math.isfinite(reset):
                            delay = max(delay, reset)
                except (KeyError, ValueError, TypeError, OverflowError):
                    pass
                rate_limited = limited or response.status_code == 429
                raise PublishRetryable("Temporary GitHub read failure",
                                       retry_after=max(60 if rate_limited else 0, delay),
                                       rate_limited=rate_limited) from exc
            raise PublishNotAttempted("Cannot safely read GitHub") from exc
        except httpx.RequestError as exc:
            raise PublishRetryable("Temporary GitHub read failure") from exc
        try:
            return response.json()
        except (ValueError, TypeError) as exc:
            raise PublishNotAttempted("Invalid GitHub read response") from exc

    def _read_control(self, ref):
        url = f"https://api.github.com/repos/{self.repository}/contents/{PATH}"
        data = self._get_json(url, {"ref": ref})
        try:
            sha = data["sha"]
            current = json.loads(base64.b64decode(data["content"]).decode("utf-8"))
            if (not SHA.fullmatch(sha) or not isinstance(current, dict)
                    or current.get("version") != "axs-muse-live-v1"):
                raise ValueError("Unexpected control file")
        except (ValueError, KeyError, TypeError, UnicodeError) as exc:
            raise PublishNotAttempted("Cannot safely read control file") from exc
        return sha, current

    def find_publication(self, event_id, *, since, max_pages=3):
        """Find positive publication evidence; absence never authorizes a PUT.

        Pin later pages to the first returned commit, so a changing branch does
        not change the page boundaries. This is bounded, read-only reconciliation.
        """
        if not re.fullmatch(r"muse_[0-9a-f]{32}", event_id or ""):
            raise PublishNotAttempted("Invalid notice ID")
        if since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)
        url = f"https://api.github.com/repos/{self.repository}/commits"
        head = self.branch
        for page in range(1, min(max_pages, 3) + 1):
            commits = self._get_json(url, {"sha": head, "path": PATH,
                "since": (since - timedelta(minutes=1)).isoformat(),
                "per_page": 10, "page": page})
            if not isinstance(commits, list):
                raise PublishNotAttempted("Invalid commit history")
            for index, commit in enumerate(commits):
                try:
                    sha = commit["sha"]
                    recorded = datetime.fromisoformat(commit["commit"]["committer"]["date"].replace("Z", "+00:00"))
                    if not SHA.fullmatch(sha) or recorded.tzinfo is None:
                        raise ValueError("Invalid commit")
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    raise PublishNotAttempted("Invalid commit history") from exc
                if page == 1 and index == 0:
                    head = sha
                _, control = self._read_control(sha)
                if (control.get("event_id") == event_id and control.get("active") is True
                        and control.get("mode") == "resident_pilot"
                        and control.get("target") == "existing_whatsapp_conversation"
                        and control.get("business_actions_allowed") is False
                        and control.get("delivery_limit") == 1):
                    return PublicationMatch(sha, recorded.astimezone(timezone.utc).replace(tzinfo=None))
            if len(commits) < 10:
                break
        return None

    def publish(self, notice, *, now=None, before_write=None):
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        try:
            expires = datetime.fromisoformat(notice["expires_at"])
            if expires.tzinfo is None or expires <= now:
                raise ValueError("Expired notice")
            event_id = notice["event_id"]
            if not re.fullmatch(r"muse_[0-9a-f]{32}", event_id):
                raise ValueError("Invalid notice ID")
        except (KeyError, ValueError, TypeError) as exc:
            raise PublishNotAttempted("Invalid or expired notice") from exc

        message = MESSAGE
        if (notice.get("name_included") is True
                and os.getenv("AXS_MUSE_INCLUDE_VISITOR_NAME", "").lower() == "true"):
            message = notice.get("message")
            if not isinstance(message, str) or len(message) > 320:
                raise PublishNotAttempted("Invalid notice message")
            lines = message.split("\n")
            if (len(lines) != 4 or not lines[0].startswith("AXS: ")
                    or not lines[1].startswith("Visita: ") or not lines[2].startswith("Hora: ")
                    or lines[3] != "Consulta AXS para ver los detalles."
                    or any(unicodedata.category(char).startswith("C") for char in message if char != "\n")):
                raise PublishNotAttempted("Invalid notice message")
        return self._write(event_id, message, expires, now, before_write)

    def publish_pairing(self, event_id, code, expires, *, now=None, before_write=None):
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        if (not re.fullmatch(r"muse_[0-9a-f]{32}", event_id or "")
                or not re.fullmatch(r"[0-9A-F]{10}", code or "")
                or expires.tzinfo is None or not now < expires <= now + timedelta(minutes=10)):
            raise PublishNotAttempted("Invalid pairing challenge")
        message = f"AXS: tu código de vinculación es {code}. Escríbelo en AXS; vence en un máximo de 10 minutos."
        return self._write(event_id, message, expires, now, before_write)

    def _write(self, event_id, message, expires, now, before_write):
        url = f"https://api.github.com/repos/{self.repository}/contents/{PATH}"
        headers = {"Authorization": "Bearer " + self._token,
                   "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        sha, _ = self._read_control(self.branch)

        # A five-minute request may expire or be answered while GitHub is read.
        if expires <= max(now, datetime.now(timezone.utc)):
            raise PublishSuppressed("Notice expired before publication")
        if before_write is not None and not before_write():
            raise PublishSuppressed("Source or binding is no longer eligible")

        # Every event is a distinct commit; the pairing code is time-limited.
        control = {"version": "axs-muse-live-v1", "mode": "resident_pilot", "active": True,
            "event_id": event_id, "armed_at": now.astimezone(timezone.utc).isoformat(),
            "expires_at": expires.astimezone(timezone.utc).isoformat(),
            "message": message, "target": "existing_whatsapp_conversation",
            "delivery_limit": 1, "business_actions_allowed": False}
        encoded = base64.b64encode((json.dumps(control, ensure_ascii=False, indent=2) + "\n").encode()).decode()
        body = {"message": "AXS: publicar aviso de vivienda", "content": encoded,
                "sha": sha, "branch": self.branch}
        try:
            result = self.client.put(url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise PublishUncertain("Write outcome unknown") from exc
        if result.status_code == 409:
            raise PublishConflict("Control changed concurrently")
        if result.status_code < 200 or result.status_code >= 300:
            # Even a server error can occur after a commit was created.
            raise PublishUncertain("Write outcome unknown")
        try:
            commit_sha = result.json()["commit"]["sha"]
            if not SHA.fullmatch(commit_sha):
                raise ValueError("Malformed commit")
        except (KeyError, TypeError, ValueError) as exc:
            raise PublishUncertain("Commit acknowledgment missing") from exc
        return commit_sha
