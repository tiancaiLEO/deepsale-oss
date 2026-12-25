"""Pure-stdlib OpenAI-compatible judge client.

The client sends the pack-driven judge prompt to one HTTP endpoint and returns
only the transport receipt plus material-only JSON. It never reads reasoning
fields, the process environment or the user profile: credentials come from the
explicit workspace credential reader or an explicitly supplied local file.

Secrets are never placed in ``repr`` output, transport receipts or error text.
The total per-call deadline is shared by retries and model failover, and a model
is retired only for hard model errors (400/401/403/404), never for transient
transport failures, bad JSON or unverifiable material.
"""

from __future__ import annotations

import ipaddress
import json
import math
import os
import re
import socket
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .prompt_builder import build_judge_messages
from .workspace import WorkspaceError, require_private_entry

_TRANSIENT_HTTP_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})
_HARD_HTTP_CODES = frozenset({400, 401, 403, 404})
_RESERVED_PORT = 8520
_DEFAULT_SEPARATOR = "="
_FENCE_OPEN_RE = re.compile(r"^```[A-Za-z0-9_-]*\s*")
_FENCE_CLOSE_RE = re.compile(r"\s*```$")
_PROBE_PROMPT = "Reply only OK"
_PROBE_MAX_TOKENS = 32

_FALLBACK_ENV = "DEEPSALE_LLM_FALLBACK_MODELS"
_BASE_URL_ENV = "DEEPSALE_LLM_BASE_URL"
_API_KEY_ENV = "DEEPSALE_LLM_API_KEY"
_MODEL_ENV = "DEEPSALE_LLM_MODEL"
_TIMEOUT_ENV = "DEEPSALE_LLM_TIMEOUT_S"
_ATTEMPTS_ENV = "DEEPSALE_LLM_MAX_ATTEMPTS"
_PROVIDER_ENV = "DEEPSALE_LLM_PROVIDER"
_DISABLE_THINKING_ENV = "DEEPSALE_LLM_DISABLE_THINKING"
_BORDERLINE_ENV = "DEEPSALE_LLM_BORDERLINE_REVIEW"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect; the credential stays on the configured origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _direct_opener():
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect()
    ).open


class LLMConfigError(RuntimeError):
    """Invalid or missing judge configuration (never contains secrets)."""

    code = "llm_config_error"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _unquote(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def _is_loopback(host: str) -> bool:
    folded = host.strip().casefold()
    while folded.endswith("."):
        folded = folded[:-1]
    if not folded:
        return False
    if folded == "localhost" or folded.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(folded)
    except ValueError:
        return bool(
            re.fullmatch(
                r"(?:0[xX][0-9a-fA-F]+|\d+)(?:\.(?:0[xX][0-9a-fA-F]+|\d+))*",
                folded,
            )
        )
    if address.is_loopback or address.is_unspecified:
        return True
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        mapped = address.ipv4_mapped
        return mapped.is_loopback or mapped.is_unspecified
    return False


def _validate_base_url(value) -> str:
    if not isinstance(value, str):
        raise LLMConfigError("base_url_must_be_a_string")
    text = value.strip().rstrip("/")
    if not text:
        raise LLMConfigError("base_url_missing")
    if any(ch.isspace() for ch in text):
        raise LLMConfigError("base_url_invalid")
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        raise LLMConfigError("base_url_invalid") from None
    if parsed.scheme.lower() not in ("http", "https"):
        raise LLMConfigError("base_url_scheme_invalid")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise LLMConfigError("base_url_forbidden_parts")
    host = parsed.hostname
    if not isinstance(host, str) or not host.strip():
        raise LLMConfigError("base_url_host_missing")
    try:
        port = parsed.port
    except ValueError:
        raise LLMConfigError("base_url_port_invalid") from None
    if port == _RESERVED_PORT and _is_loopback(host):
        raise LLMConfigError("reserved_port_forbidden_%d" % _RESERVED_PORT)
    return text


def _validate_timeout(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LLMConfigError("timeout_s_must_be_a_number")
    timeout = float(value)
    if not math.isfinite(timeout) or timeout <= 0:
        raise LLMConfigError("timeout_s_must_be_positive_finite")
    return timeout


def _validate_attempts(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise LLMConfigError("max_attempts_must_be_a_positive_integer")
    return value


def _validate_temperature(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LLMConfigError("temperature_must_be_a_number")
    temperature = float(value)
    if not math.isfinite(temperature):
        raise LLMConfigError("temperature_must_be_finite")
    return temperature


def _validate_response_format(value) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise LLMConfigError("response_format_must_be_an_object")
    if not isinstance(value.get("type"), str) or not value["type"].strip():
        raise LLMConfigError("response_format_type_invalid")
    try:
        copied = json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError):
        raise LLMConfigError("response_format_not_serializable") from None
    if not isinstance(copied, dict):
        raise LLMConfigError("response_format_must_be_an_object")
    return copied


def _validate_model(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LLMConfigError("%s_must_be_a_non_empty_string" % name)
    return value.strip()


def _validate_fallbacks(value, model: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise LLMConfigError("fallback_models_must_be_a_sequence")
    ordered: list[str] = []
    for item in value:
        name = _validate_model(item, "fallback_model")
        if name == model or name in ordered:
            continue
        ordered.append(name)
    return tuple(ordered)


@dataclass(frozen=True)
class LLMJudgeConfig:
    """Validated judge client configuration with a redacted ``repr``."""

    base_url: str
    api_key: str = field(repr=False)
    model: str
    fallback_models: tuple[str, ...] = ()
    timeout_s: float = 60.0
    max_attempts: int = 2
    temperature: float | None = None
    response_format: dict | None = None
    disable_thinking: bool = False
    provider_hint: str = ""
    enable_borderline_review: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", _validate_base_url(self.base_url))
        if not isinstance(self.api_key, str) or not self.api_key.strip():
            raise LLMConfigError("api_key_must_be_a_non_empty_string")
        object.__setattr__(self, "api_key", self.api_key.strip())
        model = _validate_model(self.model, "model")
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "fallback_models", _validate_fallbacks(self.fallback_models, model))
        object.__setattr__(self, "timeout_s", _validate_timeout(self.timeout_s))
        object.__setattr__(self, "max_attempts", _validate_attempts(self.max_attempts))
        object.__setattr__(self, "temperature", _validate_temperature(self.temperature))
        object.__setattr__(self, "response_format", _validate_response_format(self.response_format))
        if not isinstance(self.disable_thinking, bool):
            raise LLMConfigError("disable_thinking_must_be_a_boolean")
        if not isinstance(self.provider_hint, str):
            raise LLMConfigError("provider_hint_must_be_a_string")
        object.__setattr__(self, "provider_hint", self.provider_hint.strip())
        if not isinstance(self.enable_borderline_review, bool):
            raise LLMConfigError("enable_borderline_review_must_be_a_boolean")

    def __repr__(self) -> str:
        return (
            "LLMJudgeConfig(base_url=%r, api_key='***', model=%r, "
            "fallback_models=%r, timeout_s=%r, max_attempts=%r, "
            "temperature=%r, response_format=%r, disable_thinking=%r, "
            "provider_hint=%r, enable_borderline_review=%r)"
            % (
                self.base_url,
                self.model,
                self.fallback_models,
                self.timeout_s,
                self.max_attempts,
                self.temperature,
                self.response_format,
                self.disable_thinking,
                self.provider_hint,
                self.enable_borderline_review,
            )
        )

    @classmethod
    def from_workspace(cls, context) -> "LLMJudgeConfig":
        """Read judge settings only via ``context.read_credential``."""
        keys = (
            _BASE_URL_ENV,
            _API_KEY_ENV,
            _MODEL_ENV,
            _FALLBACK_ENV,
            _TIMEOUT_ENV,
            _ATTEMPTS_ENV,
            _PROVIDER_ENV,
            _DISABLE_THINKING_ENV,
            _BORDERLINE_ENV,
        )
        values: dict[str, str] = {}
        for key in keys:
            try:
                raw = context.read_credential(key)
            except WorkspaceError as error:
                raise LLMConfigError(
                    "credential_source_rejected:%s" % type(error).__name__
                ) from None
            except UnicodeDecodeError as error:
                raise LLMConfigError(
                    "credential_source_unreadable:%s" % type(error).__name__
                ) from None
            except OSError as error:
                raise LLMConfigError(
                    "credential_source_unreadable:%s" % type(error).__name__
                ) from None
            if raw is None:
                continue
            text = _unquote(str(raw))
            if text:
                values[key] = text
        return _config_from_values(values)

    @classmethod
    def from_env_file(cls, path: Path) -> "LLMJudgeConfig":
        """Read judge settings from one explicit local ``KEY=VALUE`` file."""
        candidate = Path(os.fspath(path))
        try:
            candidate = require_private_entry(candidate)
        except WorkspaceError as error:
            raise LLMConfigError(
                "env_file_rejected:%s" % type(error).__name__
            ) from None
        except OSError as error:
            raise LLMConfigError(
                "env_file_unreadable:%s" % type(error).__name__
            ) from None
        try:
            info = os.lstat(candidate)
        except FileNotFoundError:
            raise LLMConfigError("env_file_missing") from None
        except OSError as error:
            raise LLMConfigError("env_file_unreadable:%s" % type(error).__name__) from None
        if not stat.S_ISREG(info.st_mode):
            raise LLMConfigError("env_file_not_regular")
        if info.st_nlink != 1:
            raise LLMConfigError("env_file_is_shared")
        try:
            text = candidate.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise LLMConfigError("env_file_unreadable:%s" % type(error).__name__) from None
        values: dict[str, str] = {}
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("export "):
                stripped = stripped[len("export ") :].strip()
            if _DEFAULT_SEPARATOR not in stripped:
                continue
            key, _, raw = stripped.partition(_DEFAULT_SEPARATOR)
            name = key.strip()
            value = _unquote(raw)
            if name and value:
                values[name] = value
        return _config_from_values(values)


def load_llm_config(context) -> LLMJudgeConfig:
    """Load the workspace-scoped OpenAI-compatible gateway configuration.

    Card copy shares the exact same credential source and gateway contract as
    the Phase 1.1 judge; a missing or invalid configuration is a typed error
    the caller may degrade from.
    """
    return LLMJudgeConfig.from_workspace(context)


def _parse_bool_flag(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().casefold() in ("1", "true", "yes", "on")


def _parse_fallback_models(value: str | None) -> tuple[str, ...]:
    if value is None:
        return ()
    text = value.strip()
    if not text:
        return ()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except ValueError:
            raise LLMConfigError("invalid_fallback_models") from None
        if not isinstance(parsed, list):
            raise LLMConfigError("invalid_fallback_models")
        items: list[str] = []
        for entry in parsed:
            if not isinstance(entry, str) or not entry.strip():
                raise LLMConfigError("invalid_fallback_models")
            items.append(entry.strip())
        return tuple(items)
    return tuple(part.strip() for part in text.split(",") if part.strip())


def _config_from_values(values: Mapping[str, str]) -> LLMJudgeConfig:
    required = (_BASE_URL_ENV, _API_KEY_ENV, _MODEL_ENV)
    for key in required:
        if not isinstance(values.get(key), str) or not values[key].strip():
            raise LLMConfigError("missing_required_config:%s" % key)
    timeout_text = values.get(_TIMEOUT_ENV)
    timeout_s = 60.0
    if timeout_text is not None and timeout_text.strip():
        try:
            timeout_s = float(timeout_text.strip())
        except ValueError:
            raise LLMConfigError("invalid_timeout_s") from None
    attempts_text = values.get(_ATTEMPTS_ENV)
    max_attempts = 2
    if attempts_text is not None and attempts_text.strip():
        try:
            max_attempts = int(attempts_text.strip())
        except ValueError:
            raise LLMConfigError("invalid_max_attempts") from None
    fallback_models = _parse_fallback_models(values.get(_FALLBACK_ENV))
    api_key = _unquote(values[_API_KEY_ENV])
    if not api_key:
        raise LLMConfigError("missing_required_config:%s" % _API_KEY_ENV)
    try:
        return LLMJudgeConfig(
            base_url=_unquote(values[_BASE_URL_ENV]),
            api_key=api_key,
            model=_unquote(values[_MODEL_ENV]),
            fallback_models=fallback_models,
            timeout_s=timeout_s,
            max_attempts=max_attempts,
            disable_thinking=_parse_bool_flag(values.get(_DISABLE_THINKING_ENV)),
            provider_hint=_unquote(values.get(_PROVIDER_ENV, "") or ""),
            enable_borderline_review=_parse_bool_flag(values.get(_BORDERLINE_ENV)),
        )
    except LLMConfigError:
        raise
    except (TypeError, ValueError):
        raise LLMConfigError("invalid_config") from None


def extract_content_only(response_payload: dict) -> str:
    """Return ``choices[0].message.content`` only; never reasoning fields."""
    if not isinstance(response_payload, dict):
        return ""
    choices = response_payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, dict):
        return ""
    message = first.get("message")
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        return ""
    return content


def _provider_family_and_thinking(config: LLMJudgeConfig, model: str) -> tuple:
    """Shared provider-family recognition for probe and judge request quirks."""
    hint = (config.provider_hint or "").strip().lower()
    folded_model = (model or "").strip().lower()
    magpie_or_deepseek = (
        hint.startswith("magpie")
        or hint.startswith("deepseek")
        or "deepseek" in folded_model
        or "magpie" in folded_model
    )
    thinking = None
    if magpie_or_deepseek or config.disable_thinking:
        thinking = {"type": "disabled"}
    return magpie_or_deepseek, thinking


def _probe_content_valid(content) -> bool:
    """Only a non-empty ordinary message content counts as a live probe."""
    if not isinstance(content, str):
        return False
    text = content.strip()
    if not text:
        return False
    if text in ("{}", "[]") or text.casefold() == "null":
        return False
    return True


def build_judge_client_from_workspace(
    context,
    *,
    opener=None,
    feedback_hints: Sequence[str] = (),
    should_stop=None,
) -> OpenAICompatibleJudgeClient:
    """Build the real client strictly from this workspace's ``secrets.env``."""
    config = LLMJudgeConfig.from_workspace(context)
    if opener is not None:
        return OpenAICompatibleJudgeClient(
            config,
            feedback_hints=feedback_hints,
            opener=opener,
            should_stop=should_stop,
        )
    return OpenAICompatibleJudgeClient(
        config, feedback_hints=feedback_hints, should_stop=should_stop
    )


def probe_connectivity(
    config: LLMJudgeConfig,
    *,
    opener=None,
    timeout_s: float | None = None,
) -> dict:
    """Bounded connectivity probe; never returns key, address, model or body."""
    if not isinstance(config, LLMJudgeConfig):
        raise LLMConfigError("config_must_be_an_LLMJudgeConfig")
    try:
        timeout = min(config.timeout_s, float(timeout_s or 10.0), 15.0)
    except (TypeError, ValueError):
        timeout = min(config.timeout_s, 10.0)
    if timeout <= 0:
        timeout = min(config.timeout_s, 10.0)
    _, thinking = _provider_family_and_thinking(config, config.model)
    body = {
        "model": config.model,
        "messages": [{"role": "user", "content": _PROBE_PROMPT}],
        "max_tokens": _PROBE_MAX_TOKENS,
        "temperature": 0,
        "stream": False,
    }
    if thinking is not None:
        body["thinking"] = thinking
    request = urllib.request.Request(
        config.base_url + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + config.api_key,
        },
        method="POST",
    )
    started = time.monotonic()

    def result(ok: bool, reachable: bool, error_code: str | None) -> dict:
        return {
            "ok": bool(ok),
            "configured": True,
            "reachable": bool(reachable),
            "error_code": error_code,
            "latency_ms": max(0, int((time.monotonic() - started) * 1000)),
        }

    response = None
    status = None
    try:
        if opener is not None:
            try:
                response = opener(request, timeout=timeout)
            except TypeError:
                response = opener(request)
        else:
            response = _direct_opener()(request, timeout=timeout)
        status = getattr(response, "status", None)
        if status is None:
            try:
                status = response.getcode()
            except Exception:
                status = None
        if isinstance(status, int) and 300 <= status < 400:
            return result(False, True, "redirect_forbidden")
        if isinstance(status, int) and status >= 400:
            return result(False, True, "http_%d" % status)
        try:
            raw = response.read(65536)
        except Exception:
            return result(False, True, "response_unreadable")
        if isinstance(raw, bytes):
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, TypeError):
                return result(False, True, "invalid_response")
        elif isinstance(raw, str):
            try:
                payload = json.loads(raw)
            except (ValueError, TypeError):
                return result(False, True, "invalid_response")
        else:
            return result(False, True, "invalid_response")
        if not isinstance(payload, dict):
            return result(False, True, "invalid_response")
        if payload.get("error"):
            return result(False, True, "api_error")
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            return result(False, True, "invalid_response")
        first = choices[0]
        if not isinstance(first, dict):
            return result(False, True, "invalid_response")
        message = first.get("message")
        if not isinstance(message, dict):
            return result(False, True, "invalid_response")
        content = message.get("content")
        if not _probe_content_valid(content):
            return result(False, True, "invalid_response")
        return result(True, True, None)
    except urllib.error.HTTPError as error:
        code = _http_error_code(error)
        if code is not None and 300 <= code < 400:
            return result(False, True, "redirect_forbidden")
        return result(False, True, ("http_%d" % code) if code is not None else "http_error")
    except (TimeoutError, socket.timeout):
        return result(False, False, "TIMEOUT")
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return result(False, False, "TIMEOUT")
        return result(False, False, "NETWORK_ERROR")
    except (ConnectionError, OSError):
        return result(False, False, "NETWORK_ERROR")
    except Exception:
        return result(False, False, "TRANSPORT_ERROR")
    finally:
        closer = getattr(response, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass


def _reject_constant(value):
    raise ValueError("non_standard_json_constant")


def parse_judge_json(content: str) -> dict | None:
    """Extract and parse the outermost JSON object from model text."""
    if not isinstance(content, str):
        return None
    text = content.strip()
    if not text:
        return None
    if text.startswith("```"):
        text = _FENCE_OPEN_RE.sub("", text, count=1)
        text = _FENCE_CLOSE_RE.sub("", text, count=1)
        text = text.strip()
    if not text:
        return None
    try:
        direct = json.loads(text, parse_constant=_reject_constant)
    except (ValueError, TypeError):
        direct = None
        direct_parsed = False
    else:
        direct_parsed = True
    if direct_parsed:
        return direct if isinstance(direct, dict) else None
    if text.startswith("["):
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < 0 or end <= start:
        return None
    try:
        parsed = json.loads(
            text[start : end + 1], parse_constant=_reject_constant
        )
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


def _complete_json_once(
    config: LLMJudgeConfig,
    messages: list[dict],
    *,
    model: str,
    token_budget: int,
    timeout: float,
    opener=None,
) -> tuple[dict | None, str | None]:
    """One bounded JSON completion attempt against a single candidate model."""
    response = None
    try:
        magpie_or_deepseek, thinking = _provider_family_and_thinking(config, model)
        body: dict = {
            "model": model,
            "messages": messages,
            "max_tokens": token_budget,
            "temperature": (
                config.temperature
                if config.temperature is not None
                else (0 if magpie_or_deepseek else 0.0)
            ),
            "stream": False,
        }
        response_format = config.response_format
        if magpie_or_deepseek and response_format is None:
            response_format = {"type": "json_object"}
        if response_format is not None:
            body["response_format"] = json.loads(json.dumps(response_format))
        if thinking is not None:
            body["thinking"] = thinking
        request = urllib.request.Request(
            config.base_url + "/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + config.api_key,
            },
            method="POST",
        )
        selected_opener = opener if opener is not None else _direct_opener()
        try:
            try:
                response = selected_opener(request, timeout=timeout)
            except TypeError:
                response = selected_opener(request)
        except Exception as error:
            kind, code = _classify_exception(error)
            if kind == "timeout":
                return None, "timeout"
            if kind == "redirect_forbidden":
                return None, "redirect_forbidden"
            if kind == "invalid_response":
                return None, code or "INVALID_JSON"
            return None, code or "TRANSPORT_ERROR"
        try:
            status = getattr(response, "status", None)
            if status is None:
                try:
                    status = response.getcode()
                except Exception:
                    status = None
            if isinstance(status, int) and 300 <= status < 400:
                return None, "redirect_forbidden"
            if isinstance(status, int) and status >= 400:
                return None, "http_%d" % status
            try:
                raw = response.read()
            except (TimeoutError, socket.timeout):
                return None, "timeout"
            except Exception:
                return None, "INVALID_JSON"
        finally:
            closer = getattr(response, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:
                    pass
        if isinstance(raw, bytes):
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return None, "INVALID_JSON"
        elif isinstance(raw, str):
            text = raw
        else:
            return None, "INVALID_JSON"
        try:
            payload = json.loads(text)
        except (ValueError, TypeError):
            return None, "INVALID_JSON"
        if not isinstance(payload, dict):
            return None, "INVALID_JSON"
        if payload.get("error"):
            return None, "api_error"
        content = extract_content_only(payload)
        parsed = parse_judge_json(content)
        if not isinstance(parsed, dict):
            return None, "INVALID_JSON"
        return parsed, None
    except Exception:
        return None, "TRANSPORT_ERROR"


def complete_json(
    config: LLMJudgeConfig,
    messages: list[dict],
    *,
    max_tokens: int = 384,
    timeout_s: float = 15.0,
    opener=None,
) -> tuple[dict | None, str | None]:
    """Bounded JSON completion with ordered fallback models; safe codes only."""
    try:
        if not isinstance(config, LLMJudgeConfig):
            return None, "config_invalid"
        if (
            not isinstance(messages, list)
            or not messages
            or not all(isinstance(message, dict) for message in messages)
        ):
            return None, "invalid_messages"
        try:
            timeout = float(timeout_s)
        except (TypeError, ValueError):
            timeout = 15.0
        if not math.isfinite(timeout) or timeout <= 0:
            timeout = 15.0
        timeout = min(float(config.timeout_s), timeout)
        try:
            token_budget = int(max_tokens)
        except (TypeError, ValueError):
            token_budget = 384
        if token_budget <= 0:
            token_budget = 384
        candidates: list[str] = []
        for name in (config.model, *config.fallback_models):
            if name not in candidates:
                candidates.append(name)
        deadline = time.monotonic() + timeout
        last_error: str | None = None
        for model in candidates:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, last_error or "timeout"
            parsed, error_code = _complete_json_once(
                config,
                messages,
                model=model,
                token_budget=token_budget,
                timeout=max(0.001, remaining),
                opener=opener,
            )
            if isinstance(parsed, dict) and error_code is None:
                return parsed, None
            last_error = error_code or "TRANSPORT_ERROR"
        return None, last_error
    except Exception:
        return None, "TRANSPORT_ERROR"


class _AttemptFailure(Exception):
    """Internal safe failure marker (never carries response bytes)."""

    def __init__(self, kind: str, code: str = "") -> None:
        self.kind = kind
        self.code = code
        super().__init__(kind)


def _http_error_code(error) -> int | None:
    code = getattr(error, "code", None)
    if isinstance(code, int) and not isinstance(code, bool):
        return code
    return None


def _classify_exception(error: BaseException) -> tuple[str, str]:
    """Classify an exception into a safe label and optional error code."""
    if isinstance(error, urllib.error.HTTPError):
        code = _http_error_code(error)
        if code is not None and 300 <= code < 400:
            return "redirect_forbidden", "redirect_forbidden"
        if code in _TRANSIENT_HTTP_CODES:
            return "transient_http", "http_%d" % code
        if code in _HARD_HTTP_CODES:
            return "hard_http", "http_%d" % code
        if code is not None:
            return "other_http", "http_%d" % code
        return "transient_http", "http_error"
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "timeout", "TIMEOUT"
    if isinstance(error, urllib.error.URLError):
        reason = getattr(error, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return "timeout", "TIMEOUT"
        return "connection", "NETWORK_ERROR"
    if isinstance(error, ConnectionError):
        return "connection", "NETWORK_ERROR"
    if isinstance(error, OSError):
        return "connection", "NETWORK_ERROR"
    if isinstance(error, (ValueError, json.JSONDecodeError)):
        return "invalid_response", "INVALID_JSON"
    return "transient_http", "TRANSPORT_ERROR"


class OpenAICompatibleJudgeClient:
    """Synchronous ``/chat/completions`` judge client with budgeted retries."""

    def __init__(
        self,
        config: LLMJudgeConfig,
        *,
        feedback_hints: Sequence[str] = (),
        opener=None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        if not isinstance(config, LLMJudgeConfig):
            raise LLMConfigError("config_must_be_an_LLMJudgeConfig")
        if isinstance(feedback_hints, (str, bytes)):
            raise LLMConfigError("feedback_hints_must_be_a_sequence")
        self.config = config
        self._feedback_hints = tuple(
            hint.strip()
            for hint in feedback_hints
            if isinstance(hint, str) and hint.strip()
        )
        self._opener = opener or _direct_opener()
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._should_stop = should_stop
        self._retired_models: set[str] = set()
        self.selected_model: str | None = None

    def _stop_requested(self) -> bool:
        callback = self._should_stop
        if not callable(callback):
            return False
        try:
            return bool(callback())
        except Exception:
            return True

    def _sleep_briefly(self, seconds: float) -> bool:
        """Sleep at most ``seconds`` while watching for a stop request."""
        if self._should_stop is None:
            if seconds > 0:
                self._sleep(seconds)
            return False
        deadline = self._clock() + max(0.0, seconds)
        while True:
            if self._stop_requested():
                return True
            remaining = deadline - self._clock()
            if remaining <= 0:
                return False
            self._sleep(min(0.05, remaining))

    def __repr__(self) -> str:
        return "OpenAICompatibleJudgeClient(model=%r, provider_hint=%r)" % (
            self.config.model,
            self.config.provider_hint,
        )

    @property
    def version(self) -> str:
        return "llm:%s:v1.1" % self.config.model

    def _candidate_models(self) -> list[str]:
        all_models: list[str] = []
        for name in (self.config.model, *self.config.fallback_models):
            if name not in self._retired_models and name not in all_models:
                all_models.append(name)
        pinned = self.selected_model
        if pinned and pinned not in self._retired_models and pinned in all_models:
            all_models.remove(pinned)
            all_models.insert(0, pinned)
        return all_models

    def _model_quirks(self, model: str) -> tuple[bool, dict | None, float, dict | None]:
        magpie_or_deepseek, thinking = _provider_family_and_thinking(
            self.config, model
        )
        if magpie_or_deepseek:
            response_format = (
                json.loads(json.dumps(self.config.response_format))
                if self.config.response_format is not None
                else {"type": "json_object"}
            )
            temperature = (
                self.config.temperature
                if self.config.temperature is not None
                else 0
            )
        else:
            response_format = (
                json.loads(json.dumps(self.config.response_format))
                if self.config.response_format is not None
                else None
            )
            temperature = (
                self.config.temperature
                if self.config.temperature is not None
                else 0.0
            )
        return magpie_or_deepseek, response_format, temperature, thinking

    def build_request_body(
        self,
        spec,
        signal,
        model: str | None = None,
        *,
        strict_json_reminder: bool = False,
    ) -> dict:
        """Build the OpenAI-compatible request body for one judge call."""
        chosen = model or self.config.model
        _, response_format, temperature, thinking = self._model_quirks(chosen)
        messages = build_judge_messages(
            spec, signal, feedback_hints=self._feedback_hints
        )
        if strict_json_reminder:
            reminder = (
                "上一次回复不是合法 JSON。请严格只输出一个合法的 8 字段 JSON 对象，"
                "不要 Markdown 代码块、不要任何解释或多余文字："
                "task_match, classification, side, window, worth_following, "
                "confidence, evidence_quote, reason，可选 missing_fields。"
            )
            for index in range(len(messages) - 1, -1, -1):
                if messages[index].get("role") == "user":
                    messages[index] = {
                        **messages[index],
                        "content": messages[index]["content"] + "\n\n" + reminder,
                    }
                    break
        body: dict = {
            "model": chosen,
            "messages": messages,
            "max_tokens": 1200,
            "n": 1,
        }
        if response_format is not None:
            body["response_format"] = response_format
        body["temperature"] = temperature
        if thinking is not None:
            body["thinking"] = thinking
        return body

    def _perform_http(self, body: dict, timeout_s: float) -> dict:
        endpoint = self.config.base_url + "/chat/completions"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            endpoint,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.config.api_key,
            },
            method="POST",
        )
        try:
            try:
                response = self._opener(request, timeout=timeout_s)
            except TypeError:
                response = self._opener(request)
        except Exception as error:  # classified without echoing text
            kind, code = _classify_exception(error)
            if kind == "redirect_forbidden":
                raise _AttemptFailure("redirect_forbidden", code) from None
            if kind in ("transient_http", "hard_http", "other_http"):
                raise _AttemptFailure(kind, code) from None
            if kind == "timeout":
                raise _AttemptFailure("timeout", code) from None
            if kind == "connection":
                raise _AttemptFailure("connection", code) from None
            if kind == "invalid_response":
                raise _AttemptFailure("invalid_response", code) from None
            raise _AttemptFailure("transient_http", code) from None
        try:
            status = getattr(response, "status", None)
            if status is None:
                try:
                    status = response.getcode()
                except Exception:
                    status = None
            if isinstance(status, int) and 300 <= status < 400:
                raise _AttemptFailure("redirect_forbidden", "redirect_forbidden")
            if isinstance(status, int) and status >= 400:
                if status in _TRANSIENT_HTTP_CODES:
                    raise _AttemptFailure("transient_http", "http_%d" % status)
                if status in _HARD_HTTP_CODES:
                    raise _AttemptFailure("hard_http", "http_%d" % status)
                raise _AttemptFailure("other_http", "http_%d" % status)
            try:
                raw = response.read()
            except Exception as error:
                kind, code = _classify_exception(error)
                raise _AttemptFailure(kind, code) from None
        finally:
            closer = getattr(response, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:
                    pass
        if isinstance(raw, bytes):
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise _AttemptFailure("invalid_response", "INVALID_JSON") from None
        elif isinstance(raw, str):
            text = raw
        else:
            raise _AttemptFailure("invalid_response", "INVALID_JSON")
        try:
            payload = json.loads(text)
        except (ValueError, TypeError):
            raise _AttemptFailure("invalid_response", "INVALID_JSON") from None
        if not isinstance(payload, dict):
            raise _AttemptFailure("invalid_response", "INVALID_JSON")
        if payload.get("error"):
            raise _AttemptFailure("api_error", "api_error")
        content = extract_content_only(payload)
        parsed = parse_judge_json(content)
        if parsed is None:
            raise _AttemptFailure("invalid_response", "INVALID_JSON")
        return parsed

    def _failure_receipt(
        self,
        outcome: str,
        error_code: str,
        attempts: int,
        tried: list[str],
        errors: list[str],
    ) -> dict:
        return {
            "transport": {
                "outcome": outcome,
                "error_code": error_code,
                "attempts": attempts,
                "models_tried": list(tried),
                "errors": list(errors),
            },
            "material": None,
        }

    def judge(self, signal, spec) -> dict:
        deadline = self._clock() + self.config.timeout_s
        candidates = self._candidate_models()
        total_attempts = 0
        tried: list[str] = []
        errors: list[str] = []
        if not candidates:
            return self._failure_receipt(
                "http_error", "NO_MODEL_AVAILABLE", 0, tried, ["all_models_retired"]
            )
        last_failure: tuple[str, str] | None = None
        skip_remaining_models = False
        deadline_exhausted = False
        pin_allowed = True

        for model in candidates:
            if skip_remaining_models:
                break
            attempts_for_model = 0
            invalid_json_retries = 0
            while attempts_for_model < self.config.max_attempts:
                if self._stop_requested():
                    return self._failure_receipt(
                        "stopped", "STOPPED", total_attempts, tried, errors + ["stopped"]
                    )
                remaining = deadline - self._clock()
                if remaining <= 0:
                    last_failure = last_failure or ("timeout", "TIMEOUT")
                    if not deadline_exhausted:
                        errors.append("deadline_exhausted")
                    deadline_exhausted = True
                    break
                attempts_for_model += 1
                total_attempts += 1
                if model not in tried:
                    tried.append(model)
                body = self.build_request_body(
                    spec,
                    signal,
                    model,
                    strict_json_reminder=invalid_json_retries > 0,
                )
                try:
                    parsed = self._perform_http(body, max(0.001, remaining))
                except _AttemptFailure as failure:
                    kind = failure.kind
                    code = failure.code
                    errors.append(code.casefold() if code else kind)
                    if kind == "invalid_response":
                        last_failure = ("invalid_response", "INVALID_JSON")
                        pin_allowed = False
                        remaining = deadline - self._clock()
                        if (
                            invalid_json_retries < 1
                            and attempts_for_model < self.config.max_attempts
                            and remaining > 0
                        ):
                            invalid_json_retries += 1
                            continue
                        break
                    if kind == "hard_http":
                        last_failure = ("http_error", code)
                        self._retired_models.add(model)
                        if self.selected_model == model:
                            self.selected_model = None
                        break
                    if kind in ("redirect_forbidden", "api_error"):
                        last_failure = ("http_error", code)
                        skip_remaining_models = True
                        break
                    if kind in ("transient_http", "timeout", "connection"):
                        if kind == "timeout":
                            last_failure = ("timeout", "TIMEOUT")
                        elif kind == "connection":
                            last_failure = ("network_error", code or "NETWORK_ERROR")
                            skip_remaining_models = True
                        else:
                            last_failure = ("http_error", code)
                        if attempts_for_model >= self.config.max_attempts:
                            break
                        remaining = deadline - self._clock()
                        if remaining <= 0:
                            break
                        backoff = min(
                            0.5 * attempts_for_model,
                            max(0.0, remaining - 0.1),
                        )
                        if backoff > 0 and self._sleep_briefly(backoff):
                            return self._failure_receipt(
                                "stopped",
                                "STOPPED",
                                total_attempts,
                                tried,
                                errors + ["stopped"],
                            )
                        if self._stop_requested():
                            return self._failure_receipt(
                                "stopped",
                                "STOPPED",
                                total_attempts,
                                tried,
                                errors + ["stopped"],
                            )
                        if self._clock() >= deadline:
                            break
                        continue
                    if kind == "other_http":
                        last_failure = ("http_error", code)
                        break
                    last_failure = ("network_error", code or "NETWORK_ERROR")
                    skip_remaining_models = True
                    break
                else:
                    if pin_allowed:
                        self.selected_model = model
                    return {
                        "transport": {
                            "outcome": "ok",
                            "model": model,
                            "attempts": total_attempts,
                            "models_tried": list(tried),
                        },
                        "material": parsed,
                    }
            if skip_remaining_models or deadline_exhausted:
                break

        if last_failure is None:
            return self._failure_receipt(
                "timeout", "TIMEOUT", total_attempts, tried, errors or ["deadline_exhausted"]
            )
        outcome, code = last_failure
        if outcome == "invalid_response":
            return self._failure_receipt(
                "invalid_response", "INVALID_JSON", total_attempts, tried, errors
            )
        return self._failure_receipt(outcome, code, total_attempts, tried, errors)

    def review_borderline(self, signal, spec, prior_packet=None) -> dict | None:
        """Re-check an allowed borderline item when review is enabled."""
        if not self.config.enable_borderline_review:
            return None
        return self.judge(signal, spec)
