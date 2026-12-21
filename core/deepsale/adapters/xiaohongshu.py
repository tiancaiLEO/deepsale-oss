"""Xiaohongshu adapter and shared read-only normalization.

Both source drivers (the free isolated-browser line and the optional paid API
line) hand their raw findings to this one adapter. It keeps tracking noise out
of the evidence URL, validates identifiers, and builds the single canonical
shape for posts and comments so the same note seen from both sources maps to
the same source object and the same admission-cache key.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

from ..drivers.base import SourceItem
from ..models import LeadSignal
from . import GenericAdapter

PLATFORM = "xiaohongshu"
OFFICIAL_HOSTS = frozenset({"www.xiaohongshu.com", "xiaohongshu.com"})
_NOTE_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_AUTHOR_BAD = re.compile(r"[|\x00-\x1f\x7f]+")
_XHS_TZ = timezone(timedelta(hours=8))


def validate_note_id(value) -> str:
    if not isinstance(value, str):
        raise ValueError("note_id_must_be_a_string")
    text = value.strip()
    if not _NOTE_ID.match(text) or text.casefold() in {"none", "null"}:
        raise ValueError("note_id_invalid")
    return text


def is_official_url(url: str) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    return host in OFFICIAL_HOSTS


def canonical_note_url(note_id: str) -> str:
    return "https://www.xiaohongshu.com/explore/%s" % validate_note_id(note_id)


def canonical_search_url(keyword: str) -> str:
    if not isinstance(keyword, str) or not keyword.strip():
        raise ValueError("keyword_required")
    cleaned = "".join(ch for ch in keyword if ord(ch) >= 32 and ch not in "|").strip()
    if not cleaned or len(cleaned) > 64:
        raise ValueError("keyword_invalid")
    from urllib.parse import quote

    return "https://www.xiaohongshu.com/search_result?keyword=%s&source=web_search_result_notes" % quote(
        cleaned, safe=""
    )


def normalize_author(value) -> tuple[str, str]:
    raw_id = ""
    display = ""
    if isinstance(value, dict):
        for key in ("user_id", "userId", "id", "red_id", "redId", "author_id", "authorId"):
            candidate = value.get(key)
            if isinstance(candidate, (str, int)) and str(candidate).strip():
                raw_id = str(candidate).strip()
                break
        for key in ("nickname", "nick_name", "name", "display_name", "displayName", "author", "title"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                display = candidate.strip()
                break
    elif isinstance(value, str):
        display = value.strip()
        raw_id = display
    cleaned_id = _AUTHOR_BAD.sub("_", raw_id).strip()[:64]
    cleaned_display = " ".join(display.split())[:100]
    if not cleaned_display:
        cleaned_display = cleaned_id or "anonymous"
    if not cleaned_id or cleaned_id.casefold() in {"none", "null"}:
        digest = hashlib.sha1(cleaned_display.encode("utf-8")).hexdigest()[:12]
        cleaned_id = "author_%s" % digest
    return cleaned_id, cleaned_display


def normalize_timestamp(value) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number <= 0:
            return None
        seconds = number / 1000.0 if number > 10**11 else number
        try:
            return datetime.fromtimestamp(seconds, tz=_XHS_TZ).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 64:
        return None
    if re.fullmatch(r"\d{10,13}", text):
        return normalize_timestamp(int(text))
    candidate = text.replace("Z", "+00:00")
    if "T" not in candidate and re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?", candidate):
        candidate = candidate.replace(" ", "T")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_XHS_TZ)
    return parsed.isoformat(timespec="seconds")


def _clean_text(value, limit: int = 20000) -> str:
    if not isinstance(value, str):
        return ""
    text = value.replace("\x00", "").strip()
    return text[:limit]


def canonical_post_text(title: str, body: str) -> str:
    title = _clean_text(title, 300)
    body = _clean_text(body)
    if title and body:
        return "%s\n%s" % (title, body)
    return title or body


def canonical_post_extended(title: str, body: str, cover_text: str = "") -> dict:
    return {
        "title": _clean_text(title, 300),
        "body": _clean_text(body),
        "cover_text": _clean_text(cover_text, 500),
    }


def canonical_comment_extended(note_id: str, by_author: bool) -> dict:
    return {"parent_note_id": validate_note_id(note_id), "by_author": bool(by_author)}


def _observation_id(prefix: str, stable_key: str) -> str:
    return "obs-%s-%s" % (prefix, hashlib.sha1(stable_key.encode("utf-8")).hexdigest()[:16])


def _timestamp_now(value) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return datetime.now().astimezone().isoformat(timespec="seconds")


def build_post_record(
    driver_id: str,
    note: dict,
    *,
    collected_at=None,
    observation_prefix: str = "post",
) -> dict:
    note_id = validate_note_id(note.get("note_id"))
    author_id, author_display = normalize_author(
        {
            "user_id": note.get("author_id"),
            "nickname": note.get("author_display"),
        }
    )
    title = _clean_text(note.get("title"), 300)
    body = _clean_text(note.get("body"))
    cover_text = _clean_text(note.get("cover_text"), 500)
    published_at = normalize_timestamp(note.get("published_at"))
    extended = canonical_post_extended(title, body, cover_text)
    return {
        "observation_id": _observation_id("%s-%s" % (observation_prefix, driver_id), "%s|post" % note_id),
        "driver_id": driver_id,
        "collected_at": _timestamp_now(collected_at),
        "fetch": {
            "platform": PLATFORM,
            "object_type": "post",
            "stable_source_id": note_id,
            "parent_stable_source_id": None,
            "canonical_url": canonical_note_url(note_id),
            "author_handle": author_id,
            "author_display": author_display,
            "published_at": published_at,
            "structured_city": None,
            "text": canonical_post_text(title, body),
            "extended": extended,
        },
    }


def normalize_comment_mapping(
    mapping, *, note_id: str, note_author_id: str | None
) -> dict | None:
    if not isinstance(mapping, dict):
        return None
    content = ""
    for key in ("content", "text", "note", "comment", "body"):
        candidate = mapping.get(key)
        if isinstance(candidate, str) and candidate.strip():
            content = _clean_text(candidate, 5000)
            break
    if not content:
        return None
    raw_id = None
    for key in ("comment_id", "commentId", "id", "cid"):
        candidate = mapping.get(key)
        if isinstance(candidate, (str, int)) and str(candidate).strip():
            raw_id = _AUTHOR_BAD.sub("_", str(candidate).strip())[:80]
            break
    if isinstance(raw_id, str) and raw_id.casefold().startswith("comment-"):
        raw_id = raw_id[len("comment-") :]
    author_value = None
    for key in ("user", "author", "user_info", "author_info", "userInfo", "authorInfo"):
        if key in mapping:
            author_value = mapping.get(key)
            break
    if author_value is None:
        author_value = {"user_id": mapping.get("user_id"), "nickname": mapping.get("nickname")}
    author_id, author_display = normalize_author(author_value)
    by_author = bool(note_author_id and author_id == note_author_id)
    if raw_id is None:
        raw_id = hashlib.sha1(
            ("%s|%s|%s" % (author_id, content, mapping.get("time") or "")).encode("utf-8")
        ).hexdigest()[:16]
    published = None
    for key in ("time", "published_at", "create_time", "createTime", "timestamp", "date"):
        if mapping.get(key) is not None:
            published = normalize_timestamp(mapping.get(key))
            if published:
                break
    return {
        "comment_id": raw_id,
        "text": content,
        "author_id": author_id,
        "author_display": author_display,
        "by_author": by_author,
        "published_at": published,
    }


def build_comment_records(
    driver_id: str,
    note_id: str,
    comments,
    *,
    note_author_id: str | None = None,
    collected_at=None,
    limit: int = 20,
) -> list[dict]:
    note_id = validate_note_id(note_id)
    records: list[dict] = []
    seen: set[str] = set()
    if not isinstance(comments, (list, tuple)):
        return records
    for item in comments:
        if len(records) >= max(0, int(limit)):
            break
        normalized = normalize_comment_mapping(
            item, note_id=note_id, note_author_id=note_author_id
        )
        if normalized is None:
            continue
        stable_id = "%s:%s" % (note_id, normalized["comment_id"])
        if stable_id in seen:
            continue
        seen.add(stable_id)
        by_author = normalized["by_author"]
        if note_author_id and normalized["author_id"] == note_author_id:
            by_author = True
        records.append(
            {
                "observation_id": _observation_id(
                    "comment-%s" % driver_id, stable_id
                ),
                "driver_id": driver_id,
                "collected_at": _timestamp_now(collected_at),
                "fetch": {
                    "platform": PLATFORM,
                    "object_type": "comment",
                    "stable_source_id": stable_id,
                    "parent_stable_source_id": note_id,
                    "canonical_url": canonical_note_url(note_id),
                    "author_handle": normalized["author_id"],
                    "author_display": normalized["author_display"],
                    "published_at": normalized["published_at"],
                    "structured_city": None,
                    "text": normalized["text"],
                    "extended": canonical_comment_extended(note_id, by_author),
                },
            }
        )
    return records


def iter_dicts(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from iter_dicts(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_dicts(item)


def payload_data(payload):
    """Return the ``data`` node of an API envelope, or the payload itself."""
    if isinstance(payload, dict) and "data" in payload:
        return payload.get("data")
    return payload


def declared_note_id(mapping) -> str | None:
    """Only an explicit note identity field counts; never an echoed request."""
    if not isinstance(mapping, dict):
        return None
    for key in ("note_id", "noteId", "noteID"):
        candidate = mapping.get(key)
        if isinstance(candidate, str) and candidate.strip():
            try:
                return validate_note_id(candidate)
            except ValueError:
                return None
    return None


_NOTE_ID_KEYS = ("note_id", "noteId", "noteID")
_NOTE_LIKE_KEYS = (
    "title",
    "display_title",
    "displayTitle",
    "note_title",
    "desc",
    "body",
    "note_content",
)


def declared_note_ids(mapping) -> list[str]:
    """Every explicit note identity value declared by one node.

    A node may disagree with itself (``note_id`` beside ``noteId``) or declare
    its identity through ``id`` while carrying note fields. All of those are
    returned so callers can reject conflicts instead of picking one silently.
    """
    if not isinstance(mapping, dict):
        return []
    found: list[str] = []
    for key in _NOTE_ID_KEYS:
        if key not in mapping:
            continue
        candidate = mapping.get(key)
        if isinstance(candidate, str) and candidate.strip():
            try:
                found.append(validate_note_id(candidate))
            except ValueError:
                found.append("__invalid__")
        elif candidate is not None:
            found.append("__invalid__")
    looks_note = (
        "comment_id" not in mapping
        and "cid" not in mapping
        and any(key in mapping for key in _NOTE_LIKE_KEYS)
    )
    if looks_note and "id" in mapping:
        candidate = mapping.get("id")
        if isinstance(candidate, str) and candidate.strip():
            try:
                found.append(validate_note_id(candidate))
            except ValueError:
                found.append("__invalid__")
        elif candidate is not None:
            found.append("__invalid__")
    return found


def normalize_note_mapping(mapping, *, fallback_id: str | None = None) -> dict | None:
    if not isinstance(mapping, dict):
        return None
    note_id = None
    for key in ("note_id", "noteId", "noteID", "id"):
        candidate = mapping.get(key)
        if isinstance(candidate, str):
            try:
                note_id = validate_note_id(candidate)
                break
            except ValueError:
                continue
    if note_id is None and fallback_id is not None:
        try:
            note_id = validate_note_id(fallback_id)
        except ValueError:
            return None
    if note_id is None:
        return None
    title = ""
    for key in ("title", "display_title", "displayTitle", "note_title", "name"):
        candidate = mapping.get(key)
        if isinstance(candidate, str) and candidate.strip():
            title = candidate.strip()
            break
    body = ""
    for key in ("desc", "content", "body", "text", "description", "note_content"):
        candidate = mapping.get(key)
        if isinstance(candidate, str) and candidate.strip():
            body = candidate.strip()
            break
    if not title and not body:
        return None
    cover_text = ""
    for key in ("cover_text", "coverText", "ocr_text", "ocrText"):
        candidate = mapping.get(key)
        if isinstance(candidate, str) and candidate.strip():
            cover_text = candidate.strip()
            break
    author_value = None
    for key in ("user", "author", "user_info", "author_info", "userInfo", "authorInfo", "author_info"):
        if key in mapping and mapping.get(key) is not None:
            author_value = mapping.get(key)
            break
    if author_value is None:
        author_value = {
            "user_id": mapping.get("author_id") or mapping.get("user_id"),
            "nickname": mapping.get("author")
            if isinstance(mapping.get("author"), str)
            else mapping.get("nickname"),
        }
    author_id, author_display = normalize_author(author_value)
    published = None
    for key in (
        "published_at",
        "publish_time",
        "publishTime",
        "time",
        "create_time",
        "createTime",
        "last_update_time",
        "lastUpdateTime",
        "timestamp",
        "date",
    ):
        if mapping.get(key) is not None:
            published = normalize_timestamp(mapping.get(key))
            if published:
                break
    comments: list = []
    for key in ("comments", "comment_list", "commentList", "comment_data", "commentData"):
        candidate = mapping.get(key)
        if isinstance(candidate, list):
            comments = candidate
            break
    return {
        "note_id": note_id,
        "title": title,
        "body": body,
        "cover_text": cover_text,
        "author_id": author_id,
        "author_display": author_display,
        "published_at": published,
        "comments": comments,
    }


_NOTE_TARGET_KINDS = frozenset({
    "note", "notes", "normal", "video", "image", "img", "picture", "post",
    "article", "图文", "视频", "笔记",
})
_TARGET_TYPE_KEYS = (
    "model_type", "object_type", "target_type", "content_type", "item_type",
    "type", "kind", "card_type", "result_type", "data_type", "entity_type",
    "resource_type", "note_type",
)
_COMMENT_ID_KEYS = (
    "comment_id", "commentId", "commentID", "reply_id", "replyId",
    "parent_comment_id", "parentCommentId",
)


def _explicit_non_note_target(mapping) -> bool:
    if not isinstance(mapping, dict):
        return True
    if "model_type" in mapping:
        value = mapping.get("model_type")
        if not isinstance(value, str) or value.strip().casefold() != "note":
            return True
    for key in _TARGET_TYPE_KEYS:
        if key == "model_type" or key not in mapping:
            continue
        value = mapping.get(key)
        if value is None:
            continue
        if (
            not isinstance(value, str)
            or value.strip().casefold() not in _NOTE_TARGET_KINDS
        ):
            return True
    for key in _COMMENT_ID_KEYS:
        if key in mapping and mapping.get(key) is not None:
            return True
    return False


def extract_notes_from_payload(payload) -> list[dict]:
    data = payload_data(payload)
    items = None
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("items", "notes", "list", "results", "note_list"):
            value = data.get(key)
            if isinstance(value, list):
                items = value
                break
    if not isinstance(items, list):
        return []
    notes: list[dict] = []
    seen: set[str] = set()
    for candidate in items:
        if not isinstance(candidate, dict):
            continue
        if _explicit_non_note_target(candidate):
            continue
        declared = declared_note_ids(candidate)
        if declared and len(set(declared)) > 1:
            continue
        # A search item must carry its own note identity at the item level;
        # nested author/user objects are never treated as notes.
        if declared_note_id(candidate) is None and not (
            isinstance(candidate.get("id"), str)
            and any(
                isinstance(candidate.get(key), str) and candidate.get(key).strip()
                for key in ("title", "display_title", "desc", "content", "body")
            )
        ):
            continue
        normalized = normalize_note_mapping(candidate)
        if normalized is None:
            continue
        if normalized["note_id"] in seen:
            continue
        seen.add(normalized["note_id"])
        notes.append(normalized)
    return notes


_WEB_V3_SUCCESS_VALUES = frozenset({"0", "200", "ok", "success"})
_INTERACTION_COUNT_KEYS = (
    "liked_count",
    "collected_count",
    "comment_count",
    "share_count",
)
_WEB_V3_COUNT_RE = re.compile(
    r"^(?:[0-9]{1,12}(?:[.,][0-9]{1,2})?"
    r"|[0-9]{1,3}(?:,[0-9]{3}){1,3})"
    r"(?:万|亿|w|W|k|K)?\+?\Z"
)


def _web_v3_success_code(value) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, int):
        return value in (0, 200)
    if isinstance(value, str):
        return value.strip().casefold() in _WEB_V3_SUCCESS_VALUES
    return False


def _web_v3_success_status(value) -> bool:
    if value is True:
        return True
    if value is False or value is None:
        return False
    return _web_v3_success_code(value)


def _web_v3_markers_ok(node, *, require_marker: bool) -> bool:
    if not isinstance(node, dict):
        return False
    if require_marker and not any(
        key in node for key in ("ok", "status", "code", "success")
    ):
        return False
    if "ok" in node and node.get("ok") is not True:
        return False
    if "success" in node and node.get("success") is not True:
        return False
    if "code" in node and not _web_v3_success_code(node.get("code")):
        return False
    if "status" in node and not _web_v3_success_status(node.get("status")):
        return False
    return True


def _web_v3_envelope_ok(envelope) -> bool:
    return _web_v3_markers_ok(envelope, require_marker=True)


def _web_v3_error_present(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict, tuple, set)):
        return bool(value)
    if isinstance(value, (int, float)):
        return value != 0
    return bool(value)


def _web_v3_layer_identities(node, *, require_id: bool = False) -> list[str]:
    if not isinstance(node, dict):
        return ["__invalid__"]
    values: list[str] = []
    if require_id and "id" not in node:
        values.append("__invalid__")
    for key in ("id", "note_id", "noteId", "noteID"):
        if key not in node:
            continue
        candidate = node.get(key)
        if isinstance(candidate, str) and candidate.strip():
            try:
                values.append(validate_note_id(candidate))
            except ValueError:
                values.append("__invalid__")
        else:
            values.append("__invalid__")
    return values


def _web_v3_item_identities(item: dict) -> list[str]:
    return _web_v3_layer_identities(item, require_id=True)


def _web_v3_count(value) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value) if 0 <= value < 10**12 else ""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if len(text) > 20 or not _WEB_V3_COUNT_RE.match(text):
        return ""
    return text


def _web_v3_note_card(card, note_id: str) -> dict | None:
    if not isinstance(card, dict):
        return None
    declared = card.get("note_id")
    if not isinstance(declared, str) or not declared.strip():
        return None
    try:
        card_id = validate_note_id(declared)
    except ValueError:
        return None
    if card_id != note_id:
        raise ValueError("note_identity_mismatch")
    if any(
        value == "__invalid__" or value != note_id
        for value in _web_v3_layer_identities(card)
    ):
        raise ValueError("note_identity_mismatch")
    if card.get("type") not in ("normal", "video"):
        return None
    title_value = card.get("title", "")
    if title_value is None:
        title_value = ""
    if not isinstance(title_value, str):
        return None
    if "desc" not in card or not isinstance(card.get("desc"), str):
        return None
    title = _clean_text(title_value, 300)
    body = _clean_text(card.get("desc"))
    if not title and not body:
        return None
    user = card.get("user")
    if user is not None and not isinstance(user, dict):
        return None
    author_id, author_display = normalize_author(user)
    published_at = None
    for key in ("time", "last_update_time"):
        if card.get(key) is not None:
            published_at = normalize_timestamp(card.get(key))
            if published_at:
                break
    raw_interactions = card.get("interact_info")
    if raw_interactions is None:
        raw_interactions = {}
    if not isinstance(raw_interactions, dict):
        return None
    interactions = {
        key: _web_v3_count(raw_interactions.get(key))
        for key in _INTERACTION_COUNT_KEYS
    }
    return {
        "note_id": card_id,
        "title": title,
        "body": body,
        "cover_text": "",
        "author_id": author_id,
        "author_display": author_display,
        "published_at": published_at,
        "interactions": interactions,
    }


def extract_web_v3_note_detail(payload, note_id: str) -> dict | None:
    """Parse only the verified Web V3 note-detail envelope and note card."""
    note_id = validate_note_id(note_id)
    if not isinstance(payload, dict) or "data" not in payload:
        return None
    if (
        not _web_v3_markers_ok(payload, require_marker=False)
        or _web_v3_error_present(payload.get("error"))
    ):
        return None
    envelope = payload.get("data")
    if (
        not _web_v3_envelope_ok(envelope)
        or _web_v3_error_present(envelope.get("error"))
    ):
        return None
    inner = envelope.get("data")
    if not isinstance(inner, dict):
        return None
    if (
        not _web_v3_markers_ok(inner, require_marker=False)
        or _web_v3_error_present(inner.get("error"))
    ):
        return None
    for layer in (payload, envelope, inner):
        if any(
            value == "__invalid__" or value != note_id
            for value in _web_v3_layer_identities(layer)
        ):
            raise ValueError("note_identity_mismatch")
    items = inner.get("items")
    if not isinstance(items, list):
        return None
    selected = None
    for item in items:
        if not isinstance(item, dict):
            return None
        if item.get("model_type") != "note":
            continue
        if any(
            value == "__invalid__" or value != note_id
            for value in _web_v3_item_identities(item)
        ):
            raise ValueError("note_identity_mismatch")
        note = _web_v3_note_card(item.get("note_card"), note_id)
        if note is None:
            return None
        if selected is None:
            selected = note
    return selected


def minimal_comment_mapping(mapping, *, note_id: str) -> dict | None:
    """Keep only the whitelisted comment fields needed for records/caching."""
    normalized = normalize_comment_mapping(
        mapping, note_id=note_id, note_author_id=None
    )
    if normalized is None:
        return None
    return {
        "comment_id": normalized["comment_id"],
        "content": normalized["text"],
        "user_id": normalized["author_id"],
        "nickname": normalized["author_display"],
        "published_at": normalized["published_at"],
    }


_COMMENT_LIST_KEYS = (
    "comments",
    "comment_list",
    "commentList",
    "comment_data",
    "commentData",
)


def comment_items_from_payload(payload) -> list:
    """Return one explicit supported comment list from the response ``data``."""
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError("comment_envelope_invalid")
    data = payload.get("data")
    if isinstance(data, list):
        return list(data)
    if not isinstance(data, dict):
        raise ValueError("comment_envelope_invalid")
    present = [key for key in _COMMENT_LIST_KEYS if key in data]
    if len(present) != 1:
        raise ValueError("comment_container_invalid")
    items = data.get(present[0])
    if not isinstance(items, list):
        raise ValueError("comment_container_invalid")
    return list(items)


def extract_comments_from_payload(payload) -> list:
    """Collect comment-shaped objects from one verified comment container."""
    try:
        items = comment_items_from_payload(payload)
    except ValueError:
        return []
    found: list = []
    seen: set[str] = set()

    def looks_like_comment(item) -> bool:
        if not isinstance(item, dict):
            return False
        return any(
            isinstance(item.get(key), str) and item.get(key).strip()
            for key in ("content", "text", "note", "comment", "body")
        )

    for item in items:
        if looks_like_comment(item):
            raw_id = None
            for key in ("comment_id", "commentId", "id", "cid"):
                candidate = item.get(key)
                if isinstance(candidate, (str, int)) and str(candidate).strip():
                    raw_id = str(candidate).strip()
                    break
            fingerprint = raw_id or hashlib.sha1(
                json.dumps(item, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            if fingerprint not in seen:
                seen.add(fingerprint)
                found.append(item)
    return found


def detect_page_block(text: str) -> str | None:
    folded = (text or "").casefold()
    if any(
        marker in folded
        for marker in (
            "登录后查看",
            "请先登录",
            "请登录",
            "扫码登录",
            "手机号登录",
            "login_required",
            "not_logged_in",
        )
    ):
        return "login_required"
    if any(
        marker in folded
        for marker in (
            "验证码",
            "安全验证",
            "滑块验证",
            "拖动滑块",
            "人机验证",
            "captcha",
            "verify_required",
        )
    ):
        return "captcha_required"
    if any(
        marker in folded
        for marker in (
            "访问受限",
            "当前页面无法访问",
            "请求过于频繁",
            "风控拦截",
            "risk_control",
            "restricted_page",
        )
    ):
        return "restricted_page"
    return None


def detect_note_unavailable(text: str) -> str | None:
    folded = (text or "").casefold()
    if any(
        marker in folded
        for marker in (
            "笔记不存在",
            "内容已删除",
            "该笔记不存在",
            "内容已失效",
            "笔记已删除",
            "note_deleted",
        )
    ):
        return "deleted"
    if any(
        marker in folded
        for marker in (
            "内容已过期",
            "需求已过期",
            "活动已结束",
            "expired_note",
        )
    ):
        return "expired"
    return None


class XiaohongshuAdapter(GenericAdapter):
    def to_signal(self, item: SourceItem) -> LeadSignal:
        signal = super().to_signal(item)
        return replace(signal, canonical_url=canonical_url(signal.canonical_url))


def canonical_url(url: str) -> str:
    """Drop query/fragment tracking; keep scheme, host and path."""
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return url.strip()
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, "", ""))
