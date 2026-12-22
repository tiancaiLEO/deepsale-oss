"""Shared synthetic fakes for Phase 2B source, judge and paid-line tests.

All fixtures are synthetic (no real accounts, posts, URLs with tokens, keys or
network calls). They emulate the documented BSK 0.6.0 CLI output contract and
the OpenAI-compatible / TikHub App V2 search+comments and Web V3 detail
response shapes.
"""

from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

NOTE_A = "a" * 24
NOTE_B = "b" * 24
NOTE_C = "c" * 24
COMMENT_A = "d" * 24
COMMENT_B = "e" * 24
COMMENT_C = "f" * 24
AUTHOR_A = "g" * 24
AUTHOR_B = "h" * 24
TOKEN_MARK = "SECRET_QUERY_MARKER"


def recent_date(days: int = 1) -> str:
    return (datetime.now().astimezone() - timedelta(days=days)).strftime("%Y-%m-%d")


def recent_epoch_ms(days: int = 1) -> int:
    return int((time.time() - days * 86400) * 1000)


class FakeBsk:
    """Scriptable fake for the documented bsk 0.6.0 read-only surface."""

    def __init__(
        self,
        *,
        browser: str = "b-1",
        scope: str = "scope-1",
        note_id: str = NOTE_A,
        title: str = "设计需求",
        body: str = "想找靠谱团队做方案，预算充足，欢迎推荐。",
        date: str | None = None,
        author_id: str = AUTHOR_A,
        comment_author_id: str = AUTHOR_B,
        comments: list | None = None,
        session_exists: bool = False,
        search_links: list | None = None,
        token: str = TOKEN_MARK,
        browsers: list | None = None,
        ws_port: int | None = 9222,
        page_url_override: str | None = None,
        click_used_ref_override: str | None = None,
        navigate_reached: bool | None = True,
        navigate_final_url_override: str | None = None,
        navigate_observation_changed: bool = False,
        vom_key: str = "vom",
        detail_author_ids: list | None = None,
        fail_env_on: dict | None = None,
        human_on: dict | None = None,
        abort_on: dict | None = None,
        delay_on: dict | None = None,
        sync_missing_json: dict | None = None,
        open_search_links: list | None = None,
        detail_sync_pending: int = 0,
        detail_read_pending: int = 0,
        detail_sync_human_marker: str | None = None,
        detail_sync_url_override: str | None = None,
        notes: dict | None = None,
        ref_notes: dict | None = None,
        ref_hrefs: dict | None = None,
        search_card_items: list | None = None,
    ) -> None:
        self.browser = browser
        self.scope = scope
        self.note_id = note_id
        self.title = title
        self.body = body
        self.date = date if date is not None else recent_date()
        self.author_id = author_id
        self.comment_author_id = comment_author_id
        self.comments = (
            list(comments)
            if comments is not None
            else [
                {
                    "id": "comment-" + COMMENT_A,
                    "content": "同求推荐，预算充足",
                    "date": self.date,
                    "author_href": "/user/profile/%s?%s=1" % (self.comment_author_id, token),
                }
            ]
        )
        self.session_exists = session_exists
        self.search_links = (
            list(search_links)
            if search_links is not None
            else [("@e315", "设计需求"), ("@e316", "用户主页")]
        )
        self.token = token
        self.browsers = (
            list(browsers)
            if browsers is not None
            else [
                {
                    "instance_id": browser,
                    "version_skew": False,
                    "unresponsive": False,
                }
            ]
        )
        self.ws_port = ws_port
        self.page_url_override = page_url_override
        self.click_used_ref_override = click_used_ref_override
        self.navigate_reached = navigate_reached
        self.navigate_final_url_override = navigate_final_url_override
        self.navigate_observation_changed = bool(navigate_observation_changed)
        self._pending_observation_changed = (
            1 if self.navigate_observation_changed else 0
        )
        self.vom_key = vom_key
        self.detail_author_ids = detail_author_ids
        self.fail_env_on = dict(fail_env_on or {})
        self.human_on = dict(human_on or {})
        self.abort_on = dict(abort_on or {})
        self.delay_on = dict(delay_on or {})
        self.sync_missing_json = sync_missing_json
        self.open_search_links = (
            list(open_search_links) if open_search_links is not None else None
        )
        self.detail_sync_pending = int(detail_sync_pending or 0)
        self.detail_read_pending = int(detail_read_pending or 0)
        self.detail_sync_human_marker = detail_sync_human_marker
        self.detail_sync_url_override = detail_sync_url_override
        self.notes = dict(notes) if isinstance(notes, dict) else None
        self.ref_notes = dict(ref_notes) if isinstance(ref_notes, dict) else None
        self.ref_hrefs = dict(ref_hrefs) if isinstance(ref_hrefs, dict) else None
        self._search_card_items_supplied = search_card_items is not None
        self.search_card_items = (
            list(search_card_items) if search_card_items is not None else []
        )
        self._pending_detail_syncs = 0
        self._pending_detail_reads = 0
        self._fresh_after_close = False
        self.calls: list[dict] = []
        self.session_opened = False
        self.session_opened = bool(session_exists)
        self.context_id = "ctx-1"
        self._context_seq = 1
        self.session_id = "sess-1"
        self._session_seq = 1
        self.tab_id = 1
        self._tab_seq = 1
        self.captured_at = "2026-12-16T00:00:00+08:00"
        self._obs = 0
        self.observation_id = "obs-0"
        self.page_kind = None
        self.page_url = None
        self.last_search_url = None
        self.logged_in = True

    # -- helpers -------------------------------------------------------
    def _next_observation(self) -> str:
        self._obs += 1
        self.observation_id = "obs-%d" % self._obs
        return self.observation_id

    def search_url(self) -> str:
        return "https://www.xiaohongshu.com/search_result?keyword=test&source=web_search_result_notes"

    def detail_url(self, note_id: str | None = None) -> str:
        target = note_id or self.note_id
        return "https://www.xiaohongshu.com/explore/%s?%s=1" % (target, self.token)

    def search_vom_text(self) -> str:
        return self._vom_text_for(self.search_links)

    def _vom_text_for(self, links: list) -> str:
        lines = []
        for ref, label in links:
            lines.append('%s link "%s"' % (ref, label))
        return "\n".join(lines)

    def _href_for_ref(self, ref: str) -> str:
        if self.ref_hrefs and ref in self.ref_hrefs:
            return self.ref_hrefs[ref]
        if self.ref_notes and ref in self.ref_notes:
            return "/search_result/%s?%s=1" % (
                self.ref_notes[ref],
                self.token,
            )
        if ref == "@e316":
            return "/user/profile/%s?%s=1" % (AUTHOR_B, self.token)
        if ref == "@e317":
            return "/user/profile/%s?%s=1" % (AUTHOR_A, self.token)
        if ref == "@e318":
            return "https://evil.example/explore/%s" % self.note_id
        if ref == "@e319":
            return "/search_result/short?%s=1" % self.token
        return "/search_result/%s?%s=1" % (self.note_id, self.token)

    @staticmethod
    def _note_id_from_url(value) -> str | None:
        import re

        if not isinstance(value, str):
            return None
        match = re.search(r"/(?:explore|search_result)/([A-Za-z0-9_-]{24})", value)
        return match.group(1) if match else None

    def _current_note_entry(self) -> tuple[str, dict]:
        note_id = self._note_id_from_url(self.page_url) or self.note_id
        entry = (self.notes or {}).get(note_id)
        return note_id, entry if isinstance(entry, dict) else {}

    def _ok(self, payload: dict):
        return FakeCompleted(0, json.dumps(payload, ensure_ascii=False), "")

    def _read_payload(self, page_url: str, items: list) -> dict:
        return {
            "tab_id": self.tab_id,
            "page_url": page_url,
            "frame_url": page_url,
            "frame_id": "frame-1",
            "title": self.title,
            "captured_at": self.captured_at,
            "items": items,
            "truncated": False,
            "scope": "current_dom",
        }

    def __call__(self, argv, env, timeout, creationflags, cwd):
        command = argv[1]
        record = {
            "argv": list(argv[1:]),
            "env": dict(env),
            "timeout": timeout,
            "creationflags": creationflags,
            "cwd": str(cwd),
        }
        selector_value = None
        if command == "read" and "--selector" in argv:
            selector_index = argv.index("--selector")
            if selector_index + 1 < len(argv):
                selector_value = argv[selector_index + 1]
        transparent_empty_batch = (
            command == "read"
            and selector_value == "section.note-item"
            and not self._search_card_items_supplied
            and not self.search_card_items
        )
        if not transparent_empty_batch:
            self.calls.append(record)
        if command in self.delay_on:
            time.sleep(float(self.delay_on[command]))
        if command in self.abort_on:
            return FakeCompleted(1, "", "user_aborted")
        if command in self.human_on:
            return FakeCompleted(0, self.human_on[command], "")
        if command in self.fail_env_on:
            failure = self.fail_env_on[command]
            return FakeCompleted(1, "", str(failure))
        if command == "status":
            payload = {"browsers": self.browsers}
            if self.ws_port is not None:
                payload["ws_port"] = self.ws_port
            return self._ok(payload)
        if command == "sync":
            if not self.session_opened:
                if self.sync_missing_json is not None:
                    return self._ok(self.sync_missing_json)
                return FakeCompleted(1, "", "no active session for scope")
            if self.page_kind == "search":
                payload = {
                    "context_id": self.context_id,
                    "observation_id": self.observation_id,
                    "session_id": self.session_id,
                    "tab_id": self.tab_id,
                    "title": "搜索",
                    "url": self.page_url or "",
                }
                payload[self.vom_key] = {"text": self.search_vom_text()}
                return self._ok(payload)
            if self._pending_detail_syncs > 0:
                self._pending_detail_syncs -= 1
                payload = {
                    "context_id": self.context_id,
                    "observation_id": self.observation_id,
                    "session_id": self.session_id,
                    "tab_id": self.tab_id,
                    "title": "搜索",
                    "url": (
                        self.detail_sync_url_override
                        or self.last_search_url
                        or self.search_url()
                    ),
                    "text": "",
                }
                return self._ok(payload)
            payload = {
                "context_id": self.context_id,
                "observation_id": self.observation_id,
                "session_id": self.session_id,
                "tab_id": self.tab_id,
                "title": self.title,
                "url": self.page_url
                or self.detail_url(self._current_note_entry()[0]),
                "text": "",
            }
            if self.detail_sync_human_marker:
                payload["text"] = self.detail_sync_human_marker
            if self.sync_missing_json is not None:
                payload.update(self.sync_missing_json)
                payload["context_id"] = self.context_id
                payload["observation_id"] = self.observation_id
            return self._ok(payload)
        if command == "open":
            url = argv[2]
            if self._fresh_after_close:
                self._session_seq += 1
                self.session_id = "sess-%d" % self._session_seq
                self._tab_seq += 1
                self.tab_id = self._tab_seq
                self._context_seq += 1
                self.context_id = "ctx-%d" % self._context_seq
                self._fresh_after_close = False
            self.session_opened = True
            self._next_observation()
            self.page_url = url
            if "/explore/" in url:
                self.page_kind = "detail"
                payload = {
                    "context_id": self.context_id,
                    "observation_id": self.observation_id,
                    "session_id": self.session_id,
                    "tab_id": self.tab_id,
                    "title": self.title,
                    "url": url,
                    "vom": {"text": "%s\n%s" % (self.title, self.body)},
                }
                return self._ok(payload)
            self.page_kind = "search"
            self.last_search_url = url
            payload = {
                "context_id": self.context_id,
                "observation_id": self.observation_id,
                "session_id": self.session_id,
                "tab_id": self.tab_id,
                "title": "搜索",
                "url": url,
            }
            payload[self.vom_key] = {"text": self.search_vom_text()}
            if self.open_search_links is not None:
                payload[self.vom_key] = {
                    "text": self._vom_text_for(self.open_search_links)
                }
            return self._ok(payload)
        if command == "close":
            self._fresh_after_close = True
            if not self.session_opened:
                payload = {
                    "code": "not_found",
                    "message": "no active session in scope %s" % self.scope,
                    "exit_code": 1,
                    "data": {"reason": "session_stopped"},
                }
                return FakeCompleted(
                    1, json.dumps(payload, ensure_ascii=False), ""
                )
            self.session_opened = False
            return self._ok(
                {
                    "closed": True,
                    "returned_tab_ids": [],
                    "session_id": self.session_id,
                    "stopped": [self.session_id],
                }
            )
        if command == "navigate":
            if self._pending_observation_changed > 0:
                self._pending_observation_changed -= 1
                payload = {
                    "code": "permission_denied",
                    "message": "The strict observation changed before this action",
                    "exit_code": 1,
                    "data": {
                        "effect_state": "none",
                        "phase": "observation",
                        "reason": "observation_changed",
                    },
                }
                return FakeCompleted(
                    1, json.dumps(payload, ensure_ascii=False), ""
                )
            url = argv[2]
            self.page_url = url
            self._next_observation()
            self.page_kind = "detail" if ("/explore/" in url or "/search_result/" in url and "keyword" not in url) else "search"
            if "keyword" in url:
                self.page_kind = "search"
            if self.page_kind == "search":
                self.last_search_url = url
            payload = {
                "reached": self.navigate_reached,
                "final_url": self.navigate_final_url_override or url,
                "context_id": self.context_id,
                "observation_id": self.observation_id,
                "tab_id": self.tab_id,
                "url": url,
            }
            return self._ok(payload)
        if command == "click":
            target = argv[2]
            used = (
                self.click_used_ref_override
                if self.click_used_ref_override is not None
                else (target[1:] if target.startswith("@") else target)
            )
            self.page_kind = "detail"
            click_note = (
                (self.ref_notes or {}).get(target)
                or self._note_id_from_url(self._href_for_ref(target))
                or self.note_id
            )
            self.page_url = self.detail_url(click_note)
            self._next_observation()
            self._context_seq += 1
            self.context_id = "ctx-%d" % self._context_seq
            self._pending_detail_syncs = self.detail_sync_pending
            self._pending_detail_reads = self.detail_read_pending
            return self._ok(
                {"tab_id": self.tab_id, "used_ref": used, "x": 12, "y": 34}
            )
        if command == "read":
            if "--observation" in argv:
                return FakeCompleted(
                    2,
                    "",
                    "invalid_params: --observation applies only to guarded browser actions; read accepts --context only",
                )
            if "--context" not in argv:
                return FakeCompleted(2, "", "invalid_params: read requires --context")
            if argv[argv.index("--context") + 1] != self.context_id:
                return FakeCompleted(2, "", "invalid_params: stale context")
            if "--scope" not in argv:
                return FakeCompleted(2, "", "invalid_params: missing scope")
            if "--ref" in argv:
                ref = argv[argv.index("--ref") + 1]
                href = self._href_for_ref(ref)
                return self._ok(
                    self._read_payload(
                        self.page_url or self.search_url(),
                        [{"values": {"href": href}}],
                    )
                )
            selector = argv[argv.index("--selector") + 1]
            if selector == "section.note-item":
                return self._ok(
                    self._read_payload(
                        self.last_search_url or self.search_url(),
                        list(self.search_card_items),
                    )
                )
            if selector == "body":
                if self._pending_detail_reads > 0:
                    self._pending_detail_reads -= 1
                    return self._ok(
                        self._read_payload(
                            self.last_search_url or self.search_url(), []
                        )
                    )
                note_id, entry = self._current_note_entry()
                if self.page_url_override:
                    page_url = self.page_url_override
                elif (
                    self.notes is not None
                    and self.page_url
                    and "/search_result?" not in self.page_url
                ):
                    page_url = self.page_url
                else:
                    page_url = self.detail_url()
                return self._ok(
                    self._read_payload(
                        page_url,
                        [
                            {
                                "values": {
                                    "title": entry.get("title", self.title),
                                    "desc": entry.get("body", self.body),
                                    "date": entry.get("date", self.date),
                                }
                            }
                        ],
                    )
                )
            if selector == ".author-container a":
                _note_id, entry = self._current_note_entry()
                if self.detail_author_ids is not None:
                    ids = self.detail_author_ids
                else:
                    ids = [entry.get("author_id", self.author_id)]
                items = [
                    {
                        "values": {
                            "href": "/user/profile/%s?%s=1" % (aid, self.token)
                        }
                    }
                    for aid in ids
                ]
                return self._ok(
                    self._read_payload(
                        self.page_url or self.detail_url(), items
                    )
                )
            if selector == ".comments-container .comment-item":
                _note_id, entry = self._current_note_entry()
                comment_entries = entry.get("comments", self.comments)
                items = []
                for comment_entry in comment_entries:
                    items.append(
                        {
                            "values": {
                                "id": comment_entry.get("id"),
                                "content": comment_entry.get("content"),
                                "date": comment_entry.get("date"),
                                "author": comment_entry.get("author_href"),
                            }
                        }
                    )
                return self._ok(
                    self._read_payload(
                        (
                            self.detail_url()
                            if self.page_url_override
                            else self.page_url
                            or self.detail_url()
                        ),
                        items,
                    )
                )
        raise AssertionError("unexpected bsk argv: %r" % (argv,))

    def commands(self) -> list[str]:
        return [call["argv"][0] for call in self.calls]


class FakeCompleted:
    def __init__(self, returncode: int, stdout: str, stderr: str) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeLLMResponse:
    def __init__(self, status: int, payload) -> None:
        self.status = status
        if isinstance(payload, (bytes, bytearray)):
            self._body = bytes(payload)
        elif isinstance(payload, str):
            self._body = payload.encode("utf-8")
        else:
            self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self, size: int | None = None):
        if size is None:
            return self._body
        return self._body[:size]

    def getcode(self) -> int:
        return self.status

    def close(self) -> None:
        return None


def semantic_content(quote: str, **overrides) -> str:
    material = {
        "task_match": True,
        "classification": "buyer_active",
        "side": "client",
        "window": "open",
        "worth_following": True,
        "confidence": 0.9,
        "evidence_quote": quote,
        "reason": "作者本人在主动求购。",
        "missing_fields": [],
    }
    material.update(overrides)
    return json.dumps(material, ensure_ascii=False)


class FakeLLM:
    def __init__(
        self,
        quote: str = "想找靠谱团队做方案",
        *,
        status: int = 200,
        timeout_times: int = 0,
        error_payload: dict | None = None,
    ) -> None:
        self.quote = quote
        self.status = status
        self.timeout_times = timeout_times
        self.error_payload = error_payload
        self.requests: list[dict] = []
        self.calls = 0

    def __call__(self, request, timeout=None):
        self.calls += 1
        body = {}
        raw = getattr(request, "data", None)
        if isinstance(raw, (bytes, bytearray)):
            try:
                parsed_body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, TypeError):
                parsed_body = {}
            body = parsed_body if isinstance(parsed_body, dict) else {}
        elif isinstance(raw, str):
            try:
                parsed_body = json.loads(raw)
            except (ValueError, TypeError):
                parsed_body = {}
            body = parsed_body if isinstance(parsed_body, dict) else {}
        self.requests.append(
            {
                "url": getattr(request, "full_url", ""),
                "method": getattr(request, "method", "POST"),
                "has_auth": bool(getattr(request, "headers", {}).get("Authorization")),
                "timeout": timeout,
                "body": body,
            }
        )
        if self.calls <= self.timeout_times:
            raise TimeoutError("synthetic timeout")
        if self.status >= 400:
            return FakeLLMResponse(self.status, {"error": {"message": "synthetic"}})
        if self.error_payload is not None:
            return FakeLLMResponse(200, self.error_payload)
        messages = body.get("messages")
        is_probe = (
            isinstance(messages, list)
            and len(messages) == 1
            and isinstance(messages[0], dict)
            and messages[0].get("role") == "user"
            and messages[0].get("content") == "Reply only OK"
        )
        content = "OK" if is_probe else semantic_content(self.quote)
        return FakeLLMResponse(
            200,
            {
                "id": "chatcmpl-fake",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
            },
        )


def app_v2_detail_data(
    note_id: str,
    *,
    title: str = "设计需求",
    body: str = "想找靠谱团队做方案，预算充足，欢迎推荐。",
    author_id: str = AUTHOR_A,
    date_ms: int | None = None,
    card_type: str = "normal",
) -> dict:
    """Synthetic App V2 get_image_note_detail inner data envelope.

    Mirrors the observed real shape: ``data.code == 0``, ``data.success ==
    True`` and ``data.data == [note]``; sensitive decoy fields are ignored.
    """
    stamp = date_ms if date_ms is not None else recent_epoch_ms()
    return {
        "code": 0,
        "success": True,
        "msg": "success",
        "data": [
            {
                "id": note_id,
                "model_type": "note",
                "type": card_type,
                "title": title,
                "desc": body,
                "time": str(stamp),
                "last_update_time": stamp,
                "user": {
                    "nickname": "作者",
                    "user_id": author_id,
                    "xsec_token": TOKEN_MARK,
                },
                "interact_info": {
                    "liked_count": "12",
                    "collected_count": "3",
                    "comment_count": "4",
                    "share_count": "5",
                },
                "image_list": [
                    {
                        "url_default": "https://synthetic.invalid/%s"
                        % TOKEN_MARK
                    }
                ],
            }
        ],
    }


def app_v2_detail_payload(
    note_id: str,
    *,
    title: str = "设计需求",
    body: str = "想找靠谱团队做方案，预算充足，欢迎推荐。",
    author_id: str = AUTHOR_A,
    date_ms: int | None = None,
    card_type: str = "normal",
) -> dict:
    return {
        "code": 200,
        "data": app_v2_detail_data(
            note_id,
            title=title,
            body=body,
            author_id=author_id,
            date_ms=date_ms,
            card_type=card_type,
        ),
    }


def web_v3_detail_data(
    note_id: str,
    *,
    title: str = "设计需求",
    body: str = "想找靠谱团队做方案，预算充足，欢迎推荐。",
    author_id: str = AUTHOR_A,
    date_ms: int | None = None,
    card_type: str = "normal",
) -> dict:
    """Backward-compatible alias now returning the App V2 detail envelope."""
    return app_v2_detail_data(
        note_id,
        title=title,
        body=body,
        author_id=author_id,
        date_ms=date_ms,
        card_type=card_type,
    )


class FakeTikHub:
    """Auditable synthetic transport for the three read-only TikHub GET routes."""

    def __init__(
        self,
        *,
        note_ids: list[str] | None = None,
        title: str = "设计需求",
        body: str = "想找靠谱团队做方案，预算充足，欢迎推荐。",
        author_id: str = AUTHOR_A,
        date_ms: int | None = None,
        comments_per_note: int = 1,
        handler=None,
    ) -> None:
        self.note_ids = list(note_ids or [NOTE_A])
        self.title = title
        self.body = body
        self.author_id = author_id
        self.date_ms = date_ms if date_ms is not None else recent_epoch_ms()
        self.comments_per_note = comments_per_note
        self.calls: list[dict] = []
        self.handler = handler

    def get(self, path: str, params: dict, headers: dict, timeout_s: float) -> dict:
        call = {
            "path": path,
            "params": dict(params),
            "headers": dict(headers),
            "timeout_s": timeout_s,
        }
        self.calls.append(call)
        if self.handler is not None:
            return self.handler(path, dict(params), dict(headers), timeout_s)
        if path.endswith("/search_notes"):
            items = []
            for note_id in self.note_ids:
                items.append(
                    {
                        "note_id": note_id,
                        "display_title": self.title,
                        "desc": self.body,
                        "user": {"user_id": self.author_id, "nickname": "作者"},
                        "time": self.date_ms,
                    }
                )
            return {
                "status": 200,
                "json": {"code": 200, "data": {"data": {"items": items}}},
                "error": None,
            }
        if path.endswith("/get_image_note_detail"):
            note_id = params.get("note_id")
            if note_id not in self.note_ids:
                return {"status": 404, "json": {"code": 404}, "error": None}
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "data": app_v2_detail_data(
                        note_id,
                        title=self.title,
                        body=self.body,
                        author_id=self.author_id,
                        date_ms=self.date_ms,
                    ),
                },
                "error": None,
            }
        if path.endswith("/get_note_comments"):
            note_id = params.get("note_id")
            comments = []
            for index in range(max(0, int(self.comments_per_note))):
                cid = ("%024x" % (int.from_bytes((note_id or "0").encode()[:8], "big") + index + 1))[-24:]
                comments.append(
                    {
                        "id": cid,
                        "note_id": note_id,
                        "content": "同求推荐，预算充足",
                        "user": {"user_id": AUTHOR_B, "nickname": "评论者"},
                        "time": self.date_ms,
                    }
                )
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "data": {
                        "code": 0,
                        "success": True,
                        "user_id": self.author_id,
                        "cursor": "",
                        "comment_count": len(comments),
                        "has_more": False,
                        "data": {"comments": comments},
                    },
                },
                "error": None,
            }
        return {"status": 0, "json": None, "error": "path_forbidden"}


def bsk_secrets_lines(
    home: Path,
    *,
    browser: str = "b-1",
    scope: str = "scope-1",
    dedicated: str = "1",
    max_total_loads: int | None = 10,
    min_interval: str | None = "0",
    extra: list[str] | None = None,
) -> list[str]:
    lines = [
        "DEEPSALE_BSK_HOME=" + str(home),
        "DEEPSALE_BSK_BROWSER=" + browser,
        "DEEPSALE_BSK_SCOPE=" + scope,
        "DEEPSALE_BSK_DEDICATED=" + dedicated,
        "DEEPSALE_BSK_SETTLE_DELAY_S=0",
    ]
    if min_interval is not None:
        lines.append("DEEPSALE_BSK_MIN_INTERVAL_S=" + min_interval)
    if max_total_loads is not None:
        lines.append("DEEPSALE_BSK_MAX_TOTAL_LOADS=" + str(max_total_loads))
    if extra:
        lines.extend(extra)
    return lines


def llm_secrets_lines(
    *,
    base_url: str = "http://127.0.0.1:9/v1",
    model: str = "test-model",
    extra: list[str] | None = None,
) -> list[str]:
    lines = [
        "DEEPSALE_LLM_BASE_URL=" + base_url,
        "DEEPSALE_LLM_API_KEY=fake-judge-key-0000",
        "DEEPSALE_LLM_MODEL=" + model,
    ]
    if extra:
        lines.extend(extra)
    return lines


def write_workspace_secrets(handle, lines: list[str]) -> None:
    context = getattr(handle, "context", handle)
    context.secrets_path.write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def rewind_bsk_batch_clock(handle, minutes: int = 120) -> None:
    context = getattr(handle, "context", handle)
    path = context.base_dir / "run" / "bsk_usage.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["last_batch_at"] = (
        datetime.now().astimezone() - timedelta(minutes=minutes)
    ).isoformat(timespec="seconds")
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def make_bsk_home(root: Path, name: str = "bsk-home") -> Path:
    home = root / name
    if home.exists():
        shutil.rmtree(home)
    home.mkdir(parents=True)
    return home
