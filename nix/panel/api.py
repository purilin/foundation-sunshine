"""Pure-stdlib HTTPS client for the local Foundation Sunshine Web API."""

from __future__ import annotations

import base64
import http.cookiejar
import json
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# Read-only metadata keys returned by GET /api/config that must not be written back on POST /api/config.
READONLY_CONFIG_KEYS = frozenset(
    {
        "status",
        "platform",
        "version",
        "windows_build",
        "widget_token_configured",
        "active_encoder",
        "active_hevc_mode",
        "active_av1_mode",
        "nvidia_vsync",
        "active_nvenc_frame_budget",
        "display_devices",
        "adapters",
        "pair_name",
        "usb_forwarding_config_version",
        "mat_live_pipe",
        "mat_live_producer",
    }
)


@dataclass(frozen=True)
class ApiResult:
    ok: bool
    status: int
    data: Any = None
    error: str = ""
    auth_required: bool = False


def api_status_ok(res: ApiResult) -> bool:
    """Handle Sunshine endpoints serialized via boost::property_tree::write_json (string booleans)."""
    if not res.ok:
        return False
    if isinstance(res.data, dict) and "status" in res.data:
        val = res.data["status"]
        return val is True or (isinstance(val, str) and val.lower() == "true")
    return True


def merge_config_updates(cached_config: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Merge partial edits into a full cached /api/config object, stripping read-only fields."""
    merged = {
        k: v
        for k, v in cached_config.items()
        if k not in READONLY_CONFIG_KEYS and v is not None
    }
    merged.update(updates)
    return merged


class SunshineApiClient:
    """Thread-safe HTTPS client for localhost Sunshine API endpoints."""

    def __init__(self, base_url: str = "https://localhost:47990", timeout: float = 4.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._lock = threading.RLock()
        self._username: str = ""
        self._password: str = ""
        self._cookie_jar = http.cookiejar.CookieJar()

        hostname = (urllib.parse.urlparse(self.base_url).hostname or "").lower()
        self._ssl_ctx = ssl.create_default_context()
        if hostname in LOOPBACK_HOSTS:
            # Sunshine uses a locally generated self-signed TLS certificate on localhost:47990.
            self._ssl_ctx.check_hostname = False
            self._ssl_ctx.verify_mode = ssl.CERT_NONE

        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=self._ssl_ctx),
            urllib.request.HTTPCookieProcessor(self._cookie_jar),
        )

    @property
    def has_credentials(self) -> bool:
        with self._lock:
            return bool(self._username and self._password)

    def set_credentials(self, username: str, password: str) -> None:
        with self._lock:
            self._username = username
            self._password = password

    def clear_credentials(self) -> None:
        with self._lock:
            self._username = ""
            self._password = ""
            self._cookie_jar.clear()

    def _headers(self, has_json_body: bool = False) -> dict[str, str]:
        with self._lock:
            username = self._username
            password = self._password
        headers = {
            "Accept": "application/json",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/",
        }
        if has_json_body:
            headers["Content-Type"] = "application/json"
        if username and password:
            raw = f"{username}:{password}".encode("utf-8")
            token = base64.b64encode(raw).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        return headers

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> ApiResult:
        url = f"{self.base_url}{path}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            url=url,
            data=body,
            headers=self._headers(has_json_body=payload is not None),
            method=method.upper(),
        )
        try:
            with self._lock:
                resp = self._opener.open(req, timeout=self.timeout)
            with resp:
                raw_text = resp.read().decode("utf-8", errors="replace")
                status = getattr(resp, "status", 200)
                if not raw_text.strip():
                    return ApiResult(ok=True, status=status, data={})
                try:
                    parsed = json.loads(raw_text)
                except json.JSONDecodeError:
                    parsed = raw_text
                return ApiResult(ok=True, status=status, data=parsed)
        except urllib.error.HTTPError as exc:
            err_text = ""
            try:
                err_text = exc.read().decode("utf-8", errors="replace")
            except Exception:
                err_text = str(exc)
            if exc.code in (401, 403):
                return ApiResult(
                    ok=False,
                    status=exc.code,
                    error="需要登录 Sunshine 账号密码",
                    auth_required=True,
                )
            return ApiResult(ok=False, status=exc.code, error=err_text or f"HTTP {exc.code}")
        except urllib.error.URLError as exc:
            return ApiResult(ok=False, status=0, error=f"无法连接 {self.base_url}（{exc.reason}）")
        except Exception as exc:
            return ApiResult(ok=False, status=0, error=str(exc))

    def login(self, username: str, password: str) -> ApiResult:
        with self._lock:
            self.set_credentials(username, password)
            res = self.request("POST", "/api/auth/login", {"username": username, "password": password})
            if res.ok:
                return res
            # Only fall back to Basic Auth probe if the session endpoint is missing/unsupported.
            if res.status in (404, 405):
                probe = self.get_config()
                if probe.ok:
                    return probe
            self.clear_credentials()
            return res

    def get_config(self) -> ApiResult:
        return self.request("GET", "/api/config")

    def save_config(self, full_config: dict[str, Any]) -> ApiResult:
        return self.request("POST", "/api/config", full_config)

    def list_clients(self) -> ApiResult:
        return self.request("GET", "/api/clients/list")

    def submit_pin(self, pin: str, name: str) -> ApiResult:
        return self.request("POST", "/api/pin", {"pin": pin.strip(), "name": name.strip() or "Moonlight"})

    def unpair_client(self, uuid: str) -> ApiResult:
        return self.request("POST", "/api/clients/unpair", {"uuid": uuid})

    def list_apps(self) -> ApiResult:
        return self.request("GET", "/api/apps")

    def save_app(self, apps: list[dict[str, Any]], edit_app: dict[str, Any]) -> ApiResult:
        return self.request("POST", "/api/apps", {"apps": apps, "editApp": edit_app})

    def delete_app(self, index: int) -> ApiResult:
        if not isinstance(index, int) or index < 0:
            return ApiResult(ok=False, status=0, error="无效的应用索引")
        return self.request("DELETE", f"/api/apps/{index}")
