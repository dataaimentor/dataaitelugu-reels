"""Instagram publishing through Meta's Graph API (Content Publishing).

Ported from dataaimentor-content-platform's publishing/meta_adapter.py (same
login flows, secrets, error classes and container polling), trimmed to Reels
and given one addition: a resumable upload of the local MP4 for the Facebook
Graph host, so a private repo needs no public media URL.

Secrets / variables (same names as content-platform):
  META_ACCESS_TOKEN   token for the @dataaitelugu professional account
  META_IG_USER_ID     numeric Instagram account id (not the username)
  META_LOGIN_FLOW     unified_login (default) | facebook_login | instagram_login
  META_API_VERSION    default v27.0
  PUBLIC_MEDIA_BASE_URL  optional: public https base where archive/ is served
                      (e.g. https://raw.githubusercontent.com/<owner>/<repo>/main
                      once the repo is public). Required for instagram_login,
                      which only accepts a public video_url.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

LOGIN_FLOW_HOSTS = {
    "instagram_login": "https://graph.instagram.com",
    "facebook_login": "https://graph.facebook.com",
    "unified_login": "https://graph.facebook.com",  # Business Integration System User token
}
RUPLOAD = "https://rupload.facebook.com/ig-api-upload"
RATE_LIMIT_ERROR_CODES = {4, 17, 32, 613}
AUTH_ERROR_CODES = {10, 102, 190, 200}

HttpTransport = Callable[[str, str, dict[str, str], Any, int], tuple[int, dict[str, Any]]]


def redact(text: str) -> str:
    out = re.sub(r"(access_token=)[^&\s\"']+", r"\1[redacted]", str(text))
    return re.sub(r"(Bearer |OAuth )(?!access_token)[A-Za-z0-9._\-|%]{6,}", r"\1[redacted]", out)


class MetaPublishError(RuntimeError):
    def __init__(self, message: str, transient: bool = False, error_code: int | None = None) -> None:
        super().__init__(redact(message))
        self.transient = transient
        self.error_code = error_code


class MetaAuthError(MetaPublishError):
    pass


class MetaRateLimitError(MetaPublishError):
    def __init__(self, message: str, error_code: int | None = None) -> None:
        super().__init__(message, transient=True, error_code=error_code)


class MetaMediaProcessingError(MetaPublishError):
    pass


def validate_public_https_url(url: str) -> str:
    p = urllib.parse.urlparse(str(url).strip())
    if p.scheme != "https" or not p.netloc or p.hostname in ("localhost", "127.0.0.1", "0.0.0.0"):
        raise MetaPublishError(f"Media URL must be a public https:// URL, got {url!r}")
    return str(url).strip()


def default_http_transport(method: str, url: str, headers: dict[str, str], data: Any,
                           timeout: int) -> tuple[int, dict[str, Any]]:
    """dict data is form-encoded; bytes are sent as the raw body (resumable upload)."""
    if isinstance(data, (bytes, bytearray)):
        body = bytes(data)
    else:
        body = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"error": {"message": raw[:500]}}
    except (urllib.error.URLError, TimeoutError) as exc:
        raise MetaPublishError(f"Network/timeout error calling Meta API: {exc}", transient=True) from exc


class MetaPublisher:
    def __init__(self, ig_user_id: str | None = None, access_token: str | None = None,
                 login_flow: str | None = None, api_version: str | None = None,
                 poll_interval: float = 5.0, poll_timeout: float = 300.0,
                 transport: HttpTransport | None = None, sleep_fn: Callable[[float], None] | None = None) -> None:
        self.ig_user_id = (ig_user_id if ig_user_id is not None else os.environ.get("META_IG_USER_ID", "")).strip()
        token = (access_token if access_token is not None else os.environ.get("META_ACCESS_TOKEN", "")).strip()
        if token.lower().startswith("bearer "):  # pasted with the auth scheme
            token = token[7:].strip()
        self._token = token
        self.login_flow = (login_flow or os.environ.get("META_LOGIN_FLOW") or "unified_login").strip().lower()
        if self.login_flow not in LOGIN_FLOW_HOSTS:
            raise ValueError(f"Unsupported META_LOGIN_FLOW {self.login_flow!r}; use one of {list(LOGIN_FLOW_HOSTS)}")
        self.api_version = (api_version or os.environ.get("META_API_VERSION") or "v27.0").strip()
        self.base_url = f"{LOGIN_FLOW_HOSTS[self.login_flow]}/{self.api_version}"
        self.poll_interval, self.poll_timeout = poll_interval, poll_timeout
        self.transport = transport or default_http_transport
        self.sleep = sleep_fn or time.sleep

    @property
    def can_upload_file(self) -> bool:
        """Resumable upload of a local file exists only on the Facebook Graph host."""
        return LOGIN_FLOW_HOSTS[self.login_flow] == "https://graph.facebook.com"

    def configured(self) -> bool:
        return bool(self.ig_user_id and self._token)

    def _require(self) -> None:
        if not self.ig_user_id:
            raise MetaAuthError("META_IG_USER_ID is not set.")
        if not self._token:
            raise MetaAuthError("META_ACCESS_TOKEN is not set.")

    def _raise_for(self, status: int, body: dict) -> None:
        if status < 400 and "error" not in body:
            return
        err = body.get("error") or {}
        code, sub = err.get("code"), err.get("error_subcode")
        msg = redact(str(err.get("message", f"Meta API HTTP {status}")))
        if status == 429 or code in RATE_LIMIT_ERROR_CODES:
            raise MetaRateLimitError(f"Meta rate limit ({code}): {msg}", error_code=code)
        if status in (401, 403) or code in AUTH_ERROR_CODES:
            raise MetaAuthError(f"Meta token/permission error (code={code}, subcode={sub}): {msg}", error_code=code)
        raise MetaPublishError(f"Meta API error (HTTP {status}, code={code}): {msg}",
                               transient=status >= 500 or code in {1, 2, 9007}, error_code=code)

    def _request(self, method: str, path: str, params: dict | None = None, data: dict | None = None,
                 timeout: int = 30) -> dict:
        self._require()
        url = f"{self.base_url}/{path.lstrip('/')}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        status, body = self.transport(method, url, {"Authorization": f"Bearer {self._token}"}, data, timeout)
        self._raise_for(status, body)
        return body

    # --- read-only -----------------------------------------------------------

    def validate_credentials(self) -> dict:
        """Check the token can see the configured account. Reads only."""
        if self.login_flow != "unified_login":
            got = self._request("GET", self.ig_user_id, params={"fields": "id,username"})
            if not got.get("id"):
                raise MetaAuthError("Credential check returned no Instagram account id.")
            return got
        me = self._request("GET", "me", params={"fields": "id"})
        if not me.get("id"):
            raise MetaAuthError("Unified Login token did not resolve to a Business Integration System User.")
        try:
            accounts = self._request("GET", "me/assigned_instagram_accounts",
                                     params={"fields": "id,username"}).get("data") or []
        except MetaPublishError:
            # A normal Facebook Login user token (Graph API Explorer) has no assigned accounts list; the
            # posting calls are the same on graph.facebook.com, so check the account directly instead.
            got = self._request("GET", self.ig_user_id, params={"fields": "id,username"})
            if not got.get("id"):
                raise MetaAuthError("Credential check returned no Instagram account id.")
            return {**got, "login_flow": "facebook_login"}
        hit = next((a for a in accounts if str(a.get("id", "")) == self.ig_user_id), None)
        if hit is None:
            ids = ", ".join(str(a.get("id")) for a in accounts if a.get("id")) or "(none)"
            raise MetaAuthError(f"META_IG_USER_ID is not among this integration's Instagram accounts: {ids}")
        return {"id": str(hit["id"]), "username": hit.get("username"), "login_flow": "unified_login"}

    def get_container_status(self, creation_id: str) -> dict:
        return self._request("GET", creation_id, params={"fields": "status_code,status"})

    def get_publication_details(self, media_id: str) -> dict:
        return self._request("GET", media_id, params={"fields": "id,permalink,timestamp"})

    # --- publishing ------------------------------------------------------------

    def create_container(self, payload: dict) -> str:
        cid = self._request("POST", f"{self.ig_user_id}/media", data=payload).get("id")
        if not cid:
            raise MetaPublishError("Meta /media returned no container id.")
        return str(cid)

    def upload_file(self, creation_id: str, video: Path) -> None:
        """Resumable upload of the local MP4 to a container made with upload_type=resumable."""
        data = Path(video).read_bytes()
        url = f"{RUPLOAD}/{self.api_version}/{creation_id}"
        headers = {"Authorization": f"OAuth {self._token}", "offset": "0", "file_size": str(len(data)),
                   "Content-Type": "application/octet-stream"}
        status, body = self.transport("POST", url, headers, data, 600)
        self._raise_for(status, body)
        if body and body.get("success") is False:
            raise MetaPublishError(f"Upload to Meta failed: {json.dumps(body)[:300]}", transient=True)

    def wait_for_container(self, creation_id: str) -> str:
        deadline = time.monotonic() + self.poll_timeout
        while True:
            st = self.get_container_status(creation_id)
            code = str(st.get("status_code", "")).upper()
            if code in ("FINISHED", "PUBLISHED"):
                return code
            if code in ("ERROR", "EXPIRED"):
                raise MetaMediaProcessingError(f"Container {creation_id} ended {code}: {st.get('status', '')}",
                                               transient=code == "EXPIRED")
            if time.monotonic() >= deadline:
                raise MetaMediaProcessingError(f"Timed out waiting for container {creation_id} (last {code})",
                                               transient=True)
            self.sleep(self.poll_interval)

    def publish_container(self, creation_id: str) -> str:
        mid = self._request("POST", f"{self.ig_user_id}/media_publish", data={"creation_id": creation_id}).get("id")
        if not mid:
            raise MetaPublishError("Meta /media_publish returned no media id.")
        return str(mid)

    def publish_reel(self, caption: str, video_url: str | None = None, video_file: Path | None = None,
                     cover_url: str | None = None, thumb_offset_ms: int | None = 250,
                     on_container_created: Callable[[str], None] | None = None) -> dict:
        """Container -> (upload) -> wait -> publish -> permalink. Give video_url, or video_file on the Facebook host."""
        params: dict[str, Any] = {"media_type": "REELS", "caption": caption, "share_to_feed": "true"}
        if cover_url:
            params["cover_url"] = validate_public_https_url(cover_url)
        elif thumb_offset_ms is not None:
            params["thumb_offset"] = str(int(thumb_offset_ms))
        if video_url:
            params["video_url"] = validate_public_https_url(video_url)
        elif video_file is not None:
            if not self.can_upload_file:
                raise MetaPublishError("instagram_login needs a public video URL (set PUBLIC_MEDIA_BASE_URL); "
                                       "file upload works only with facebook_login or unified_login")
            params["upload_type"] = "resumable"
        else:
            raise MetaPublishError("publish_reel needs video_url or video_file")
        creation_id = self.create_container(params)
        if on_container_created:
            on_container_created(creation_id)
        if not video_url:
            self.upload_file(creation_id, Path(video_file))
        self.wait_for_container(creation_id)
        media_id = self.publish_container(creation_id)
        details = self.get_publication_details(media_id)
        return {"provider": "meta", "creation_id": creation_id, "instagram_media_id": media_id,
                "permalink": details.get("permalink"), "published_at": details.get("timestamp")}
