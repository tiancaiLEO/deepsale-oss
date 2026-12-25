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
from urllib.parse import parse_qs, urlsplit, urlunsplit

from ..drivers.base import SourceItem
from ..models import LeadSignal
from . import GenericAdapter

PLATFORM = "xiaohongshu"
OFFICIAL_HOSTS = frozenset({"www.xiaohongshu.com", "xiaohongshu.com"})
_NOTE_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_AUTHOR_BAD = re.compile(r"[|\x00-\x1f\x7f]+")
_XHS_TZ = timezone(timedelta(hours=8))
_XSEC_TOKEN_RE = re.compile(r"^[A-Za-z0-9_=-]{1,512}$")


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


def valid_xsec_token(value) -> str | None:
    """Return a safe search-result xsec token, or None when invalid."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 512:
        return None
    if any(ord(character) < 32 or ord(character) == 127 for character in text):
        return None
    if _XSEC_TOKEN_RE.fullmatch(text) is None:
        return None
    return text


def note_deliverable_url(note_id: str, xsec_token=None) -> str:
    """Build the openable note URL in the historical working format.

    A bare /explore/<id> link redirects to Xiaohongshu's unavailable page for
    search-sourced notes. Search results carry an xsec_token that must be kept
    with xsec_source=pc_search for manual review.
    """
    base = canonical_note_url(note_id)
    xsec = valid_xsec_token(xsec_token)
    if xsec is None:
        return base
    return "%s?xsec_token=%s&xsec_source=pc_search" % (base, xsec)


def _note_token_from_url(value) -> tuple[str | None, str | bool | None]:
    """Parse a note URL and return (note_id, token or invalid marker)."""
    if not isinstance(value, str):
        return None, False
    text = value.strip()
    if (
        not text
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in text)
        or "\\" in text
    ):
        return None, False
    try:
        parts = urlsplit(text)
    except ValueError:
        return None, True
    if parts.scheme.casefold() != "https":
        return None, False
    if (parts.hostname or "").casefold() not in OFFICIAL_HOSTS:
        return None, False
    if parts.username is not None or parts.password is not None or parts.port is not None:
        return None, False
    path_id, _shaped = _note_path_segment(parts.path)
    if path_id is None:
        return None, False
    values = parse_qs(parts.query, keep_blank_values=True).get("xsec_token")
    if values is None:
        return path_id, None
    if len(values) != 1:
        return path_id, "__invalid__"
    xsec = valid_xsec_token(values[0])
    if xsec is None:
        return path_id, "__invalid__"
    return path_id, xsec


def safe_note_source_url(note_id: str, raw_url=None) -> str:
    """Return a deliverable URL only for the same official note identity.

    Foreign hosts, other note ids and malformed tokens fail closed to the clean
    canonical URL so no foreign token can be exposed or stored.
    """
    expected = validate_note_id(note_id)
    raw = raw_url.strip() if isinstance(raw_url, str) else ""
    if not raw:
        return canonical_note_url(expected)
    path_id, xsec = _note_token_from_url(raw)
    if path_id != expected or not isinstance(xsec, str) or xsec == "__invalid__":
        return canonical_note_url(expected)
    if xsec is None:
        return canonical_note_url(expected)
    return note_deliverable_url(expected, xsec)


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


def canonical_post_extended(
    title: str, body: str, cover_text: str = "", *, list_time: str = ""
) -> dict:
    extended = {
        "title": _clean_text(title, 300),
        "body": _clean_text(body),
        "cover_text": _clean_text(cover_text, 500),
    }
    cleaned_list_time = _clean_text(list_time, 80)
    if cleaned_list_time:
        extended["list_time"] = (
            normalize_timestamp(cleaned_list_time) or cleaned_list_time
        )
    return extended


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
    source_url=None,
) -> dict:
    note_id = validate_note_id(note.get("note_id"))
    deliverable_url = safe_note_source_url(note_id, source_url)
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
    extended = canonical_post_extended(
        title, body, cover_text, list_time=note.get("list_time") or ""
    )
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
            "source_url": deliverable_url,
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
    source_url=None,
) -> list[dict]:
    note_id = validate_note_id(note_id)
    deliverable_url = safe_note_source_url(note_id, source_url)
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
                    "source_url": deliverable_url,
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


def normalize_note_mapping(
    mapping, *, fallback_id: str | None = None, allow_empty_text: bool = False
) -> dict | None:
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
    if not allow_empty_text and not title and not body:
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


SEARCH_IDENTITY_VERSION = 2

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
_ENTITY_ID_FIELDS = frozenset({
    "user_id", "author_id", "product_id", "shop_id", "seller_id",
    "goods_id", "item_id", "comment_id", "reply_id", "parent_comment_id",
    "ad_id", "live_id", "cid", "uid",
})
_ENTITY_OBJECT_KEYS = frozenset({
    "user", "users", "author", "authors", "user_info", "author_info",
    "product", "products", "product_info", "goods", "shop", "shops",
    "shop_info", "seller", "seller_info", "related_product",
    "related_goods", "comment", "comments", "reply", "replies",
    "parent_comment",
})
_NOTE_LINK_KEYS = (
    "url", "share_url", "shareUrl", "share_link", "shareLink", "link",
    "href", "canonical_url", "note_url", "noteUrl",
)
_LINK_NOTE_ID = re.compile(r"^[A-Za-z0-9_-]{24}$")


def _layer_has_non_note_marker(mapping) -> bool:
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
        if key in mapping:
            value = mapping.get(key)
            if value is not None and not (
                isinstance(value, str) and not value.strip()
            ):
                return True
    return False


def _note_layers(item: dict) -> list[dict]:
    layers: list[dict] = [item]
    for key in ("note", "note_card"):
        value = item.get(key)
        if isinstance(value, dict):
            layers.append(value)
            if key == "note" and isinstance(value.get("note_card"), dict):
                layers.append(value["note_card"])
    return layers


def _note_path_segment(path: str):
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path.startswith("//")
        or "\\" in path
        or any(ord(ch) < 32 for ch in path)
    ):
        return None, False
    parts = path.split("/")
    if (
        len(parts) != 3
        or parts[0] != ""
        or parts[1] not in ("explore", "search_result")
    ):
        return None, False
    raw_id = parts[2]
    if not _LINK_NOTE_ID.fullmatch(raw_id):
        return None, True
    return raw_id, True


def _parse_note_link(value):
    """Return (safe 24-char note id or None, unsafe note-shaped link flag)."""
    if not isinstance(value, str):
        return None, False
    text = value.strip()
    if (
        not text
        or any(ord(ch) < 32 for ch in text)
        or "\\" in text
    ):
        return None, False
    try:
        parts = urlsplit(text)
    except ValueError:
        return None, True
    if text.startswith("//"):
        _path_id, shaped = _note_path_segment(parts.path)
        return None, shaped
    if not parts.scheme and not parts.netloc:
        if not parts.path.startswith("/"):
            segments = parts.path.split("/")
            return (
                None,
                len(segments) == 2
                and segments[0] in ("explore", "search_result"),
            )
        path_id, shaped = _note_path_segment(parts.path)
        return path_id, shaped and path_id is None
    path_id, shaped = _note_path_segment(parts.path)
    if parts.scheme.casefold() != "https":
        return None, shaped
    try:
        port = parts.port
    except ValueError:
        return None, shaped
    if (
        parts.username is not None
        or parts.password is not None
        or port is not None
    ):
        return None, shaped
    host = (parts.hostname or "").casefold()
    if host not in ("www.xiaohongshu.com", "xiaohongshu.com"):
        return None, shaped
    if path_id is None:
        return None, shaped
    return path_id, False


def _link_note_ids(layers: list[dict]):
    found: list[str] = []
    unsafe = False
    for layer in layers:
        for key in _NOTE_LINK_KEYS:
            if key not in layer or layer.get(key) is None:
                continue
            note_id, bad = _parse_note_link(layer.get(key))
            if note_id is not None:
                found.append(note_id)
            elif bad:
                unsafe = True
    return found, unsafe


def _canonical_identifier(key) -> str:
    if not isinstance(key, str):
        return ""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key)
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").casefold()
    if text in _ENTITY_ID_FIELDS:
        return text
    if text.endswith("id") and len(text) > 2:
        candidate = text[:-2] + "_id"
        if candidate in _ENTITY_ID_FIELDS:
            return candidate
    return text


def _collect_entity_ids(node, values: set[str], *, include_id: bool, descend: bool) -> None:
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        canonical = _canonical_identifier(key)
        if canonical not in _ENTITY_ID_FIELDS and not (
            include_id and canonical == "id"
        ):
            continue
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (str, int)):
            text = str(value).strip()
            if text:
                values.add(text)
    if not descend:
        return
    for key, value in node.items():
        if (
            _canonical_identifier(key) in _ENTITY_OBJECT_KEYS
            and isinstance(value, dict)
        ):
            _collect_entity_ids(
                value, values, include_id=True, descend=False
            )


def _non_note_identity_ids(layers: list[dict]) -> set[str]:
    values: set[str] = set()
    for layer in layers:
        _collect_entity_ids(
            layer, values, include_id=False, descend=True
        )
    return values


def _first_layer_text(layers: list[dict], keys) -> str:
    for key in keys:
        for layer in layers:
            value = layer.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _first_layer_value(layers: list[dict], keys):
    for key in keys:
        for layer in layers:
            if key in layer and layer.get(key) is not None:
                return key, layer.get(key)
    return None, None


def _layer_explicit_note_type(layer) -> bool:
    if not isinstance(layer, dict):
        return False
    if "model_type" in layer:
        return True
    for key in _TARGET_TYPE_KEYS:
        if key == "model_type" or key not in layer:
            continue
        value = layer.get(key)
        if (
            isinstance(value, str)
            and value.strip().casefold() in _NOTE_TARGET_KINDS
        ):
            return True
    return False


def _normalize_search_note(layers: list[dict], note_id: str) -> dict | None:
    merged: dict = {"note_id": note_id}
    title = _first_layer_text(
        layers, ("title", "display_title", "displayTitle", "note_title", "name")
    )
    body = _first_layer_text(
        layers, ("desc", "content", "body", "text", "description", "note_content")
    )
    cover = _first_layer_text(
        layers, ("cover_text", "coverText", "ocr_text", "ocrText")
    )
    if title:
        merged["title"] = title
    if body:
        merged["body"] = body
    if cover:
        merged["cover_text"] = cover
    _key, author_value = _first_layer_value(
        layers,
        ("user", "author", "user_info", "author_info", "userInfo", "authorInfo"),
    )
    if _key is not None:
        merged["user"] = author_value
    time_key, time_value = _first_layer_value(
        layers,
        (
            "published_at", "publish_time", "publishTime", "time",
            "create_time", "createTime", "last_update_time",
            "lastUpdateTime", "timestamp", "date",
        ),
    )
    if time_key is not None:
        merged[time_key] = time_value
    for key in ("comments", "comment_list", "commentList", "comment_data", "commentData"):
        for layer in layers:
            value = layer.get(key)
            if isinstance(value, list):
                merged["comments"] = value
                break
        if "comments" in merged:
            break
    normalized = normalize_note_mapping(
        merged, fallback_id=note_id, allow_empty_text=True
    )
    if normalized is not None:
        normalized["note_type"] = _normalize_search_note_type(layers)
    return normalized


def _normalize_search_note_type(layers: list[dict]) -> str:
    """Read an explicit note type: video vs image/text (normal)."""
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        for key in ("type", "note_type"):
            value = layer.get(key)
            if not isinstance(value, str):
                continue
            folded = value.strip().casefold()
            if folded == "video":
                return "video"
            if folded in ("normal", "image"):
                return "normal"
            continue
    return ""


def _evaluate_search_item(candidate) -> dict:
    if not isinstance(candidate, dict):
        return {"status": "conflict"}
    layers = _note_layers(candidate)
    if any(_layer_has_non_note_marker(layer) for layer in layers):
        return {"status": "conflict"}
    explicit_ids: list[str] = []
    nested_ids: list[str] = []
    for layer in layers:
        for key in _NOTE_ID_KEYS:
            if key not in layer:
                continue
            value = layer.get(key)
            if value is None:
                continue
            if isinstance(value, str) and value.strip():
                try:
                    explicit_ids.append(validate_note_id(value))
                except ValueError:
                    return {"status": "conflict"}
            else:
                return {"status": "conflict"}
    for layer in layers[1:]:
        if "id" not in layer:
            continue
        value = layer.get("id")
        if value is None:
            continue
        if isinstance(value, str) and value.strip():
            try:
                nested_ids.append(validate_note_id(value))
            except ValueError:
                return {"status": "conflict"}
        else:
            return {"status": "conflict"}
    root_id = None
    if "id" in candidate and candidate.get("id") is not None:
        value = candidate.get("id")
        if isinstance(value, str) and value.strip():
            try:
                root_id = validate_note_id(value)
            except ValueError:
                return {"status": "conflict"}
        else:
            return {"status": "conflict"}
    root_explicit_type = _layer_explicit_note_type(candidate)
    nested_note_text = any(
        isinstance(layer.get(key), str) and layer.get(key).strip()
        for layer in layers[1:]
        for key in (
            "title", "display_title", "displayTitle", "note_title", "desc",
            "content", "body", "text", "description", "note_content",
        )
    )
    link_ids, bad_link = _link_note_ids(layers)
    if bad_link:
        return {"status": "conflict"}
    positive_ids = [*explicit_ids, *nested_ids, *link_ids]
    if (root_explicit_type or nested_note_text) and root_id is not None:
        positive_ids.append(root_id)
    unique_ids = set(positive_ids)
    if len(unique_ids) > 1:
        return {"status": "conflict"}
    non_note_ids = _non_note_identity_ids(layers)
    if unique_ids:
        note_id = next(iter(unique_ids))
        if root_id is not None and root_id != note_id:
            return {"status": "conflict"}
        if note_id in non_note_ids:
            return {"status": "conflict"}
        note = _normalize_search_note(layers, note_id)
        if note is None:
            return {"status": "conflict"}
        return {"status": "positive", "note_id": note_id, "note": note}
    if root_id is None:
        return {"status": "conflict"}
    if root_id in non_note_ids:
        return {"status": "conflict"}
    note = _normalize_search_note(layers, root_id)
    if note is None:
        return {"status": "conflict"}
    return {"status": "pending", "note_id": root_id, "note": note}


def _merge_group_note(group: list[dict]) -> dict:
    ordered = sorted(
        (entry for entry in group if entry["status"] == "positive"),
        key=lambda entry: entry["index"],
    )
    note_id = group[0]["note_id"]
    merged = {
        "note_id": note_id,
        "title": "",
        "body": "",
        "cover_text": "",
        "author_id": "",
        "author_display": "",
        "published_at": None,
        "comments": [],
        "note_type": "",
    }
    for entry in ordered:
        note = entry.get("note") or {}
        for field in ("title", "body", "cover_text", "author_id", "author_display"):
            value = note.get(field)
            if not merged[field] and isinstance(value, str) and value:
                merged[field] = value
        if merged["published_at"] is None and note.get("published_at"):
            merged["published_at"] = note["published_at"]
        if not merged["comments"] and isinstance(note.get("comments"), list):
            if note["comments"]:
                merged["comments"] = note["comments"]
        if not merged["note_type"] and isinstance(note.get("note_type"), str):
            if note["note_type"]:
                merged["note_type"] = note["note_type"]
    return merged


_SEARCH_RESULT_LIST_KEYS = ("items", "notes", "list", "results", "note_list")


def search_items_from_payload(payload):
    """Validate known bounded search envelopes and return (items, error)."""
    if not isinstance(payload, dict) or "data" not in payload:
        return None, "search_unparseable"
    data = payload.get("data")
    if isinstance(data, list):
        return data, None
    if not isinstance(data, dict):
        return None, "search_unparseable"
    direct_keys = [key for key in _SEARCH_RESULT_LIST_KEYS if key in data]
    if len(direct_keys) > 1:
        return None, "search_unparseable"
    nested_items = None
    if "data" in data:
        inner = data.get("data")
        if isinstance(inner, list):
            nested_items = inner
        elif isinstance(inner, dict):
            inner_keys = [
                key for key in _SEARCH_RESULT_LIST_KEYS if key in inner
            ]
            if len(inner_keys) != 1:
                return None, "search_unparseable"
            value = inner[inner_keys[0]]
            if not isinstance(value, list):
                return None, "search_unparseable"
            nested_items = value
        else:
            return None, "search_unparseable"
    direct_items = None
    if direct_keys:
        value = data[direct_keys[0]]
        if not isinstance(value, list):
            return None, "search_unparseable"
        direct_items = value
    if direct_items is not None and nested_items is not None:
        return None, "search_unparseable"
    if direct_items is not None:
        return direct_items, None
    if nested_items is not None:
        return nested_items, None
    return None, "search_unparseable"


def extract_notes_from_items_with_stats(items) -> tuple[list[dict], dict]:
    if not isinstance(items, list):
        return [], {
            "raw_items": 0,
            "confirmed": 0,
            "conflict_or_non_note": 0,
            "pending": 0,
            "duplicates": 0,
        }
    decisions = []
    for index, candidate in enumerate(items):
        decision = _evaluate_search_item(candidate)
        decision["index"] = index
        decisions.append(decision)
    groups: dict[str, list[dict]] = {}
    for decision in decisions:
        if decision["status"] in ("positive", "pending") and decision.get("note_id"):
            groups.setdefault(decision["note_id"], []).append(decision)
    confirmed_ids = {
        note_id
        for note_id, group in groups.items()
        if any(entry["status"] == "positive" for entry in group)
    }
    notes: list[dict] = []
    conflict_count = 0
    pending_count = 0
    duplicate_count = 0
    for decision in decisions:
        status = decision["status"]
        if status == "conflict":
            conflict_count += 1
            continue
        note_id = decision["note_id"]
        group = groups[note_id]
        first_index = group[0]["index"]
        if note_id in confirmed_ids:
            if decision["index"] == first_index:
                notes.append(_merge_group_note(group))
            else:
                duplicate_count += 1
        else:
            if decision["index"] == first_index:
                pending_count += 1
            else:
                duplicate_count += 1
    return notes, {
        "raw_items": len(items),
        "confirmed": len(notes),
        "conflict_or_non_note": conflict_count,
        "pending": pending_count,
        "duplicates": duplicate_count,
    }


def extract_notes_from_payload_with_stats(payload) -> tuple[list[dict], dict]:
    items, error = search_items_from_payload(payload)
    if error is not None or not isinstance(items, list):
        return extract_notes_from_items_with_stats(None)
    return extract_notes_from_items_with_stats(items)


def extract_notes_from_payload(payload) -> list[dict]:
    notes, _stats = extract_notes_from_payload_with_stats(payload)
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


def _app_v2_code_is(value, expected: int) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, int):
        return value == expected
    if isinstance(value, str):
        text = value.strip()
        return bool(text) and text.isdigit() and int(text) == expected
    return False


def _app_v2_note_type(layer) -> bool:
    if not isinstance(layer, dict):
        return False
    if "model_type" in layer:
        value = layer.get("model_type")
        return bool(
            isinstance(value, str)
            and value.strip().casefold() in _NOTE_TARGET_KINDS
        )
    for key in _TARGET_TYPE_KEYS:
        if key == "model_type" or key not in layer:
            continue
        value = layer.get(key)
        if (
            isinstance(value, str)
            and value.strip().casefold() in _NOTE_TARGET_KINDS
        ):
            return True
    return False


_APP_V2_NOTE_FIELDS = (
    "title",
    "display_title",
    "desc",
    "content",
    "body",
    "image_list",
    "images_list",
    "cover",
    "note_card",
)
_APP_V2_TEXT_KEYS = (
    "title",
    "display_title",
    "displayTitle",
    "note_title",
    "name",
    "desc",
    "content",
    "body",
    "text",
    "description",
    "note_content",
)
_APP_V2_IMAGE_KEYS = ("image_list", "images_list", "images", "cover")
_DIAG_WHITELIST_KEYS = (
    "code",
    "data",
    "msg",
    "message",
    "success",
    "ok",
    "error",
)


def _diag_type_name(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, list):
        return "list"
    if isinstance(value, str):
        return "str"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    return "other"


def _diag_node_keys(node) -> dict:
    if not isinstance(node, dict):
        return {"count": 0, "types": {}}
    return {
        "count": len(node),
        "types": {
            key: _diag_type_name(node.get(key))
            for key in _DIAG_WHITELIST_KEYS
            if key in node
        },
    }


def _diag_inner_len(value):
    if isinstance(value, (list, dict, str)):
        return len(value)
    return None


def _diag_candidate_flags(candidate) -> dict:
    if not isinstance(candidate, dict):
        return {
            "candidate_has_id": False,
            "candidate_has_note_id": False,
            "candidate_has_type": False,
            "candidate_has_text": False,
            "candidate_has_images": False,
        }
    has_text = any(
        isinstance(candidate.get(key), str) and candidate.get(key).strip()
        for key in _APP_V2_TEXT_KEYS
    )
    has_images = any(
        key in candidate
        and candidate.get(key) not in (None, "", [], {})
        for key in _APP_V2_IMAGE_KEYS
    )
    return {
        "candidate_has_id": "id" in candidate
        and candidate.get("id") is not None,
        "candidate_has_note_id": any(
            key in candidate and candidate.get(key) is not None
            for key in _NOTE_ID_KEYS
        ),
        "candidate_has_type": any(
            key in candidate and candidate.get(key) is not None
            for key in _TARGET_TYPE_KEYS
        ),
        "candidate_has_text": has_text,
        "candidate_has_images": has_images,
    }


def _new_app_v2_diag(payload) -> dict:
    return {
        "reject_step": "ok",
        "root_keys": _diag_node_keys(payload),
        "data_keys": {"count": 0, "types": {}},
        "inner_type": None,
        "inner_len": None,
        "candidate_has_id": False,
        "candidate_has_note_id": False,
        "candidate_has_type": False,
        "candidate_has_text": False,
        "candidate_has_images": False,
    }


def _app_v2_layer_has_note_field(layer) -> bool:
    if not isinstance(layer, dict):
        return False
    return any(key in layer for key in _APP_V2_NOTE_FIELDS)


def _app_v2_layer_allows_id(layer_index: int, layer) -> bool:
    if layer_index > 0:
        return True
    if _app_v2_note_type(layer):
        return True
    return (
        not _layer_has_non_note_marker(layer)
        and _app_v2_layer_has_note_field(layer)
    )


def _app_v2_declared_identities(identity_nodes: list[dict], layers: list[dict]):
    declared: list[str] = []
    invalid = False

    def add_declared(value) -> None:
        nonlocal invalid
        if isinstance(value, str) and value.strip():
            try:
                declared.append(validate_note_id(value))
            except ValueError:
                invalid = True
        else:
            invalid = True

    for node in identity_nodes:
        if not isinstance(node, dict):
            continue
        for key in _NOTE_ID_KEYS:
            if key in node:
                add_declared(node.get(key))
        if node in layers:
            layer_index = layers.index(node)
            if _app_v2_layer_allows_id(layer_index, node) and "id" in node:
                add_declared(node.get("id"))
    return declared, invalid


def _app_v2_clean_element_match(element, target_id: str):
    """Return (clean_match, conflict) for one multi-element candidate."""
    if not isinstance(element, dict):
        return False, True
    if _web_v3_error_present(element.get("error")):
        return False, True
    layers = _note_layers(element)
    if any(_layer_has_non_note_marker(layer) for layer in layers):
        return False, True
    declared, invalid = _app_v2_declared_identities(layers, layers)
    if invalid:
        return False, True
    if not declared:
        return False, False
    if any(value != target_id for value in declared):
        return False, True
    return True, False


def inspect_app_v2_note_detail(payload, note_id: str) -> tuple[dict | None, dict]:
    """Parse an App V2 detail envelope and return (note, redacted_diag).

    ``redacted_diag`` carries only fixed structural metadata; it never includes
    response text, identifiers, URLs, titles, bodies or credentials.
    """
    target_id = validate_note_id(note_id)
    diag = _new_app_v2_diag(payload)
    if not isinstance(payload, dict):
        diag["reject_step"] = "root_not_dict"
        return None, diag
    if _web_v3_error_present(payload.get("error")):
        diag["reject_step"] = "root_error"
        return None, diag
    if "success" in payload and payload.get("success") is not True:
        diag["reject_step"] = "root_code"
        return None, diag
    if "ok" in payload and payload.get("ok") is not True:
        diag["reject_step"] = "root_code"
        return None, diag
    if not _app_v2_code_is(payload.get("code"), 200):
        diag["reject_step"] = "root_code"
        return None, diag
    data = payload.get("data")
    diag["data_keys"] = _diag_node_keys(data)
    if not isinstance(data, dict):
        diag["reject_step"] = "data_not_dict"
        return None, diag
    if _web_v3_error_present(data.get("error")):
        diag["reject_step"] = "data_error"
        return None, diag
    if "success" in data and data.get("success") is not True:
        diag["reject_step"] = "data_code"
        return None, diag
    if "ok" in data and data.get("ok") is not True:
        diag["reject_step"] = "data_code"
        return None, diag
    if not _app_v2_code_is(data.get("code"), 0):
        diag["reject_step"] = "data_code"
        return None, diag
    candidate = None
    if "data" in data:
        inner = data.get("data")
        diag["inner_type"] = _diag_type_name(inner)
        diag["inner_len"] = _diag_inner_len(inner)
        if isinstance(inner, list):
            if len(inner) == 0:
                diag["reject_step"] = "inner_empty_list"
                return None, diag
            if len(inner) > 1:
                matches = []
                conflict = False
                for element in inner:
                    clean, bad = _app_v2_clean_element_match(
                        element, target_id
                    )
                    if bad:
                        conflict = True
                        break
                    if clean:
                        matches.append(element)
                if conflict or len(matches) != 1:
                    diag["reject_step"] = "inner_multi_list"
                    return None, diag
                candidate = matches[0]
            else:
                if not isinstance(inner[0], dict):
                    diag["reject_step"] = "inner_not_dict"
                    return None, diag
                candidate = inner[0]
        elif isinstance(inner, dict):
            candidate = inner
        elif inner is None:
            if (
                _app_v2_code_is(data.get("code"), 0)
                and data.get("success") is True
            ):
                diag["reject_step"] = "inner_empty_list"
                return None, diag
            diag["reject_step"] = "inner_not_dict"
            return None, diag
        else:
            diag["reject_step"] = "inner_not_dict"
            return None, diag
    else:
        candidate = data
    if not isinstance(candidate, dict):
        diag["reject_step"] = "inner_not_dict"
        return None, diag
    diag.update(_diag_candidate_flags(candidate))
    if _web_v3_error_present(candidate.get("error")):
        diag["reject_step"] = "candidate_error"
        return None, diag
    layers = _note_layers(candidate)
    if any(_layer_has_non_note_marker(layer) for layer in layers):
        diag["reject_step"] = "candidate_error"
        return None, diag
    identity_nodes = [payload, data]
    for layer in layers:
        if layer not in identity_nodes:
            identity_nodes.append(layer)
    declared, invalid = _app_v2_declared_identities(
        identity_nodes, layers
    )
    if invalid or any(value != target_id for value in declared):
        raise ValueError("note_identity_mismatch")
    if not declared:
        diag["reject_step"] = "identity_missing"
        return None, diag
    title = _first_layer_text(
        layers, ("title", "display_title", "displayTitle", "note_title", "name")
    )
    body = _first_layer_text(
        layers, ("desc", "content", "body", "text", "description", "note_content")
    )
    if not title and not body:
        diag["reject_step"] = "empty_text"
        return None, diag
    title = _clean_text(title, 300)
    body = _clean_text(body)
    cover_text = _first_layer_text(
        layers, ("cover_text", "coverText", "ocr_text", "ocrText")
    )
    _author_key, author_value = _first_layer_value(
        layers,
        ("user", "author", "user_info", "author_info", "userInfo", "authorInfo"),
    )
    if author_value is not None and not isinstance(author_value, dict):
        diag["reject_step"] = "candidate_error"
        return None, diag
    author_id, author_display = normalize_author(author_value)
    published_at = None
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
        _time_key, time_value = _first_layer_value(layers, (key,))
        if time_value is not None:
            published_at = normalize_timestamp(time_value)
            if published_at:
                break
    raw_interactions = None
    for layer in layers:
        for key in ("interact_info", "interactions"):
            if key in layer and layer.get(key) is not None:
                raw_interactions = layer.get(key)
                break
        if raw_interactions is not None:
            break
    if raw_interactions is not None and not isinstance(raw_interactions, dict):
        diag["reject_step"] = "candidate_error"
        return None, diag
    raw_interactions = raw_interactions if isinstance(raw_interactions, dict) else {}
    interactions = {
        key: _web_v3_count(raw_interactions.get(key))
        for key in _INTERACTION_COUNT_KEYS
    }
    diag["reject_step"] = "ok"
    return {
        "note_id": target_id,
        "title": title,
        "body": body,
        "cover_text": cover_text,
        "author_id": author_id,
        "author_display": author_display,
        "published_at": published_at,
        "interactions": interactions,
    }, diag


def extract_app_v2_note_detail(payload, note_id: str) -> dict | None:
    """Parse the verified App V2 image-note-detail envelope.

    The real response has ``root.code == 200`` and
    ``data: {code: 0, success: true, data: [note]}``. A single dict in
    ``data.data`` and a direct note dict in ``data`` (without nested ``data``)
    are also accepted. Identity must be explicitly declared and match exactly;
    an ID-less dict is never accepted.
    """
    note, _diag = inspect_app_v2_note_detail(payload, note_id)
    return note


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
    """Return one explicit supported comment list from single or nested data."""
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError("comment_envelope_invalid")
    data = payload.get("data")
    if isinstance(data, list):
        return list(data)
    if not isinstance(data, dict):
        raise ValueError("comment_envelope_invalid")
    present = [key for key in _COMMENT_LIST_KEYS if key in data]
    nested = data.get("data")
    if present:
        if len(present) != 1:
            raise ValueError("comment_container_invalid")
        if isinstance(nested, list) or (
            isinstance(nested, dict)
            and any(key in nested for key in _COMMENT_LIST_KEYS)
        ):
            raise ValueError("comment_container_invalid")
        items = data.get(present[0])
        if not isinstance(items, list):
            raise ValueError("comment_container_invalid")
        return list(items)
    if isinstance(nested, list):
        return list(nested)
    if isinstance(nested, dict):
        nested_present = [
            key for key in _COMMENT_LIST_KEYS if key in nested
        ]
        if len(nested_present) != 1:
            raise ValueError("comment_container_invalid")
        items = nested.get(nested_present[0])
        if not isinstance(items, list):
            raise ValueError("comment_container_invalid")
        return list(items)
    raise ValueError("comment_container_invalid")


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
        cleaned = canonical_url(signal.canonical_url)
        note_id = None
        try:
            parts = urlsplit(cleaned)
            note_id, _shaped = _note_path_segment(parts.path)
        except ValueError:
            note_id = None
        source_url = (
            safe_note_source_url(note_id, item.source_url)
            if note_id is not None
            else (item.source_url.strip() or cleaned)
        )
        return replace(
            signal, canonical_url=cleaned, source_url=source_url
        )


def canonical_url(url: str) -> str:
    """Drop query/fragment tracking; keep scheme, host and path."""
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return url.strip()
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, "", ""))
