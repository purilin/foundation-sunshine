"""Optional libsecret (Freedesktop Secret Service) credential storage for Foundation Sunshine Panel."""

from __future__ import annotations

import json

try:
    import gi

    gi.require_version("Secret", "1")
    from gi.repository import Secret

    _SCHEMA = Secret.Schema.new(
        "dev.purilin.FoundationSunshinePanel.Credentials",
        Secret.SchemaFlags.NONE,
        {"base_url": Secret.SchemaAttributeType.STRING},
    )
    SECRET_AVAILABLE = True
except Exception:
    Secret = None  # type: ignore[assignment]
    _SCHEMA = None
    SECRET_AVAILABLE = False


def load_credentials(base_url: str) -> tuple[str, str] | None:
    if not SECRET_AVAILABLE or Secret is None or _SCHEMA is None:
        return None
    try:
        raw = Secret.password_lookup_sync(_SCHEMA, {"base_url": base_url}, None)
        if not raw:
            return None
        parsed = json.loads(raw)
        user = str(parsed.get("username") or "")
        pwd = str(parsed.get("password") or "")
        return (user, pwd) if (user and pwd) else None
    except Exception:
        return None


def save_credentials(base_url: str, username: str, password: str) -> bool:
    if not SECRET_AVAILABLE or Secret is None or _SCHEMA is None:
        return False
    try:
        payload = json.dumps({"username": username, "password": password})
        return bool(
            Secret.password_store_sync(
                _SCHEMA,
                {"base_url": base_url},
                Secret.COLLECTION_DEFAULT,
                f"Foundation Sunshine ({base_url})",
                payload,
                None,
            )
        )
    except Exception:
        return False


def clear_credentials(base_url: str) -> bool:
    if not SECRET_AVAILABLE or Secret is None or _SCHEMA is None:
        return False
    try:
        return bool(Secret.password_clear_sync(_SCHEMA, {"base_url": base_url}, None))
    except Exception:
        return False
