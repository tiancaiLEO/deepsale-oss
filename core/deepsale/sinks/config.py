"""Workspace-scoped sink configuration and credential storage.

Credentials live only in this workspace's ``secrets.env`` (``chmod 600``) and
non-sensitive delivery targets live in ``config/sinks.json``. Summaries expose
only configured booleans and masked prefixes; the full secret never leaves the
file and is never echoed by an API response or error detail.
"""

from __future__ import annotations

import json
import os
import secrets as secrets_module
from pathlib import Path

from ..workspace import WorkspaceError, validate_secret_key

FEISHU_APP_ID_KEY = "DEEPSALE_FEISHU_APP_ID"
FEISHU_APP_SECRET_NAME = "DEEPSALE_FEISHU_APP_SECRET"
WECOM_WEBHOOK_KEY = "DEEPSALE_WECOM_WEBHOOK"
WECOM_SECRET_NAME = "DEEPSALE_WECOM_SECRET"

CREDENTIAL_KEYS = (
    FEISHU_APP_ID_KEY,
    FEISHU_APP_SECRET_NAME,
    WECOM_WEBHOOK_KEY,
    WECOM_SECRET_NAME,
)

FEISHU_FIELDS = (
    "enabled",
    "chat_id",
    "chat_type",
    "chat_name",
    "bound_open_id",
    "allowed_operators",
    "auto_bind_p2p",
)
WECOM_FIELDS = (
    "enabled",
    "mode",
    "corp_id",
    "agent_id",
    "touser",
)


class SinkConfigError(ValueError):
    """Raised when sink configuration is malformed; callers fail closed."""


def default_sinks_config() -> dict:
    return {
        "feishu": {
            "enabled": False,
            "chat_id": "",
            "chat_type": "",
            "chat_name": "",
            "bound_open_id": "",
            "allowed_operators": [],
            "auto_bind_p2p": True,
        },
        "wecom": {
            "enabled": False,
            "mode": "webhook",
            "corp_id": "",
            "agent_id": "",
            "touser": "@all",
        },
    }


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(value).strip()
    if isinstance(value, str):
        return value.strip()
    return ""


def _strict_bool(value, name: str, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().casefold()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
    raise SinkConfigError("%s_invalid" % name)


def normalize_feishu_config(raw) -> dict:
    base = default_sinks_config()["feishu"]
    if raw is None:
        return base
    if not isinstance(raw, dict):
        raise SinkConfigError("feishu_config_invalid")
    out = dict(base)
    if "enabled" in raw:
        out["enabled"] = _strict_bool(
            raw.get("enabled"), "feishu_enabled", base["enabled"]
        )
    if "auto_bind_p2p" in raw:
        out["auto_bind_p2p"] = _strict_bool(
            raw.get("auto_bind_p2p"), "feishu_auto_bind_p2p", base["auto_bind_p2p"]
        )
    for key in ("chat_id", "chat_name", "bound_open_id"):
        if key in raw:
            out[key] = _text(raw.get(key))
    if "chat_type" in raw:
        chat_type = _text(raw.get("chat_type")).casefold()
        out["chat_type"] = chat_type if chat_type in ("p2p", "group") else ""
    if "allowed_operators" in raw:
        operators = raw.get("allowed_operators")
        if operators is None:
            operators = []
        if not isinstance(operators, (list, tuple)):
            raise SinkConfigError("allowed_operators_invalid")
        cleaned: list[str] = []
        for item in operators:
            if not isinstance(item, str) or not item.strip():
                raise SinkConfigError("allowed_operators_invalid")
            text = item.strip()
            if any(ord(character) < 32 for character in text):
                raise SinkConfigError("allowed_operators_invalid")
            if text not in cleaned:
                cleaned.append(text)
        out["allowed_operators"] = cleaned
    return out


def normalize_wecom_config(raw) -> dict:
    base = default_sinks_config()["wecom"]
    if raw is None:
        return base
    if not isinstance(raw, dict):
        raise SinkConfigError("wecom_config_invalid")
    out = dict(base)
    if "enabled" in raw:
        out["enabled"] = _strict_bool(
            raw.get("enabled"), "wecom_enabled", base["enabled"]
        )
    if "mode" in raw:
        mode = _text(raw.get("mode")).casefold()
        if mode in ("webhook", "app"):
            out["mode"] = mode
    for key in ("corp_id", "agent_id"):
        if key in raw:
            out[key] = _text(raw.get(key))
    if "touser" in raw:
        out["touser"] = _text(raw.get("touser")) or "@all"
    return out


def normalize_sinks_config(raw) -> dict:
    if raw is None:
        payload = {}
    elif isinstance(raw, dict):
        payload = raw
    else:
        raise SinkConfigError("sinks_config_invalid")
    return {
        "feishu": normalize_feishu_config(payload.get("feishu")),
        "wecom": normalize_wecom_config(payload.get("wecom")),
    }


def _config_path(context) -> Path:
    return context.base_dir / "config" / "sinks.json"


def read_sinks_config(context) -> dict:
    path = _config_path(context)
    try:
        owned = context.require_owned(path)
        if not owned.is_file():
            return default_sinks_config()
    except (WorkspaceError, OSError):
        return default_sinks_config()
    try:
        payload = json.loads(owned.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        raise SinkConfigError("sinks_config_invalid") from None
    return normalize_sinks_config(payload)


def _atomic_write(context, path: Path, text: str, *, mode: int | None = None) -> None:
    owned = context.require_owned(path)
    owned.parent.mkdir(parents=True, exist_ok=True)
    temp = owned.parent / (".%s.%s.tmp" % (owned.name, secrets_module.token_hex(6)))
    temp_owned = context.require_owned(temp)
    try:
        temp_owned.write_text(text, encoding="utf-8", newline="\n")
        if mode is not None:
            try:
                os.chmod(temp_owned, mode)
            except OSError:
                pass
        os.replace(temp_owned, owned)
        if mode is not None:
            try:
                os.chmod(owned, mode)
            except OSError:
                pass
    finally:
        try:
            if temp_owned.exists():
                temp_owned.unlink()
        except OSError:
            pass


def write_sinks_config(context, config: dict) -> dict:
    normalized = normalize_sinks_config(config)
    _atomic_write(
        context,
        _config_path(context),
        json.dumps(normalized, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
    )
    return normalized


def mask_secret(value) -> str:
    """Return a short masked prefix, never the complete secret."""
    if not isinstance(value, str) or not value:
        return ""
    if len(value) <= 4:
        return "*" * len(value)
    return value[:3] + "***"


def read_credential(context, key: str) -> str:
    try:
        value = context.read_credential(key)
    except (WorkspaceError, OSError, UnicodeDecodeError):
        return ""
    return value.strip() if isinstance(value, str) else ""


def credential_summary(context) -> dict:
    feishu_app_id = read_credential(context, FEISHU_APP_ID_KEY)
    feishu_secret = read_credential(context, FEISHU_APP_SECRET_NAME)
    wecom_webhook = read_credential(context, WECOM_WEBHOOK_KEY)
    wecom_secret = read_credential(context, WECOM_SECRET_NAME)
    return {
        "feishu": {
            "app_id_configured": bool(feishu_app_id),
            "app_secret_configured": bool(feishu_secret),
            "configured": bool(feishu_app_id and feishu_secret),
            "app_id_masked": mask_secret(feishu_app_id),
            "app_secret_masked": mask_secret(feishu_secret),
        },
        "wecom": {
            "webhook_configured": bool(wecom_webhook),
            "secret_configured": bool(wecom_secret),
            "configured": bool(wecom_webhook or wecom_secret),
            "webhook_masked": mask_secret(wecom_webhook),
            "secret_masked": mask_secret(wecom_secret),
        },
    }


def sinks_summary(context) -> dict:
    config = read_sinks_config(context)
    return {
        "config": config,
        "credentials": credential_summary(context),
    }


def update_credentials(context, updates: dict) -> dict:
    """Update selected credential keys atomically; empty value removes a key."""
    if not isinstance(updates, dict):
        raise ValueError("credentials_must_be_an_object")
    cleaned: dict[str, str] = {}
    for key, value in updates.items():
        if key not in CREDENTIAL_KEYS:
            raise ValueError("unknown_credential_key")
        validate_secret_key(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise ValueError("credential_value_must_be_a_string")
        if any(ord(character) < 32 for character in value):
            raise ValueError("credential_value_invalid")
        cleaned[key] = value.strip()
    if not cleaned:
        return credential_summary(context)
    path = context.secrets_path
    try:
        owned = context.require_owned(path)
        existing = owned.read_text(encoding="utf-8") if owned.is_file() else ""
    except (WorkspaceError, OSError, UnicodeDecodeError):
        raise ValueError("secrets_file_unavailable") from None
    lines = existing.splitlines()
    pending = dict(cleaned)
    output: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            key = line.partition("=")[0].strip()
            if key in pending:
                value = pending.pop(key)
                if value != "":
                    output.append("%s=%s" % (key, value))
                continue
        output.append(line)
    for key in CREDENTIAL_KEYS:
        if key in pending:
            value = pending.pop(key)
            if value != "":
                output.append("%s=%s" % (key, value))
    for key, value in pending.items():
        if value != "":
            output.append("%s=%s" % (key, value))
    text = "\n".join(output)
    if text:
        text += "\n"
    _atomic_write(context, path, text, mode=0o600)
    return credential_summary(context)


__all__ = [
    "CREDENTIAL_KEYS",
    "FEISHU_APP_ID_KEY",
    "FEISHU_APP_SECRET_NAME",
    "WECOM_WEBHOOK_KEY",
    "WECOM_SECRET_NAME",
    "SinkConfigError",
    "default_sinks_config",
    "normalize_sinks_config",
    "normalize_feishu_config",
    "normalize_wecom_config",
    "read_sinks_config",
    "write_sinks_config",
    "mask_secret",
    "read_credential",
    "credential_summary",
    "sinks_summary",
    "update_credentials",
]
