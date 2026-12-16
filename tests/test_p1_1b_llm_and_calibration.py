"""Phase 1.1B stress tests: stdlib LLM judge client and feedback calibration.

Every network path goes through a real loopback ``http.server`` bound to
``127.0.0.1:0``. All stores and files live under ``tmp_path``.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from c_harness import (
    ingest,
    load_spec,
    open_store,
    open_workspace,
    signals_from_batch,
    write_pack,
)
from deepsale.feedback_profile import (
    FeedbackCalibrationDenied,
    FeedbackCalibrationError,
    apply_feedback_calibration,
    build_feedback_profile,
    load_feedback_override,
    match_service_categories,
)
from deepsale.judge import judge_batch
from deepsale.llm_judge import (
    LLMConfigError,
    LLMJudgeConfig,
    OpenAICompatibleJudgeClient,
    extract_content_only,
    parse_judge_json,
)
from deepsale.models import LeadSignal, SourceLocator
from deepsale.packs.base import IndustryPack, InvalidPack
from deepsale.packs.registry import PackRegistry
from deepsale.prefilter import prefilter_list_item
from deepsale.prompt_builder import build_judge_system_prompt

SECRET = "example-judge-key-01"
ENV_OVERRIDE_SECRET = "example-env-key-99"


def _pack_doc(
    name: str = "demo_pack_a",
    *,
    version: str = "1.0.0",
    taxonomy: dict | None = None,
) -> dict:
    return {
        "name": name,
        "version": version,
        "display_name": "示例高客单服务",
        "buyer_profile": "有明确预算与交付时间的企业或个人买方",
        "service_taxonomy": taxonomy
        if taxonomy is not None
        else {
            "strategy": ["咨询", "方案"],
            "operations": ["运营", "代运营"],
            "paid_ads": ["广告", "推广"],
        },
        "supply_and_middleman_cues": {
            "seller_voice": ["接单", "长期接单"],
            "merchant_nick": ["工作室"],
            "middleman_nick": ["渠道中心"],
            "middleman": ["派单", "中介"],
            "guide_or_recap": ["教程", "复盘"],
            "price_table": ["价目表", "报价单"],
            "share_reco": ["安利", "亲测推荐"],
        },
        "buyer_ask_cues": ["求推荐", "找", "带报价来"],
        "excluded_sides": ["agency", "headhunter"],
        "required_fields": ["交付物", "档期"],
        "boundary_examples": [
            {"text": "求推荐靠谱团队，预算充足", "expected": "buyer_active", "why": "主动求购"},
            {"text": "记录一次过去的经历", "expected": "past_recap", "why": "过去时复盘"},
        ],
        "feedback_exclude": [],
        "feedback_hints": ["优先保留明确写明预算的帖子"],
        "search_seeds": ["{city} {service} 推荐"],
        "time_window_days": 30,
        "timezone": "+08:00",
        "urgency_hours": 96,
    }


def _observation(
    sid: str,
    text: str,
    *,
    extended: dict | None = None,
) -> dict:
    return {
        "observation_id": "obs-%s" % sid,
        "driver_id": "sim-x",
        "collected_at": "2026-12-13T08:01:00+08:00",
        "fetch": {
            "platform": "xiaohongshu",
            "object_type": "post",
            "stable_source_id": sid,
            "parent_stable_source_id": None,
            "canonical_url": "https://example.invalid/xhs/post/%s" % sid,
            "author_handle": "sample_author",
            "author_display": "SAMPLE AUTHOR",
            "published_at": "2026-12-10T10:00:00+08:00",
            "structured_city": "SAMPLE-CITY-A",
            "text": text,
            "extended": extended or {},
        },
    }


def _setup(
    tmp_path: Path,
    *,
    pack_doc: dict | None = None,
    observations: list[dict] | None = None,
    task_id: str = "task-p11b",
    batch_id: str = "batch-p11b-1",
):
    document = pack_doc or _pack_doc()
    root = tmp_path / "instance"
    context = open_workspace(root)
    write_pack(context, document)
    store = open_store(root)
    task = {
        "task_id": task_id,
        "workspace_id": "alpha",
        "client_id": "client_alpha",
        "platforms": ["xiaohongshu"],
        "pack": {"name": document["name"], "version": document["version"]},
        "city": "SAMPLE-CITY-A",
    }
    store.bind_task(task_id, "alpha")
    batch = {
        "batch_id": batch_id,
        "run_at": "2026-12-13T08:00:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {
            "pack": "%s@%s" % (document["name"], document["version"]),
            "city": "SAMPLE-CITY-A",
            "time_window_days": 30,
        },
        "observations": observations
        or [_observation("SRC-P11B-1", "想找靠谱团队做方案，预算充足")],
    }
    ingest(store, task, batch)
    pack = IndustryPack.from_dict(document)
    spec = load_spec(task, pack)
    return store, context, spec, batch, document


def _semantic_content(quote: str = "想找靠谱团队做方案", **overrides) -> str:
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


def _chat_payload(content: str, *, reasoning_content: str | None = None) -> dict:
    message: dict = {"role": "assistant", "content": content}
    if reasoning_content is not None:
        message["reasoning_content"] = reasoning_content
    return {
        "id": "chatcmpl-test",
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
    }


class MockLLMServer:
    """Loopback OpenAI-compatible mock recording every request."""

    def __init__(self, responder) -> None:
        self.responder = responder
        self.requests: list[dict] = []
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except Exception:
                    body = {}
                headers = {key: value for key, value in self.headers.items()}
                with owner.lock:
                    index = len(owner.requests)
                    owner.requests.append(
                        {"path": self.path, "headers": headers, "body": body}
                    )
                result = owner.responder(body, index)
                if isinstance(result, tuple):
                    status, payload = result
                else:
                    status, payload = 200, result
                if isinstance(payload, bytes):
                    data = payload
                else:
                    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

            def log_message(self, fmt: str, *args) -> None:
                return None

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = int(self.httpd.server_address[1])
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return "http://127.0.0.1:%d/v1" % self.port

    def __enter__(self) -> "MockLLMServer":
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


# --- 1. configuration, env file and secret hygiene -------------------------


def test_config_validation_repr_and_from_env_file(tmp_path, monkeypatch) -> None:
    config = LLMJudgeConfig(
        base_url="http://127.0.0.1:9000/v1/",
        api_key=SECRET,
        model="model-a",
        fallback_models=["model-b", "model-a", "model-b"],
        timeout_s=5,
        max_attempts=2,
    )
    assert config.base_url == "http://127.0.0.1:9000/v1"
    assert config.fallback_models == ("model-b",)
    assert config.timeout_s == 5.0
    assert SECRET not in repr(config)
    assert SECRET not in str(config)
    assert "api_key" in repr(config)

    invalid_kwargs = [
        {"base_url": "ftp://127.0.0.1/v1"},
        {"base_url": "http://"},
        {"base_url": "not-a-url"},
        {"timeout_s": 0},
        {"timeout_s": -1},
        {"timeout_s": float("nan")},
        {"timeout_s": float("inf")},
        {"max_attempts": 0},
        {"max_attempts": 1.5},
        {"fallback_models": ["ok", ""]},
        {"fallback_models": "model-b"},
        {"response_format": "json"},
        {"response_format": {}},
        {"temperature": float("inf")},
    ]
    for overrides in invalid_kwargs:
        kwargs = {
            "base_url": "http://127.0.0.1:9000/v1",
            "api_key": SECRET,
            "model": "model-a",
        }
        kwargs.update(overrides)
        with pytest.raises(LLMConfigError) as caught:
            LLMJudgeConfig(**kwargs)
        assert SECRET not in str(caught.value)

    for reserved in ("http://127.0.0.1:8520/v1", "http://localhost:8520/v1"):
        with pytest.raises(LLMConfigError) as caught:
            LLMJudgeConfig(base_url=reserved, api_key=SECRET, model="model-a")
        assert "8520" in str(caught.value)
        assert SECRET not in str(caught.value)

    non_loopback = LLMJudgeConfig(
        base_url="http://example.invalid:8520/v1",
        api_key=SECRET,
        model="model-a",
    )
    assert non_loopback.base_url.endswith(":8520/v1")

    monkeypatch.setenv("DEEPSALE_LLM_MODEL", "env-model-should-be-ignored")
    monkeypatch.setenv("DEEPSALE_LLM_API_KEY", ENV_OVERRIDE_SECRET)
    env_path = tmp_path / "judge.env"
    fallback_json = json.dumps(["model-b", "model-c"])
    env_path.write_text(
        "\n".join(
            [
                "# local judge settings",
                "",
                'DEEPSALE_LLM_BASE_URL="http://127.0.0.1:9000/v1/"',
                "DEEPSALE_LLM_API_KEY='" + SECRET + "'",
                "DEEPSALE_LLM_MODEL=model-a",
                "DEEPSALE_LLM_FALLBACK_MODELS=" + fallback_json,
                "DEEPSALE_LLM_TIMEOUT_S=12.5",
                "DEEPSALE_LLM_MAX_ATTEMPTS=3",
                "DEEPSALE_LLM_PROVIDER=deepseek",
                "DEEPSALE_LLM_DISABLE_THINKING=true",
                "DEEPSALE_LLM_BORDERLINE_REVIEW=1",
            ]
        ),
        encoding="utf-8",
    )
    loaded = LLMJudgeConfig.from_env_file(env_path)
    assert loaded.base_url == "http://127.0.0.1:9000/v1"
    assert loaded.api_key == SECRET
    assert loaded.model == "model-a"
    assert loaded.fallback_models == ("model-b", "model-c")
    assert loaded.timeout_s == 12.5
    assert loaded.max_attempts == 3
    assert loaded.provider_hint == "deepseek"
    assert loaded.disable_thinking is True
    assert loaded.enable_borderline_review is True
    assert SECRET not in repr(loaded)

    comma_path = tmp_path / "judge_comma.env"
    comma_path.write_text(
        "DEEPSALE_LLM_BASE_URL=http://127.0.0.1:9000/v1\n"
        + "DEEPSALE_LLM_API_KEY="
        + SECRET
        + "\nDEEPSALE_LLM_MODEL=model-a\n"
        + "DEEPSALE_LLM_FALLBACK_MODELS=model-b, model-c\n",
        encoding="utf-8",
    )
    comma_config = LLMJudgeConfig.from_env_file(comma_path)
    assert comma_config.fallback_models == ("model-b", "model-c")
    assert comma_config.api_key == SECRET
    assert comma_config.timeout_s == 60.0
    assert comma_config.max_attempts == 2

    with pytest.raises(LLMConfigError):
        LLMJudgeConfig.from_env_file(tmp_path / "missing.env")
    with pytest.raises(LLMConfigError):
        LLMJudgeConfig.from_env_file(tmp_path)

    hardlink_path = tmp_path / "judge_hardlink.env"
    os.link(env_path, hardlink_path)
    with pytest.raises(LLMConfigError):
        LLMJudgeConfig.from_env_file(hardlink_path)

    symlink_path = tmp_path / "judge_symlink.env"
    try:
        os.symlink(env_path, symlink_path)
    except OSError:
        pass
    else:
        with pytest.raises(LLMConfigError):
            LLMJudgeConfig.from_env_file(symlink_path)


def _write_workspace_secrets(path: Path, base_url: str, api_key: str, model: str) -> None:
    lines = [
        "# workspace-only judge settings",
        'DEEPSALE_LLM_BASE_URL="' + base_url + '"',
        "DEEPSALE_LLM_API_KEY=" + api_key,
        "DEEPSALE_LLM_MODEL=" + model,
        'DEEPSALE_LLM_FALLBACK_MODELS=["model-b", "model-c"]',
        "DEEPSALE_LLM_TIMEOUT_S=8.0",
        "DEEPSALE_LLM_MAX_ATTEMPTS=3",
        "DEEPSALE_LLM_PROVIDER=magpie",
        "DEEPSALE_LLM_DISABLE_THINKING=1",
        "DEEPSALE_LLM_BORDERLINE_REVIEW=true",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def test_from_workspace_reads_only_workspace_secrets_and_rejects_unsafe(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "ws"
    context = open_workspace(root)
    base_url = "http://127.0.0.1:9000/v1"
    _write_workspace_secrets(context.secrets_path, base_url, SECRET, "model-a")
    monkeypatch.setenv("DEEPSALE_LLM_BASE_URL", "http://127.0.0.1:9999/v9")
    monkeypatch.setenv("DEEPSALE_LLM_API_KEY", ENV_OVERRIDE_SECRET)
    monkeypatch.setenv("DEEPSALE_LLM_MODEL", "env-model")

    config = LLMJudgeConfig.from_workspace(context)
    assert config.base_url == base_url
    assert config.api_key == SECRET
    assert config.model == "model-a"
    assert config.fallback_models == ("model-b", "model-c")
    assert config.timeout_s == 8.0
    assert config.max_attempts == 3
    assert config.provider_hint == "magpie"
    assert config.disable_thinking is True
    assert config.enable_borderline_review is True
    assert SECRET not in repr(config)
    assert ENV_OVERRIDE_SECRET not in repr(config)

    client = OpenAICompatibleJudgeClient(config)
    assert SECRET not in repr(client)
    assert SECRET not in client.version
    assert "127.0.0.1" not in client.version

    _write_workspace_secrets(context.secrets_path, "http://127.0.0.1:8520/v1", SECRET, "model-a")
    with pytest.raises(LLMConfigError) as caught:
        LLMJudgeConfig.from_workspace(context)
    assert "8520" in str(caught.value)
    assert SECRET not in str(caught.value)

    context.secrets_path.write_text(
        "DEEPSALE_LLM_BASE_URL=http://127.0.0.1:9000/v1\n"
        "DEEPSALE_LLM_MODEL=model-a\n",
        encoding="utf-8",
    )
    with pytest.raises(LLMConfigError) as caught:
        LLMJudgeConfig.from_workspace(context)
    assert SECRET not in str(caught.value)

    context.secrets_path.write_text(
        "DEEPSALE_LLM_BASE_URL=ftp://127.0.0.1/v1\n"
        + "DEEPSALE_LLM_API_KEY="
        + SECRET
        + "\nDEEPSALE_LLM_MODEL=model-a\n",
        encoding="utf-8",
    )
    with pytest.raises(LLMConfigError) as caught:
        LLMJudgeConfig.from_workspace(context)
    assert SECRET not in str(caught.value)

    hard_root = tmp_path / "ws_hard"
    hard_context = open_workspace(hard_root)
    source_file = tmp_path / "secrets_source.env"
    _write_workspace_secrets(source_file, base_url, SECRET, "model-a")
    os.link(source_file, hard_context.secrets_path)
    with pytest.raises(LLMConfigError) as caught:
        LLMJudgeConfig.from_workspace(hard_context)
    assert SECRET not in str(caught.value)

    link_root = tmp_path / "ws_link"
    link_context = open_workspace(link_root)
    link_target = tmp_path / "secrets_target.env"
    _write_workspace_secrets(link_target, base_url, SECRET, "model-a")
    try:
        os.symlink(link_target, link_context.secrets_path)
    except OSError:
        pass
    else:
        with pytest.raises(LLMConfigError) as caught:
            LLMJudgeConfig.from_workspace(link_context)
        assert SECRET not in str(caught.value)


def test_error_receipts_never_embed_secret(tmp_path) -> None:
    seen_headers: list[dict] = []

    def responder(body, index):
        return 401, {
            "error": {
                "message": "rejected " + SECRET,
                "echo": SECRET,
            }
        }

    with MockLLMServer(responder) as server:
        store, context, spec, batch, _ = _setup(tmp_path)
        config = LLMJudgeConfig(
            base_url=server.base_url,
            api_key=SECRET,
            model="primary-model",
            max_attempts=2,
        )
        client = OpenAICompatibleJudgeClient(config)
        signal = signals_from_batch(batch)[0]
        receipt = client.judge(signal, spec)
        assert receipt["transport"]["outcome"] == "http_error"
        assert receipt["transport"]["error_code"] == "http_401"
        assert receipt["transport"]["attempts"] == 1
        assert SECRET not in json.dumps(receipt, ensure_ascii=False)
        assert SECRET not in repr(client)
        assert SECRET not in repr(config)
        assert client.version not in json.dumps(receipt, ensure_ascii=False)
        seen_headers = [record["headers"] for record in server.requests]
        assert len(seen_headers) == 1
        assert seen_headers[0].get("Authorization") == "Bearer " + SECRET
        store.close()


# --- 2. content extraction, JSON parsing and request body ---------------


def test_extract_content_only_and_parse_judge_json() -> None:
    valid = {"task_match": True, "classification": "buyer_active"}
    payload = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(valid, ensure_ascii=False),
                    "reasoning_content": json.dumps({"task_match": False}),
                    "reasoning": json.dumps({"task_match": False}),
                    "thinking": json.dumps({"task_match": False}),
                }
            }
        ]
    }
    extracted = extract_content_only(payload)
    assert parse_judge_json(extracted) == valid

    trap = {
        "choices": [
            {
                "message": {
                    "content": "",
                    "reasoning_content": json.dumps(valid, ensure_ascii=False),
                }
            }
        ]
    }
    assert extract_content_only(trap) == ""
    assert parse_judge_json(extract_content_only(trap)) is None
    assert extract_content_only({"choices": []}) == ""
    assert extract_content_only({"choices": "bad"}) == ""
    assert extract_content_only({"choices": [{"message": "bad"}]}) == ""
    assert extract_content_only({"choices": [{"message": {"content": None}}]}) == ""
    assert extract_content_only({"choices": [{"message": {"content": "   "}}]}) == ""
    assert parse_judge_json("   ") is None
    assert parse_judge_json("not json") is None
    assert parse_judge_json("[1, 2]") is None

    assert parse_judge_json("```json\n{\"a\": 1}\n```") == {"a": 1}
    assert parse_judge_json("```\n{\"a\": {\"b\": 2}}\n```") == {"a": {"b": 2}}
    assert parse_judge_json("prefix {\"a\": 1, \"b\": {\"c\": 2}} suffix") == {
        "a": 1,
        "b": {"c": 2},
    }
    assert parse_judge_json("{broken") is None


def test_magpie_and_deepseek_request_body_quirks(tmp_path) -> None:
    quote = "想找靠谱团队做方案"
    with MockLLMServer(lambda body, index: _chat_payload(_semantic_content(quote))) as server:
        store, context, spec, batch, _ = _setup(tmp_path)
        signal = signals_from_batch(batch)[0]

        configurations = [
            (LLMJudgeConfig(base_url=server.base_url, api_key=SECRET, model="any-model", provider_hint="magpie"), True, True, 0),
            (LLMJudgeConfig(base_url=server.base_url, api_key=SECRET, model="deepseek-chat", provider_hint="deepseek"), True, True, 0),
            (LLMJudgeConfig(base_url=server.base_url, api_key=SECRET, model="deepseek-chat"), True, True, 0),
            (LLMJudgeConfig(base_url=server.base_url, api_key=SECRET, model="generic-model"), False, False, 0.0),
            (LLMJudgeConfig(base_url=server.base_url, api_key=SECRET, model="generic-model", provider_hint="openai"), False, False, 0.0),
            (LLMJudgeConfig(base_url=server.base_url, api_key=SECRET, model="generic-model", disable_thinking=True), False, True, 0.0),
            (
                LLMJudgeConfig(
                    base_url=server.base_url,
                    api_key=SECRET,
                    model="any-model",
                    provider_hint="magpie",
                    temperature=0.3,
                    response_format={"type": "json_object", "note": "explicit"},
                ),
                True,
                True,
                0.3,
            ),
        ]
        for config, expect_format, expect_thinking, expect_temperature in configurations:
            client = OpenAICompatibleJudgeClient(
                config, feedback_hints=("强调及时响应",)
            )
            receipt = client.judge(signal, spec)
            assert receipt["transport"]["outcome"] == "ok"
            body = server.requests[-1]["body"]
            assert body["model"] == config.model
            assert body["max_tokens"] == 1200
            assert body["n"] == 1
            assert len(body["messages"]) == 2
            assert "强调及时响应" in body["messages"][0]["content"]
            if expect_format:
                assert body["response_format"]["type"] == "json_object"
                if "note" in config.response_format if config.response_format else False:
                    assert body["response_format"]["note"] == "explicit"
            else:
                assert "response_format" not in body
            if expect_thinking:
                assert body["thinking"] == {"type": "disabled"}
            else:
                assert "thinking" not in body
            assert body["temperature"] == expect_temperature
        store.close()


# --- 3. reasoning trap, invalid material and model health ----------------


def test_reasoning_content_trap_marks_needs_rejudge_without_cache(tmp_path) -> None:
    trap_payload = _chat_payload("", reasoning_content=_semantic_content())
    with MockLLMServer(lambda body, index: trap_payload) as server:
        store, context, spec, batch, _ = _setup(tmp_path)
        config = LLMJudgeConfig(
            base_url=server.base_url,
            api_key=SECRET,
            model="primary-model",
            timeout_s=5.0,
            max_attempts=2,
        )
        client = OpenAICompatibleJudgeClient(config)
        result = judge_batch(store, spec, client, signals=signals_from_batch(batch))
        assert result["dispositions"] == {"needs_rejudge": 1}
        entry = result["objects"]["xiaohongshu|post|SRC-P11B-1"]
        assert entry["error_code"] == "INVALID_JSON"
        assert entry["retryable"] is True
        # Phase 1.1.1: invalid JSON retries once on the same model with a
        # strict-JSON reminder before giving up (max_attempts=2 => 2 calls).
        assert len(server.requests) == 2
        assert len(server.requests[0]["body"]["messages"]) == 2
        assert len(server.requests[1]["body"]["messages"]) == 2
        assert (
            "上一次回复不是合法 JSON"
            in server.requests[1]["body"]["messages"][1]["content"]
        )
        assert client._retired_models == set()
        assert client.selected_model is None
        cache_count = store._connection.execute(
            "SELECT COUNT(*) FROM admission_cache"
        ).fetchone()[0]
        assert cache_count == 0
        judgments = store._connection.execute(
            "SELECT disposition, error_code FROM judgments"
        ).fetchall()
        assert [(row["disposition"], row["error_code"]) for row in judgments] == [
            ("needs_rejudge", "INVALID_JSON")
        ]
        store.close()


def test_fabricated_bystander_and_forbidden_key_are_material_unverifiable(
    tmp_path,
) -> None:
    cases = [
        ("fabricated", _semantic_content("完全不存在的编造引文"), None),
        (
            "bystander",
            _semantic_content("路人评论：我也需要"),
            {"bystander_comments": ["路人评论：我也需要"]},
        ),
        (
            "forbidden",
            json.dumps(
                {**json.loads(_semantic_content()), "status": "approved"},
                ensure_ascii=False,
            ),
            None,
        ),
    ]
    for name, bad_content, extended in cases:
        sub = tmp_path / name
        observations = [
            _observation("SRC-1", "想找靠谱团队做方案，预算充足", extended=extended),
            _observation("SRC-2", "想找靠谱团队做方案，预算充足", extended=extended),
        ]
        store, context, spec, batch, _ = _setup(sub, observations=observations)
        payloads = [bad_content, _semantic_content("想找靠谱团队做方案")]
        with MockLLMServer(
            lambda body, index, items=payloads: _chat_payload(
                items[index] if index < len(items) else items[-1]
            )
        ) as server:
            config = LLMJudgeConfig(
                base_url=server.base_url,
                api_key=SECRET,
                model="primary-model",
                timeout_s=5.0,
                max_attempts=1,
            )
            client = OpenAICompatibleJudgeClient(config)
            result = judge_batch(store, spec, client, signals=signals_from_batch(batch))
            assert result["dispositions"] == {
                "needs_rejudge": 1,
                "pending_review": 1,
            }
            first = result["objects"]["xiaohongshu|post|SRC-1"]
            second = result["objects"]["xiaohongshu|post|SRC-2"]
            assert first["disposition"] == "needs_rejudge"
            assert first["error_code"] == "MATERIAL_UNVERIFIABLE"
            assert second["disposition"] == "pending_review"
            assert client._retired_models == set()
            assert "primary-model" not in client._retired_models
            assert client.selected_model == "primary-model"
            assert len(server.requests) == 2
            cached = store._connection.execute(
                "SELECT disposition FROM admission_cache"
            ).fetchall()
            assert [row["disposition"] for row in cached] == ["pending_review"]
        store.close()


# --- 4. retries, deadline budget and model failover ----------------------


def test_transient_429_and_502_retry_within_budget(tmp_path) -> None:
    with MockLLMServer(
        lambda body, index: (
            (429, {"error": "rate limited"})
            if index == 0
            else _chat_payload(_semantic_content())
        )
    ) as server:
        store, context, spec, batch, _ = _setup(tmp_path / "retry")
        signal = signals_from_batch(batch)[0]
        clock = [100.0]
        sleeps: list[float] = []

        def sleep_fn(seconds: float) -> None:
            sleeps.append(seconds)
            clock[0] += seconds

        config = LLMJudgeConfig(
            base_url=server.base_url,
            api_key=SECRET,
            model="primary-model",
            timeout_s=5.0,
            max_attempts=3,
        )
        client = OpenAICompatibleJudgeClient(
            config, clock_fn=lambda: clock[0], sleep_fn=sleep_fn
        )
        receipt = client.judge(signal, spec)
        assert receipt["transport"]["outcome"] == "ok"
        assert receipt["transport"]["attempts"] == 2
        assert receipt["transport"]["models_tried"] == ["primary-model"]
        assert len(server.requests) == 2
        assert sleeps == [0.5]
        store.close()

    with MockLLMServer(
        lambda body, index: (
            (502, {"error": "bad gateway"})
            if index == 0
            else _chat_payload(_semantic_content())
        )
    ) as server:
        store, context, spec, batch, _ = _setup(tmp_path / "retry502")
        signal = signals_from_batch(batch)[0]
        clock = [10.0]
        sleeps = []

        def sleep_fn(seconds: float) -> None:
            sleeps.append(seconds)
            clock[0] += seconds

        client = OpenAICompatibleJudgeClient(
            LLMJudgeConfig(
                base_url=server.base_url,
                api_key=SECRET,
                model="primary-model",
                timeout_s=5.0,
                max_attempts=2,
            ),
            clock_fn=lambda: clock[0],
            sleep_fn=sleep_fn,
        )
        receipt = client.judge(signal, spec)
        assert receipt["transport"]["outcome"] == "ok"
        assert receipt["transport"]["attempts"] == 2
        assert sleeps == [0.5]
        store.close()


def test_transient_exhaustion_and_total_deadline_stop_immediately(
    tmp_path,
) -> None:
    with MockLLMServer(
        lambda body, index: (503, {"error": "unavailable"})
    ) as server:
        store, context, spec, batch, _ = _setup(tmp_path / "exhaust")
        signal = signals_from_batch(batch)[0]
        clock = [0.0]
        sleeps: list[float] = []

        def sleep_fn(seconds: float) -> None:
            sleeps.append(seconds)
            clock[0] += seconds

        client = OpenAICompatibleJudgeClient(
            LLMJudgeConfig(
                base_url=server.base_url,
                api_key=SECRET,
                model="primary-model",
                timeout_s=1.0,
                max_attempts=5,
            ),
            clock_fn=lambda: clock[0],
            sleep_fn=sleep_fn,
        )
        receipt = client.judge(signal, spec)
        assert receipt["transport"]["outcome"] == "http_error"
        assert receipt["transport"]["error_code"] == "http_503"
        assert receipt["transport"]["attempts"] <= 5
        assert sum(sleeps) <= 1.0
        assert clock[0] <= 1.0
        assert SECRET not in json.dumps(receipt)
        store.close()

    def slow_responder(body, index):
        time.sleep(0.4)
        return _chat_payload(_semantic_content())

    with MockLLMServer(slow_responder) as server:
        store, context, spec, batch, _ = _setup(tmp_path / "deadline")
        config = LLMJudgeConfig(
            base_url=server.base_url,
            api_key=SECRET,
            model="primary-model",
            timeout_s=0.12,
            max_attempts=5,
        )
        client = OpenAICompatibleJudgeClient(config)
        result = judge_batch(store, spec, client, signals=signals_from_batch(batch))
        assert result["dispositions"] == {"needs_rejudge": 1}
        entry = result["objects"]["xiaohongshu|post|SRC-P11B-1"]
        assert entry["error_code"] == "TIMEOUT"
        cache_count = store._connection.execute(
            "SELECT COUNT(*) FROM admission_cache"
        ).fetchone()[0]
        assert cache_count == 0
        store.close()


@pytest.mark.parametrize("hard_status", [401, 404])
def test_hard_error_retires_primary_and_pins_fallback(
    tmp_path, hard_status
) -> None:
    def responder(body, index):
        if body.get("model") == "primary-model":
            return hard_status, {"error": "hard model error"}
        return _chat_payload(_semantic_content())

    observations = [
        _observation("SRC-1", "想找靠谱团队做方案，预算充足"),
        _observation("SRC-2", "想找靠谱团队做方案，预算充足"),
    ]
    with MockLLMServer(responder) as server:
        store, context, spec, batch, _ = _setup(
            tmp_path, observations=observations
        )
        signals = signals_from_batch(batch)
        config = LLMJudgeConfig(
            base_url=server.base_url,
            api_key=SECRET,
            model="primary-model",
            fallback_models=("fallback-model",),
            timeout_s=5.0,
            max_attempts=3,
        )
        client = OpenAICompatibleJudgeClient(config)
        first = client.judge(signals[0], spec)
        assert first["transport"]["outcome"] == "ok"
        assert first["transport"]["model"] == "fallback-model"
        assert first["transport"]["attempts"] == 2
        assert first["transport"]["models_tried"] == [
            "primary-model",
            "fallback-model",
        ]
        assert "primary-model" in client._retired_models
        assert client.selected_model == "fallback-model"
        second = client.judge(signals[1], spec)
        assert second["transport"]["outcome"] == "ok"
        assert second["transport"]["model"] == "fallback-model"
        assert second["transport"]["attempts"] == 1
        assert second["transport"]["models_tried"] == ["fallback-model"]
        models_seen = [record["body"].get("model") for record in server.requests]
        assert models_seen == ["primary-model", "fallback-model", "fallback-model"]
        store.close()


def test_single_item_bad_json_fails_over_without_retiring_primary(
    tmp_path,
) -> None:
    primary_calls = [0]

    def responder(body, index):
        if body.get("model") == "primary-model":
            primary_calls[0] += 1
            # Phase 1.1.1: the first invalid JSON is retried once on primary;
            # both attempts fail here so the client still fails over cleanly.
            if primary_calls[0] <= 2:
                return _chat_payload("not a valid json object")
            return _chat_payload(_semantic_content())
        return _chat_payload(_semantic_content())

    observations = [
        _observation("SRC-1", "想找靠谱团队做方案，预算充足"),
        _observation("SRC-2", "想找靠谱团队做方案，预算充足"),
    ]
    with MockLLMServer(responder) as server:
        store, context, spec, batch, _ = _setup(
            tmp_path, observations=observations
        )
        signals = signals_from_batch(batch)
        config = LLMJudgeConfig(
            base_url=server.base_url,
            api_key=SECRET,
            model="primary-model",
            fallback_models=("fallback-model",),
            timeout_s=5.0,
            max_attempts=2,
        )
        client = OpenAICompatibleJudgeClient(config)
        first = client.judge(signals[0], spec)
        assert first["transport"]["outcome"] == "ok"
        assert first["transport"]["model"] == "fallback-model"
        assert first["transport"]["attempts"] == 3
        assert first["transport"]["models_tried"] == [
            "primary-model",
            "fallback-model",
        ]
        assert client._retired_models == set()
        assert client.selected_model is None
        second = client.judge(signals[1], spec)
        assert second["transport"]["outcome"] == "ok"
        assert second["transport"]["model"] == "primary-model"
        assert second["transport"]["attempts"] == 1
        assert client._retired_models == set()
        assert client.selected_model == "primary-model"
        models_seen = [record["body"].get("model") for record in server.requests]
        assert models_seen == [
            "primary-model",
            "primary-model",
            "fallback-model",
            "primary-model",
        ]
        store.close()


def test_connection_level_url_error_skips_remaining_models(tmp_path) -> None:
    store, context, spec, batch, _ = _setup(tmp_path)
    signal = signals_from_batch(batch)[0]
    clock = [0.0]
    sleeps: list[float] = []

    def sleep_fn(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    class RefusedOpener:
        def __init__(self) -> None:
            self.models: list[str] = []

        def __call__(self, request, timeout=None):
            body = json.loads(request.data.decode("utf-8"))
            self.models.append(body.get("model"))
            raise urllib.error.URLError(ConnectionRefusedError("refused"))

    opener = RefusedOpener()
    client = OpenAICompatibleJudgeClient(
        LLMJudgeConfig(
            base_url="http://127.0.0.1:9/v1",
            api_key=SECRET,
            model="primary-model",
            fallback_models=("fallback-model",),
            timeout_s=5.0,
            max_attempts=2,
        ),
        opener=opener,
        clock_fn=lambda: clock[0],
        sleep_fn=sleep_fn,
    )
    receipt = client.judge(signal, spec)
    assert receipt["transport"]["outcome"] == "network_error"
    assert receipt["transport"]["error_code"] == "NETWORK_ERROR"
    assert receipt["transport"]["attempts"] == 2
    assert receipt["transport"]["models_tried"] == ["primary-model"]
    assert opener.models == ["primary-model", "primary-model"]
    assert "fallback-model" not in opener.models
    assert sleeps == [0.5]
    assert SECRET not in json.dumps(receipt)
    store.close()


def test_borderline_review_none_skip_and_enabled_second_call(tmp_path) -> None:
    borderline = _semantic_content("想找靠谱团队做方案", task_match=False, worth_following=False)
    with MockLLMServer(
        lambda body, index: _chat_payload(
            borderline if index == 0 else _semantic_content("想找靠谱团队做方案")
        )
    ) as server:
        store, context, spec, batch, _ = _setup(tmp_path / "disabled")
        client = OpenAICompatibleJudgeClient(
            LLMJudgeConfig(
                base_url=server.base_url,
                api_key=SECRET,
                model="primary-model",
                enable_borderline_review=False,
            )
        )
        signals = signals_from_batch(batch)
        assert client.review_borderline(signals[0], spec) is None
        result = judge_batch(store, spec, client, signals=signals)
        assert result["dispositions"] == {"rejected": 1}
        assert result["model_calls"] == 1
        assert len(server.requests) == 1
        assert (
            result["objects"]["xiaohongshu|post|SRC-P11B-1"]["reject_reason"]["code"]
            == "task_mismatch"
        )
        store.close()

    with MockLLMServer(
        lambda body, index: _chat_payload(
            borderline if index == 0 else _semantic_content("想找靠谱团队做方案")
        )
    ) as server:
        store, context, spec, batch, _ = _setup(tmp_path / "enabled")
        client = OpenAICompatibleJudgeClient(
            LLMJudgeConfig(
                base_url=server.base_url,
                api_key=SECRET,
                model="primary-model",
                enable_borderline_review=True,
            )
        )
        result = judge_batch(store, spec, client, signals=signals_from_batch(batch))
        assert result["dispositions"] == {"pending_review": 1}
        assert result["model_calls"] == 2
        assert len(server.requests) == 2
        store.close()


# --- 5. feedback calibration: A/B zero bias and C/D scoring ----------------+


def _lead_row(store, sid: str):
    row = store._connection.execute(
        "SELECT l.lead_id, l.content_id, l.first_batch_id, c.text "
        "FROM leads l "
        "JOIN contents c ON c.content_id = l.content_id "
        "JOIN sources s ON s.source_id = l.source_id "
        "WHERE s.stable_source_id = ?",
        (sid,),
    ).fetchone()
    assert row is not None
    return row


def _insert_decision(
    store,
    row,
    decision: str,
    *,
    actor: str = "human",
    reason_code: str = "",
    reason_text: str = "",
    note: str = "",
    batch_id: str | None = None,
) -> None:
    with store._transaction() as connection:
        connection.execute(
            "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at, "
            "scope, actor, reason_code, reason_text, batch_id, content_revision, "
            "decision_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["lead_id"],
                row["content_id"],
                decision,
                note,
                "2026-12-13T09:00:00+08:00",
                "review_only",
                actor,
                reason_code or None,
                reason_text or None,
                batch_id or row["first_batch_id"],
                "rev-1",
                "decision-ref-%d" % row["lead_id"],
            ),
        )


def _insert_delivery(
    store, row, tag: str, *, batch_id: str | None = None
) -> int:
    with store._transaction() as connection:
        cursor = connection.execute(
            "INSERT INTO deliveries(lead_id, content_id, target, delivered_at, "
            "delivery_ref, channel, message_id, batch_id, content_revision, "
            "payload_hash, workspace_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["lead_id"],
                row["content_id"],
                "table",
                "2026-12-13T09:00:00+08:00",
                "delivery-" + tag,
                "table",
                "message-" + tag,
                batch_id or row["first_batch_id"],
                "rev-1",
                "payload-" + tag,
                "alpha",
            ),
        )
        return int(cursor.lastrowid)


def _insert_feedback(
    store,
    row,
    delivery_id: int,
    reply: str,
    state: str,
    key: str,
    *,
    batch_id: str | None = None,
) -> None:
    with store._transaction() as connection:
        connection.execute(
            "INSERT INTO feedback_events(identity_key, workspace_id, client_id, "
            "delivery_ref, delivery_row_id, original_message_id, batch_id, "
            "content_revision, reply, state, recorded_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "identity-" + key,
                "alpha",
                store.context.client,
                "delivery-%d" % delivery_id,
                delivery_id,
                "message-%d" % delivery_id,
                batch_id or row["first_batch_id"],
                "rev-1",
                reply,
                state,
                "2026-12-13T09:10:00+08:00",
                "2026-12-13T09:10:00+08:00",
            ),
        )


def _calibration_case(tmp_path: Path, entries: list[tuple[str, str]]):
    observations = [_observation(sid, text) for sid, text in entries]
    store, context, spec, batch, document = _setup(
        tmp_path, observations=observations
    )
    pack = IndustryPack.from_dict(document)
    return store, context, spec, batch, pack


def _workspace_files(context) -> set[str]:
    return {
        path.relative_to(context.base_dir).as_posix()
        for path in context.base_dir.rglob("*")
        if path.is_file()
    }


def _count_rows(store, table: str) -> int:
    return int(
        store._connection.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
    )


def test_feedback_ab_progress_only_zero_bias(tmp_path) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-AB-1", "想找靠谱团队做方案，预算充足")]
    )
    row = _lead_row(store, "SRC-AB-1")
    delivery_id = _insert_delivery(store, row, "ab")
    for index in range(10):
        _insert_feedback(store, row, delivery_id, "A", "contacted", "a-%d" % index)
    for index in range(10):
        _insert_feedback(
            store, row, delivery_id, "B", "not_contacted", "b-%d" % index
        )
    _insert_decision(
        store,
        row,
        "reject",
        actor="agent",
        reason_code="agent_only",
        note="排除:代理词",
    )
    profile = build_feedback_profile(store, pack)
    assert profile["applied"] is False
    assert profile["pack_name"] == pack.name
    assert profile["workspace"] == context.workspace
    assert profile["counts"]["feedback_a_contacted"] == 10
    assert profile["counts"]["feedback_b_not_contacted"] == 10
    assert profile["counts"]["feedback_c_not_interested"] == 0
    assert profile["counts"]["feedback_d_deal"] == 0
    assert profile["counts"]["human_pass"] == 0
    assert profile["counts"]["human_reject"] == 0
    assert all(score == 0 for score in profile["service_scores"].values())
    assert sum(profile["service_scores"].values()) == 0
    assert profile["preferred_services"] == []
    assert profile["suppressed_services"] == []
    assert profile["candidate_exclude"] == []
    assert profile["screening_hints"] == []
    assert profile["reject_reason_histogram"] == {}
    assert profile["per_service"]["strategy"]["contacted"] == 10
    assert profile["per_service"]["strategy"]["not_contacted"] == 10
    assert profile["per_service"]["strategy"]["score"] == 0
    assert match_service_categories("想咨询方案", pack.service_taxonomy) == [
        "strategy"
    ]
    assert match_service_categories("完全无关", pack.service_taxonomy) == [
        "uncategorized"
    ]
    store.close()


def test_feedback_cd_and_human_review_scoring_and_positive_protection(
    tmp_path,
) -> None:
    entries = [
        ("SRC-PASS", "想找靠谱团队做方案，预算充足"),
        ("SRC-DEAL", "需要运营外包，长期合作，预算充足"),
        ("SRC-REJ1", "低价广告推广服务"),
        ("SRC-REJ2", "同行交流聚集地"),
        ("SRC-REJ3", "同行交流"),
        ("SRC-C", "广告推广方案咨询"),
    ]
    store, context, spec, batch, pack = _calibration_case(tmp_path, entries)
    pass_row = _lead_row(store, "SRC-PASS")
    deal_row = _lead_row(store, "SRC-DEAL")
    rej1_row = _lead_row(store, "SRC-REJ1")
    rej2_row = _lead_row(store, "SRC-REJ2")
    rej3_row = _lead_row(store, "SRC-REJ3")
    c_row = _lead_row(store, "SRC-C")
    _insert_decision(store, pass_row, "pass")
    _insert_decision(
        store,
        rej1_row,
        "reject",
        reason_code="ad_like",
        reason_text="广告引流",
        note="排除:低价,方案,运营",
    )
    _insert_decision(
        store,
        rej2_row,
        "reject",
        reason_code="peer_only",
        reason_text="只接同行",
        note="exclude:同行",
    )
    _insert_decision(
        store,
        rej3_row,
        "reject",
        reason_code="peer_only",
        reason_text="只接同行",
        note="排除：测试词、另一词",
    )
    deal_delivery = _insert_delivery(store, deal_row, "deal")
    _insert_feedback(store, deal_row, deal_delivery, "D", "deal", "deal-1")
    c_delivery = _insert_delivery(store, c_row, "c")
    _insert_feedback(store, c_row, c_delivery, "C", "not_interested", "c-1")

    profile = build_feedback_profile(store, pack)
    assert profile["applied"] is False
    assert profile["counts"] == {
        "human_pass": 1,
        "human_reject": 3,
        "feedback_a_contacted": 0,
        "feedback_b_not_contacted": 0,
        "feedback_c_not_interested": 1,
        "feedback_d_deal": 1,
    }
    assert profile["service_scores"]["operations"] == 5
    assert profile["service_scores"]["strategy"] == -1
    # Phase 1.1.1: the structural ad_like rejection no longer penalizes
    # paid_ads; only the C feedback (-3) applies.
    assert profile["service_scores"]["paid_ads"] == -3
    assert profile["preferred_services"] == ["operations"]
    assert profile["suppressed_services"] == []
    assert "strategy" not in profile["suppressed_services"]
    excludes = profile["candidate_exclude"]
    assert "低价" in excludes
    assert "只接同行" not in excludes
    assert "测试词" in excludes
    assert "另一词" in excludes
    assert "方案" not in excludes
    assert "运营" not in excludes
    assert profile["reject_reason_histogram"] == {"ad_like": 1, "peer_only": 2}
    hints = profile["screening_hints"]
    assert hints
    joined = " ".join(hints)
    assert "只接同行" in joined
    assert "ad_like" not in joined
    assert "peer_only" not in joined
    assert "不感兴趣" in joined

    strict = build_feedback_profile(store, pack, min_exclude_count=3)
    assert "只接同行" not in strict["candidate_exclude"]
    assert "低价" in strict["candidate_exclude"]
    store.close()


# --- 6. human-in-the-loop gate, atomic override and pack reload ----------


def _prefilter_signal(text: str) -> LeadSignal:
    return LeadSignal(
        locator=SourceLocator("xiaohongshu", "post", "SRC-PREF-1"),
        canonical_url="https://example.invalid/xhs/post/SRC-PREF-1",
        text=text,
        author_id="sample_author",
        author_display="SAMPLE AUTHOR",
        published_at="2026-12-10T10:00:00+08:00",
        observed_at="2026-12-13T08:00:00+08:00",
        city="SAMPLE-CITY-A",
        parent_stable_source_id=None,
        extended={},
        driver_id="sim-x",
        observation_id="obs-pref-1",
    )


def test_calibration_gate_preview_override_and_registry_roundtrip(
    tmp_path,
) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-1", "想找靠谱团队做方案，预算充足")]
    )
    registry = PackRegistry(context)
    original_pack = registry.load(pack.name, pack.version)
    original_fingerprint = original_pack.rules_fingerprint
    assert original_pack.feedback_exclude == ()
    assert original_pack.feedback_hints == ("优先保留明确写明预算的帖子",)
    empty = load_feedback_override(context, pack.name)
    assert empty["feedback_exclude"] == []
    assert empty["feedback_hints"] == []

    files_before = _workspace_files(context)
    profile = build_feedback_profile(store, pack)
    assert profile["applied"] is False
    assert _workspace_files(context) == files_before
    assert registry.load(pack.name, pack.version).rules_fingerprint == original_fingerprint

    for bad_actor in ("agent", "", "system", None):
        with pytest.raises(FeedbackCalibrationDenied) as caught:
            apply_feedback_calibration(
                store,
                pack.name,
                actor=bad_actor,
                confirm=True,
                feedback_exclude=["低价"],
            )
        assert isinstance(caught.value, FeedbackCalibrationError)
        assert caught.value.code == "feedback_calibration_denied"
        assert "human_actor_required" in str(caught.value)

    override_path = (
        context.base_dir / "config" / "feedback_overrides" / (pack.name + ".json")
    )
    assert not override_path.exists()

    preview = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=False,
        profile={
            "pack_name": pack.name,
            "workspace": context.workspace,
            "client": context.client,
            "candidate_exclude": ["低价", "低价"],
            "screening_hints": ["人工提示", "人工提示"],
        },
    )
    assert preview == {
        "applied": False,
        "preview": True,
        "pack_name": pack.name,
        "workspace": context.workspace,
        "feedback_exclude": ["低价"],
        "feedback_hints": ["人工提示"],
    }
    assert not override_path.exists()
    assert registry.load(pack.name, pack.version).rules_fingerprint == original_fingerprint
    with pytest.raises(FeedbackCalibrationError):
        apply_feedback_calibration(
            store,
            pack.name,
            actor="human",
            confirm=False,
            feedback_exclude=["   "],
        )

    tables = ("decisions", "authorizations", "delivery_tasks", "deliveries")
    counts_before = {table: _count_rows(store, table) for table in tables}
    applied = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        feedback_exclude=["低价", "低价"],
        feedback_hints=["人工提示", "人工提示"],
    )
    assert applied["applied"] is True
    assert applied["pack_name"] == pack.name
    assert applied["workspace"] == context.workspace
    assert applied["path"] == str(override_path)
    assert applied["feedback_exclude"] == ["低价"]
    assert applied["feedback_hints"] == ["人工提示"]
    assert applied["confirmed_by"] == "human"
    assert isinstance(applied["confirmed_at"], str) and applied["confirmed_at"]
    assert override_path.is_file()
    override_dir = override_path.parent
    assert sorted(path.name for path in override_dir.iterdir()) == [
        pack.name + ".json"
    ]
    files_after = _workspace_files(context)
    assert files_after - files_before == {
        "config/feedback_overrides/%s.json" % pack.name
    }
    assert {table: _count_rows(store, table) for table in tables} == counts_before
    assert _count_rows(store, "decisions") == 0
    assert _count_rows(store, "authorizations") == 0
    assert _count_rows(store, "delivery_tasks") == 0

    updated_pack = registry.load(pack.name, pack.version)
    assert updated_pack.feedback_exclude == ("低价",)
    assert updated_pack.feedback_hints == (
        "优先保留明确写明预算的帖子",
        "人工提示",
    )
    assert updated_pack.rules_fingerprint != original_fingerprint
    task = {
        "task_id": "task-p11b",
        "workspace_id": "alpha",
        "client_id": "client_alpha",
        "platforms": ["xiaohongshu"],
        "pack": {"name": pack.name, "version": pack.version},
        "city": "SAMPLE-CITY-A",
    }
    updated_spec = load_spec(task, updated_pack)
    blocked = prefilter_list_item(updated_spec, _prefilter_signal("低价方案咨询"))
    assert blocked is not None
    assert blocked.code == "feedback_excluded"
    assert "人工提示" in build_judge_system_prompt(updated_spec)

    merged = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        feedback_exclude=["新增词"],
        feedback_hints=["第二条提示"],
        merge_existing=True,
    )
    assert merged["feedback_exclude"] == ["低价", "新增词"]
    assert merged["feedback_hints"] == ["人工提示", "第二条提示"]
    loaded = load_feedback_override(context, pack.name)
    assert loaded["feedback_exclude"] == ["低价", "新增词"]
    assert loaded["feedback_hints"] == ["人工提示", "第二条提示"]

    replaced = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        feedback_exclude=["覆盖词"],
        feedback_hints=[],
        merge_existing=False,
    )
    assert replaced["feedback_exclude"] == ["覆盖词"]
    assert replaced["feedback_hints"] == []
    final_pack = registry.load(pack.name, pack.version)
    assert final_pack.feedback_exclude == ("覆盖词",)
    assert final_pack.feedback_hints == ("优先保留明确写明预算的帖子",)
    store.close()


# --- 7. cross-client, cross-pack and traversal isolation ------------------


def test_cross_client_cross_pack_isolation_and_traversal_refused(
    tmp_path,
) -> None:
    root = tmp_path / "agency"
    alpha_context = open_workspace(root, "client_alpha")
    beta_context = open_workspace(root, "client_beta")
    pack_a = _pack_doc("pack_a")
    pack_b = _pack_doc("pack_b")
    write_pack(alpha_context, pack_a)
    write_pack(alpha_context, pack_b)
    write_pack(beta_context, pack_a)
    write_pack(beta_context, pack_b)
    builtin_dir = tmp_path / "builtin"
    builtin_dir.mkdir()
    pack_c = _pack_doc("pack_c")
    (builtin_dir / "pack_c").mkdir()
    builtin_c_path = builtin_dir / "pack_c" / "1.0.0.json"
    builtin_c_path.write_text(
        json.dumps(pack_c, ensure_ascii=False), encoding="utf-8"
    )
    builtin_bytes = builtin_c_path.read_bytes()

    alpha_store = open_store(root, "client_alpha")
    beta_store = open_store(root, "client_beta")
    alpha_registry = PackRegistry(alpha_context, builtin_packs_dir=builtin_dir)
    beta_registry = PackRegistry(beta_context, builtin_packs_dir=builtin_dir)

    alpha_a_before = alpha_registry.load("pack_a", "1.0.0").rules_fingerprint
    alpha_b_before = alpha_registry.load("pack_b", "1.0.0").rules_fingerprint
    beta_a_before = beta_registry.load("pack_a", "1.0.0").rules_fingerprint
    beta_b_before = beta_registry.load("pack_b", "1.0.0").rules_fingerprint
    builtin_c_before = alpha_registry.load("pack_c", "1.0.0").rules_fingerprint

    result = apply_feedback_calibration(
        alpha_store,
        "pack_a",
        actor="human",
        confirm=True,
        feedback_exclude=["黑名单词"],
        feedback_hints=["人工提示"],
    )
    assert result["applied"] is True
    assert result["workspace"] == alpha_context.workspace
    alpha_a_after = alpha_registry.load("pack_a", "1.0.0")
    assert alpha_a_after.rules_fingerprint != alpha_a_before
    assert alpha_a_after.feedback_exclude == ("黑名单词",)
    assert "人工提示" in alpha_a_after.feedback_hints
    assert alpha_registry.load("pack_b", "1.0.0").rules_fingerprint == alpha_b_before
    assert alpha_registry.load("pack_b", "1.0.0").feedback_exclude == ()
    beta_a_after = beta_registry.load("pack_a", "1.0.0")
    assert beta_a_after.rules_fingerprint == beta_a_before
    assert beta_a_after.feedback_exclude == ()
    assert beta_a_after.feedback_hints == ("优先保留明确写明预算的帖子",)
    assert (
        beta_registry.load("pack_b", "1.0.0").rules_fingerprint == beta_b_before
    )
    assert (
        alpha_registry.load("pack_c", "1.0.0").rules_fingerprint == builtin_c_before
    )
    assert builtin_c_path.read_bytes() == builtin_bytes
    assert not (
        beta_context.base_dir
        / "config"
        / "feedback_overrides"
        / "pack_a.json"
    ).exists()

    with pytest.raises(InvalidPack):
        apply_feedback_calibration(
            alpha_store,
            "../other",
            actor="human",
            confirm=True,
            feedback_exclude=["非法"],
        )
    with pytest.raises(InvalidPack):
        load_feedback_override(alpha_context, "../other")
    assert not (root / "workspaces" / "clients" / "other").exists()

    task_a = {
        "task_id": "task-pack-a",
        "workspace_id": "alpha",
        "client_id": "client_alpha",
        "platforms": ["xiaohongshu"],
        "pack": {"name": "pack_a", "version": "1.0.0"},
        "city": "SAMPLE-CITY-A",
    }
    task_b = {
        "task_id": "task-pack-b",
        "workspace_id": "alpha",
        "client_id": "client_alpha",
        "platforms": ["xiaohongshu"],
        "pack": {"name": "pack_b", "version": "1.0.0"},
        "city": "SAMPLE-CITY-A",
    }
    alpha_store.bind_task("task-pack-a", "alpha")
    alpha_store.bind_task("task-pack-b", "alpha")
    batch_a = {
        "batch_id": "batch-pack-a",
        "run_at": "2026-12-13T08:00:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {
            "pack": "pack_a@1.0.0",
            "city": "SAMPLE-CITY-A",
            "time_window_days": 30,
        },
        "observations": [
            _observation("SRC-A1", "想找靠谱团队做方案，预算充足")
        ],
    }
    batch_b = {
        "batch_id": "batch-pack-b",
        "run_at": "2026-12-13T08:00:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {
            "pack": "pack_b@1.0.0",
            "city": "SAMPLE-CITY-A",
            "time_window_days": 30,
        },
        "observations": [
            _observation("SRC-B1", "想找靠谱团队做方案，预算充足")
        ],
    }
    ingest(alpha_store, task_a, batch_a)
    ingest(alpha_store, task_b, batch_b)
    _insert_decision(alpha_store, _lead_row(alpha_store, "SRC-A1"), "pass")
    _insert_decision(
        alpha_store,
        _lead_row(alpha_store, "SRC-B1"),
        "reject",
        reason_code="other_pack",
        note="排除:跨包词",
    )
    profile_a = build_feedback_profile(alpha_store, IndustryPack.from_dict(pack_a))
    assert profile_a["counts"]["human_pass"] == 1
    assert profile_a["counts"]["human_reject"] == 0
    assert profile_a["candidate_exclude"] == []
    profile_b = build_feedback_profile(alpha_store, IndustryPack.from_dict(pack_b))
    assert profile_b["counts"]["human_pass"] == 0
    assert profile_b["counts"]["human_reject"] == 1
    assert profile_b["candidate_exclude"] == ["跨包词"]

    beta_task = {
        "task_id": "task-beta-a",
        "workspace_id": "alpha",
        "client_id": "client_beta",
        "platforms": ["xiaohongshu"],
        "pack": {"name": "pack_a", "version": "1.0.0"},
        "city": "SAMPLE-CITY-A",
    }
    beta_store.bind_task("task-beta-a", "alpha")
    beta_batch = {
        "batch_id": "batch-beta-a",
        "run_at": "2026-12-13T08:00:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {
            "pack": "pack_a@1.0.0",
            "city": "SAMPLE-CITY-A",
            "time_window_days": 30,
        },
        "observations": [
            _observation("SRC-BETA1", "想找靠谱团队做方案，预算充足")
        ],
    }
    ingest(beta_store, beta_task, beta_batch)
    _insert_decision(beta_store, _lead_row(beta_store, "SRC-BETA1"), "pass")
    alpha_profile_after_beta = build_feedback_profile(
        alpha_store, IndustryPack.from_dict(pack_a)
    )
    assert alpha_profile_after_beta["counts"]["human_pass"] == 1
    beta_profile = build_feedback_profile(
        beta_store, IndustryPack.from_dict(pack_a)
    )
    assert beta_profile["counts"]["human_pass"] == 1
    alpha_store.close()
    beta_store.close()


# --- 8. rework 1.1B regression tests (6 blockers + 5 P2 items) -------------


def _make_directory_link(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
        return
    os.symlink(target, link, target_is_directory=True)


def _remove_directory_link(link: Path) -> None:
    try:
        os.rmdir(link)
    except OSError:
        try:
            os.unlink(link)
        except OSError:
            pass


def test_profile_scope_mismatch_refused_before_preview_or_write(tmp_path) -> None:
    store_alpha, context_alpha, spec_alpha, batch_alpha, doc_alpha = _setup(
        tmp_path, pack_doc=_pack_doc("shared")
    )
    profile_alpha = build_feedback_profile(
        store_alpha, IndustryPack.from_dict(doc_alpha)
    )
    assert profile_alpha["pack_name"] == "shared"
    assert profile_alpha["workspace"] == context_alpha.workspace
    assert profile_alpha["client"] == context_alpha.client

    root = tmp_path / "instance"
    context_beta = open_workspace(root, "client_beta")
    write_pack(context_beta, _pack_doc("shared"))
    write_pack(context_beta, _pack_doc("beta_pack"))
    store_beta = open_store(root, "client_beta")
    beta_override_dir = context_beta.base_dir / "config" / "feedback_overrides"

    for profile_value, target_name in (
        (profile_alpha, "beta_pack"),
        (profile_alpha, "shared"),
        ("not-a-mapping", "shared"),
        (
            {
                "pack_name": "shared",
                "workspace": context_beta.workspace,
                "candidate_exclude": ["跨租户"],
            },
            "shared",
        ),
        (
            {
                "pack_name": "shared",
                "workspace": context_beta.workspace,
                "client": context_alpha.client,
                "candidate_exclude": ["跨租户"],
            },
            "shared",
        ),
    ):
        for confirm in (False, True):
            with pytest.raises(FeedbackCalibrationError) as caught:
                apply_feedback_calibration(
                    store_beta,
                    target_name,
                    actor="human",
                    confirm=confirm,
                    profile=profile_value,
                )
            assert "profile_scope_mismatch" in str(caught.value)
    assert not beta_override_dir.exists()

    profile_beta = build_feedback_profile(
        store_beta, IndustryPack.from_dict(_pack_doc("shared"))
    )
    preview = apply_feedback_calibration(
        store_beta,
        "shared",
        actor="human",
        confirm=False,
        profile=profile_beta,
    )
    assert preview["applied"] is False
    assert preview["preview"] is True
    assert preview["workspace"] == context_beta.workspace
    assert not beta_override_dir.exists()
    store_alpha.close()
    store_beta.close()


def test_from_env_file_rejects_ancestor_directory_link(tmp_path) -> None:
    victim = tmp_path / "victim"
    victim.mkdir()
    env_path = victim / "judge.env"
    env_path.write_text(
        "DEEPSALE_LLM_BASE_URL=http://127.0.0.1:9000/v1\n"
        + "DEEPSALE_LLM_API_KEY="
        + SECRET
        + "\nDEEPSALE_LLM_MODEL=model-a\n",
        encoding="utf-8",
    )
    link = tmp_path / "linked_dir"
    _make_directory_link(link, victim)
    try:
        with pytest.raises(LLMConfigError) as caught:
            LLMJudgeConfig.from_env_file(link / "judge.env")
        assert SECRET not in str(caught.value)
    finally:
        _remove_directory_link(link)


def test_base_url_rejects_userinfo_query_fragment_without_echo() -> None:
    urls = [
        "https://user:" + SECRET + "@example.invalid/v1",
        "https://user@example.invalid/v1",
        "https://example.invalid/v1?api_key=" + SECRET,
        "https://example.invalid/v1#" + SECRET,
        "http://user:pass@127.0.0.1:9000/v1",
    ]
    for url in urls:
        with pytest.raises(LLMConfigError) as caught:
            LLMJudgeConfig(base_url=url, api_key=SECRET, model="model-a")
        assert SECRET not in str(caught.value)
        assert "pass" not in str(caught.value)
        assert "example.invalid" not in str(caught.value)


def test_reserved_port_8520_blocks_loopback_variants() -> None:
    hosts = [
        "[::]",
        "[0:0:0:0:0:0:0:1]",
        "[::ffff:127.0.0.1]",
        "foo.localhost",
        "localhost.",
        "LOCALHOST",
        "2130706433",
        "0x7f000001",
        "0177.0.0.1",
        "127.1",
    ]
    for host in hosts:
        with pytest.raises(LLMConfigError) as caught:
            LLMJudgeConfig(
                base_url="http://%s:8520/v1" % host,
                api_key=SECRET,
                model="model-a",
            )
        assert "8520" in str(caught.value)
        assert SECRET not in str(caught.value)
    allowed = LLMJudgeConfig(
        base_url="http://[2001:db8::1]:8520/v1",
        api_key=SECRET,
        model="model-a",
    )
    assert allowed.base_url == "http://[2001:db8::1]:8520/v1"


def test_decisions_and_feedback_respect_batch_id_on_reobserved_lead(
    tmp_path,
) -> None:
    store, context, spec, batch_alpha, doc_alpha = _setup(
        tmp_path,
        pack_doc=_pack_doc("pack_alpha"),
        observations=[
            _observation("SRC-REOBS", "想找靠谱团队做方案，预算充足")
        ],
    )
    write_pack(context, _pack_doc("pack_beta"))
    task_beta = {
        "task_id": "task-beta",
        "workspace_id": "alpha",
        "client_id": "client_alpha",
        "platforms": ["xiaohongshu"],
        "pack": {"name": "pack_beta", "version": "1.0.0"},
        "city": "SAMPLE-CITY-A",
    }
    store.bind_task("task-beta", "alpha")
    batch_beta_doc = {
        "batch_id": "batch-beta",
        "run_at": "2026-12-13T08:00:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {
            "pack": "pack_beta@1.0.0",
            "city": "SAMPLE-CITY-A",
            "time_window_days": 30,
        },
        "observations": [
            _observation("SRC-OTHER", "想找靠谱团队做方案，预算充足")
        ],
    }
    ingest(store, task_beta, batch_beta_doc)
    row = _lead_row(store, "SRC-REOBS")
    _insert_decision(
        store,
        row,
        "reject",
        reason_code="beta_reason",
        note="排除:改派词",
        batch_id="batch-beta",
    )
    delivery_id = _insert_delivery(
        store, row, "reobs", batch_id="batch-beta"
    )
    _insert_feedback(
        store,
        row,
        delivery_id,
        "D",
        "deal",
        "reobs-deal",
        batch_id="batch-beta",
    )
    profile_alpha = build_feedback_profile(
        store, IndustryPack.from_dict(doc_alpha)
    )
    profile_beta = build_feedback_profile(
        store, IndustryPack.from_dict(_pack_doc("pack_beta"))
    )
    assert profile_alpha["counts"]["human_reject"] == 0
    assert profile_alpha["counts"]["feedback_d_deal"] == 0
    assert profile_alpha["candidate_exclude"] == []
    assert profile_beta["counts"]["human_reject"] == 1
    assert profile_beta["counts"]["feedback_d_deal"] == 1
    assert "改派词" in profile_beta["candidate_exclude"]
    store.close()


def test_extended_json_author_text_matching_and_positive_protection(
    tmp_path,
) -> None:
    observations = [
        _observation(
            "SRC-POS",
            "想找靠谱团队",
            extended={
                "title": "广告推广方案咨询",
                "body": "保护词正文",
                "cover_text": "保护词封面",
            },
        ),
        _observation(
            "SRC-REJ",
            "普通文本",
            extended={"full_text": "其他内容"},
        ),
        _observation(
            "SRC-C",
            "普通文本",
            extended={
                "title": "普通标题",
                "cover": "普通封面",
                "bystander_comments": ["广告推广方案咨询"],
            },
        ),
    ]
    store, context, spec, batch, document = _setup(
        tmp_path, observations=observations
    )
    pack = IndustryPack.from_dict(document)
    _insert_decision(store, _lead_row(store, "SRC-POS"), "pass")
    _insert_decision(
        store,
        _lead_row(store, "SRC-REJ"),
        "reject",
        reason_code="r1",
        note="排除:保护词,保留词",
    )
    c_row = _lead_row(store, "SRC-C")
    c_delivery = _insert_delivery(store, c_row, "c-ext")
    _insert_feedback(store, c_row, c_delivery, "C", "not_interested", "c-ext-1")
    profile = build_feedback_profile(store, pack)
    assert profile["service_scores"]["paid_ads"] == 2
    assert profile["service_scores"]["strategy"] == 2
    assert "保护词" not in profile["candidate_exclude"]
    assert "保留词" in profile["candidate_exclude"]
    assert profile["counts"]["feedback_c_not_interested"] == 1
    store.close()


def test_reserved_windows_device_pack_names_rejected_before_preview(
    tmp_path,
) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-DEV", "想找靠谱团队做方案，预算充足")]
    )
    for bad_name in (
        "con",
        "prn",
        "aux",
        "nul",
        "COM1",
        "com9",
        "LPT1",
        "lpt9",
        "con.json",
    ):
        with pytest.raises(InvalidPack):
            apply_feedback_calibration(
                store,
                bad_name,
                actor="human",
                confirm=False,
                feedback_exclude=["非法"],
            )
        with pytest.raises(InvalidPack):
            load_feedback_override(context, bad_name)
    preview = apply_feedback_calibration(
        store,
        "console",
        actor="human",
        confirm=False,
        feedback_exclude=["正常词"],
    )
    assert preview["applied"] is False
    assert not (context.base_dir / "config" / "feedback_overrides").exists()
    store.close()


def test_confirm_must_be_bool_gate(tmp_path) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-CONF", "想找靠谱团队做方案，预算充足")]
    )
    for bad_confirm in ("true", 1, 0, None, [], {"a": 1}, 1.0):
        with pytest.raises(FeedbackCalibrationDenied) as caught:
            apply_feedback_calibration(
                store, pack.name, actor="human", confirm=bad_confirm
            )
        assert "confirm_must_be_bool" in str(caught.value)
        assert caught.value.code == "feedback_calibration_denied"
    assert not (context.base_dir / "config" / "feedback_overrides").exists()
    store.close()


def test_parse_judge_json_rejects_arrays_scalars_and_constants() -> None:
    rejected = [
        '[{"task_match": true}]',
        "```json\n[{\"task_match\": true}]\n```",
        '[{"task_match": true}] trailing',
        "123",
        "true",
        "false",
        "null",
        '"text"',
        '{"confidence": NaN}',
        '{"x": Infinity}',
        '{"x": -Infinity}',
        "NaN",
        "Infinity",
        "-Infinity",
    ]
    for text in rejected:
        assert parse_judge_json(text) is None, text
    assert parse_judge_json('{"task_match": true}') == {"task_match": True}
    assert parse_judge_json("prefix {\"task_match\": true} suffix") == {
        "task_match": True
    }


def test_deadline_exhausted_error_emitted_at_most_once(tmp_path) -> None:
    store, context, spec, batch, _ = _setup(tmp_path)
    signal = signals_from_batch(batch)[0]
    calls = [0]

    def clock_fn() -> float:
        calls[0] += 1
        return 0.0 if calls[0] == 1 else 100.0

    def opener(request, timeout=None):
        raise AssertionError("opener must not be called after deadline")

    client = OpenAICompatibleJudgeClient(
        LLMJudgeConfig(
            base_url="http://127.0.0.1:9/v1",
            api_key=SECRET,
            model="primary-model",
            fallback_models=("fallback-model",),
            timeout_s=1.0,
            max_attempts=2,
        ),
        opener=opener,
        clock_fn=clock_fn,
        sleep_fn=lambda seconds: None,
    )
    receipt = client.judge(signal, spec)
    assert receipt["transport"]["outcome"] == "timeout"
    assert receipt["transport"]["attempts"] == 0
    assert receipt["transport"]["models_tried"] == []
    assert receipt["transport"]["errors"].count("deadline_exhausted") == 1
    store.close()


def test_from_workspace_invalid_utf8_secrets_wrapped_as_llm_config_error(
    tmp_path,
) -> None:
    context = open_workspace(tmp_path / "ws_bad_utf8")
    context.secrets_path.write_bytes(b"\xff\xfe\xfa\x00bad")
    with pytest.raises(LLMConfigError) as caught:
        LLMJudgeConfig.from_workspace(context)
    assert SECRET not in str(caught.value)
