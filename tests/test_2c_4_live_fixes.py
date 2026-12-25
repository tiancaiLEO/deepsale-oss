"""Phase 2C-4 Layer B live-host fixes.

Covers the four defects found against a real DSH + Feishu desktop host:
1. Feishu/WeCom ``_direct_opener()`` must be callable and work over a real
   loopback HTTP server with ``opener=None`` (no stubbed opener).
2. ``llm_judge.complete_json()`` must fail over to ``fallback_models`` on
   switchable failures, and ``card_copy`` must map every safe error code to a
   precise Chinese degradation reason.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from deepsale import card_copy, llm_judge
from deepsale.sinks import SUCCESS
from deepsale.sinks import feishu, wecom


class _FakeResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def getcode(self) -> int:
        return self.status

    def read(self, _limit: int = -1) -> bytes:
        return self._body

    def close(self) -> None:
        pass


def _json_response(payload: dict) -> _FakeResponse:
    return _FakeResponse(200, json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _start_loopback(routes):
    """Start a real local HTTP server; returns (base_url, recorded, stop)."""
    recorded: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def _handle(self, method: str) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw.decode("utf-8")) if raw else None
            except (UnicodeDecodeError, ValueError):
                body = None
            path = self.path.split("?", 1)[0]
            recorded.append(
                {
                    "method": method,
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "body": body,
                }
            )
            status, payload = routes.get(path, (404, {"code": 404}))
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            self._handle("GET")

        def do_POST(self):  # noqa: N802
            self._handle("POST")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = "http://127.0.0.1:%d" % server.server_address[1]

    def stop() -> None:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    return base_url, recorded, stop


def test_direct_openers_are_callable_and_loopback_http_succeeds_without_stub() -> None:
    assert callable(feishu._direct_opener())
    assert callable(wecom._direct_opener())

    routes = {
        "/open-apis/auth/v3/tenant_access_token/internal": (
            200,
            {"code": 0, "tenant_access_token": "t-loopback", "expire": 7200},
        ),
        "/open-apis/im/v1/messages": (
            200,
            {"code": 0, "data": {"message_id": "om_loopback"}},
        ),
        "/echo": (200, {"ok": True, "echo": "feishu"}),
        "/wecom/hook": (200, {"errcode": 0, "errmsg": "ok"}),
        "/wecom/echo": (200, {"errcode": 0, "results": [1, 2]}),
    }
    base_url, recorded, stop = _start_loopback(routes)
    try:
        # Direct default-opener path: opener=None must exercise _direct_opener().
        status, data, error = feishu._call(
            None,
            "POST",
            base_url + "/echo",
            payload={"hello": "feishu"},
            timeout=5.0,
        )
        assert (status, data, error) == (200, {"ok": True, "echo": "feishu"}, None)

        status, data, error = wecom._call(
            None,
            "POST",
            base_url + "/wecom/echo",
            payload={"hello": "wecom"},
            timeout=5.0,
        )
        assert (status, data, error) == (200, {"errcode": 0, "results": [1, 2]}, None)

        # Full real send paths share the same default opener when opener is None.
        test_result = feishu.send_test_card(
            "cli_loopback",
            "secret-loopback",
            "oc_loopback",
            opener=None,
            base_url=base_url,
            timeout=5.0,
        )
        assert test_result["ok"] is True
        assert test_result["external_id"] == "om_loopback"

        feishu_sink = feishu.FeishuCardSink(
            "cli_loopback",
            "secret-loopback",
            "oc_loopback",
            opener=None,
            base_url=base_url,
            timeout=5.0,
        )
        delivered = feishu_sink.deliver(
            {"card_copy": {"lead_code": "L-1", "title": "t", "platform_label": "p"}},
            "feishu_im",
        )
        assert delivered.status == SUCCESS

        wecom_test = wecom.send_test_message(
            webhook_url=base_url + "/wecom/hook",
            opener=None,
            timeout=5.0,
        )
        assert wecom_test["ok"] is True

        wecom_sink = wecom.WeComWebhookSink(
            base_url + "/wecom/hook",
            opener=None,
            timeout=5.0,
        )
        wecom_delivered = wecom_sink.deliver(
            {"card_copy": {"lead_code": "L-2", "title": "t", "platform_label": "p"}},
            "wecom_webhook",
        )
        assert wecom_delivered.status == SUCCESS

        feishu_sends = [
            item
            for item in recorded
            if item["path"].split("?", 1)[0] == "/open-apis/im/v1/messages"
        ]
        assert len(feishu_sends) == 2
        assert all(item["authorization"] == "Bearer t-loopback" for item in feishu_sends)
        wecom_posts = [item for item in recorded if item["path"] == "/wecom/hook"]
        assert len(wecom_posts) == 2
        assert all(item["body"]["msgtype"] in ("markdown", "template_card") for item in wecom_posts)
    finally:
        stop()


def _ok_body(payload: dict) -> bytes:
    return json.dumps(
        {"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]},
        ensure_ascii=False,
    ).encode("utf-8")


def test_complete_json_fails_over_to_fallback_models_and_returns_last_code() -> None:
    config = llm_judge.LLMJudgeConfig(
        base_url="http://127.0.0.1:9/v1",
        api_key="fake-live-key",
        model="primary-model",
        fallback_models=("backup-model",),
    )
    tried: list[str] = []

    def failover_opener(request, timeout=None):
        body = json.loads(request.data.decode("utf-8"))
        tried.append(body["model"])
        if body["model"] == "primary-model":
            return _FakeResponse(429, b'{"error": "monthly quota"}')
        return _FakeResponse(200, _ok_body({"queries": ["q1"], "intent_summary": "ok"}))

    parsed, error_code = llm_judge.complete_json(
        config,
        [{"role": "user", "content": "digest"}],
        opener=failover_opener,
    )
    assert parsed == {"queries": ["q1"], "intent_summary": "ok"}
    assert error_code is None
    assert tried == ["primary-model", "backup-model"]

    # Invalid JSON on the primary model also fails over.
    tried_invalid: list[str] = []

    def invalid_then_ok(request, timeout=None):
        body = json.loads(request.data.decode("utf-8"))
        tried_invalid.append(body["model"])
        if body["model"] == "primary-model":
            return _FakeResponse(200, b'{"choices":[{"message":{"content":"not-json"}}]}')
        return _FakeResponse(200, _ok_body({"ok": True}))

    assert llm_judge.complete_json(
        config,
        [{"role": "user", "content": "x"}],
        opener=invalid_then_ok,
    ) == ({"ok": True}, None)
    assert tried_invalid == ["primary-model", "backup-model"]

    # Timeout on the primary model also fails over.
    tried_timeout: list[str] = []

    def timeout_then_ok(request, timeout=None):
        body = json.loads(request.data.decode("utf-8"))
        tried_timeout.append(body["model"])
        if body["model"] == "primary-model":
            raise TimeoutError("synthetic timeout")
        return _FakeResponse(200, _ok_body({"ok": True}))

    assert llm_judge.complete_json(
        config,
        [{"role": "user", "content": "x"}],
        opener=timeout_then_ok,
    ) == ({"ok": True}, None)
    assert tried_timeout == ["primary-model", "backup-model"]

    # When every candidate fails the last safe error code is returned.
    tried_all: list[str] = []

    def always_429(request, timeout=None):
        tried_all.append(json.loads(request.data.decode("utf-8"))["model"])
        return _FakeResponse(429, b'{"error": "quota"}')

    assert llm_judge.complete_json(
        config,
        [{"role": "user", "content": "x"}],
        opener=always_429,
    ) == (None, "http_429")
    assert tried_all == ["primary-model", "backup-model"]

    # Invalid config/messages still return immediately without touching models.
    assert llm_judge.complete_json(
        "not-a-config",
        [{"role": "user", "content": "x"}],
        opener=always_429,
    ) == (None, "config_invalid")
    assert llm_judge.complete_json(
        config,
        [],
        opener=always_429,
    ) == (None, "invalid_messages")


def test_card_copy_fallback_reasons_map_each_safe_error_code() -> None:
    config = llm_judge.LLMJudgeConfig(
        base_url="http://127.0.0.1:9/v1",
        api_key="fake-live-key",
        model="primary-model",
    )

    def reason_for(opener) -> str:
        parsed, reason = card_copy._try_llm_polish(
            store=None,
            config=config,
            messages=[{"role": "user", "content": "x"}],
            base_card={},
            supports_comment=False,
            source_text="source",
            pack=None,
            pack_document={},
            cases=[],
            opener=opener,
        )
        assert parsed is None
        return reason

    def status_opener(status: int):
        return lambda request, timeout=None: _FakeResponse(status, b'{"error":"safe"}')

    assert reason_for(lambda request, timeout=None: (_ for _ in ()).throw(TimeoutError("t"))) == (
        "模型响应超时，已自动降级为本地模板"
    )
    assert reason_for(status_opener(429)) == "模型服务额度不足或触发限流，已自动降级为本地模板"
    assert reason_for(status_opener(401)) == "模型凭据无效或无权限，已自动降级为本地模板"
    assert reason_for(status_opener(403)) == "模型凭据无效或无权限，已自动降级为本地模板"
    assert reason_for(
        lambda request, timeout=None: (_ for _ in ()).throw(RuntimeError("network down"))
    ) == "模型服务连接失败，已自动降级为本地模板"
    assert reason_for(status_opener(503)) == "模型服务连接失败，已自动降级为本地模板"
    assert reason_for(status_opener(302)) == "模型服务连接失败，已自动降级为本地模板"
    assert reason_for(
        lambda request, timeout=None: _FakeResponse(
            200, b'{"choices":[{"message":{"content":"not-json"}}]}'
        )
    ) == "模型返回格式无效，已自动降级为本地模板"
