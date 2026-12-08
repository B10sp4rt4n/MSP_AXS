"""Publish one minimized notice per GitHub commit, never a WhatsApp receipt."""
import base64
from datetime import datetime, timedelta, timezone
import json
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
        try:
            existing = self.client.get(url, params={"ref": self.branch}, headers=headers)
            existing.raise_for_status()
            data = existing.json()
            sha = data["sha"]
            current = json.loads(base64.b64decode(data["content"]).decode("utf-8"))
            if (not SHA.fullmatch(sha) or current.get("version") != "axs-muse-live-v1"):
                raise ValueError("Unexpected control file")
        except (httpx.HTTPError, ValueError, KeyError, TypeError, UnicodeError) as exc:
            raise PublishNotAttempted("Cannot safely read control file") from exc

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
