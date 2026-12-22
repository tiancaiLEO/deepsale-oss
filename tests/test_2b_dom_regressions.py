"""2B DOM harvesting regressions: footer-heavy VOM, bare result links, dynamic render."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepsale.drivers import xhs_bsk as bsk
from deepsale.gates import RiskGuard
from deepsale.workspace import WorkspaceContext
from p2b_harness import (
    AUTHOR_A,
    AUTHOR_B,
    NOTE_A,
    NOTE_B,
    TOKEN_MARK,
    FakeBsk,
    bsk_secrets_lines,
    make_bsk_home,
)

FOOTER_LABELS = [
    "关于我们",
    "用户协议",
    "隐私政策",
    "社区规范",
    "帮助中心",
    "客服中心",
    "招聘",
    "举报",
    "侵权投诉",
    "营业执照",
    "联系我们",
    "下载APP",
    "开放平台",
    "商家合作",
    "品牌合作",
    "创作者服务",
    "审核规则",
    "少年守护",
    "无障碍",
    "算法说明",
    "网站地图",
    "开发者",
    "广告服务",
    "设置偏好",
    "Cookie",
    "条款",
    "安全中心",
    "反馈建议",
    "社区公约",
    "数据说明",
]


class DomFakeBsk(FakeBsk):
    def __init__(
        self,
        *,
        dynamic: bool = False,
        read_page_url_override: str | None = None,
        stop_after_first_read=None,
        href_overrides: dict | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.dynamic = dynamic
        self.phase = 0 if dynamic else 1
        self.read_page_url_override = read_page_url_override
        self.stop_after_first_read = stop_after_first_read
        self.href_overrides = dict(href_overrides or {})
        self._read_ref_calls = 0

    def footer_lines(self) -> list[str]:
        return [
            '@e%d link "%s"' % (index + 1, label)
            for index, label in enumerate(FOOTER_LABELS)
        ]

    def result_lines(self) -> list[str]:
        return [
            '@e42 link "作者"',
            '@e43 button "关注"',
            "@e44 link",
            '@e45 link "标题（含平台/广告等字样）"',
            '@e46 link "作者"',
        ]

    def search_vom_text(self) -> str:
        lines = list(self.footer_lines())
        if self.phase >= 1:
            lines.extend(self.result_lines())
        return "\n".join(lines)

    def _href_for_ref(self, ref: str) -> str:
        if ref in self.href_overrides:
            return self.href_overrides[ref]
        if ref in ("@e42", "@e46"):
            return "/user/profile/%s?%s=1" % (AUTHOR_B, self.token)
        if ref == "@e44":
            return "https://www.xiaohongshu.com/search_result/%s?%s=1" % (
                NOTE_A,
                self.token,
            )
        if ref == "@e45":
            return "https://www.xiaohongshu.com/search_result/%s?%s=1" % (
                NOTE_B,
                self.token,
            )
        return "/about?%s=1" % self.token

    def __call__(self, argv, *args):
        if (
            argv[1] == "sync"
            and self.dynamic
            and self.session_opened
            and self.page_kind == "search"
        ):
            self.phase = 1
            self._next_observation()
        result = super().__call__(argv, *args)
        if result.returncode == 0 and argv[1] == "read" and "--ref" in argv:
            self._read_ref_calls += 1
            payload = json.loads(result.stdout)
            if self.read_page_url_override:
                payload["page_url"] = self.read_page_url_override
                payload["frame_url"] = self.read_page_url_override
                result = self._ok(payload)
            if self._read_ref_calls == 1 and self.stop_after_first_read is not None:
                self.stop_after_first_read.set()
        return result


def _workspace(tmp_path: Path, *, extra=None, **cfg):
    root = tmp_path / "inst"
    context = WorkspaceContext.open(
        root, mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(tmp_path)
    context.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(home, extra=extra, **cfg)) + "\n",
        encoding="utf-8",
    )
    return context


def _driver(context, fake, **kwargs):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner, **kwargs)


def _read_ref_calls(fake):
    return [
        call["argv"][call["argv"].index("--ref") + 1]
        for call in fake.calls
        if call["argv"][0] == "read" and "--ref" in call["argv"]
    ]


def test_bsk_footer_heavy_vom_uses_bare_result_link_without_reading_footer(tmp_path):
    context = _workspace(
        tmp_path / "footer",
        extra=["DEEPSALE_BSK_MAX_LINK_READS=24", "DEEPSALE_BSK_MAX_SETTLE_STEPS=2"],
        max_total_loads=10,
    )
    fake = DomFakeBsk()
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A, NOTE_B]
    assert notes[0]["title"] == "标题（含平台/广告等字样）"
    read_refs = _read_ref_calls(fake)
    assert read_refs[:2] == ["@e44", "@e45"]
    assert len(read_refs) <= 24 and len(read_refs) == len(set(read_refs))
    assert set(driver._search_candidates) == {NOTE_A, NOTE_B}
    assert not any(call["argv"][0] == "click" for call in fake.calls)
    assert driver.loads_used == 1

    fetched = driver.fetch_note(NOTE_A)
    assert fetched["note"]["note_id"] == NOTE_A
    assert fetched["note"]["title"] == "设计需求"
    assert RiskGuard(context).walled() is False
    click_calls = [call for call in fake.calls if call["argv"][0] == "click"]
    assert len(click_calls) == 1 and click_calls[0]["argv"][1] == "@e44"
    assert driver.loads_used == 2
    assert TOKEN_MARK not in json.dumps(fake.calls, ensure_ascii=False)


def test_bsk_dynamic_render_finds_tail_bare_link_with_fresh_context_and_budget(
    tmp_path,
):
    context = _workspace(
        tmp_path / "dynamic",
        extra=["DEEPSALE_BSK_MAX_LINK_READS=32", "DEEPSALE_BSK_MAX_SETTLE_STEPS=2"],
        max_total_loads=10,
    )
    fake = DomFakeBsk(dynamic=True)
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A, NOTE_B]
    read_refs = _read_ref_calls(fake)
    assert len(read_refs) <= 32
    assert len(read_refs) == len(set(read_refs))
    assert read_refs[-2:] == ["@e44", "@e45"]
    assert not any(ref in ("@e42", "@e43", "@e46") for ref in read_refs)
    assert fake.commands().count("open") == 1
    assert fake.commands().count("sync") >= 2
    assert not any(call["argv"][0] == "click" for call in fake.calls)

    candidate = driver._search_candidates[NOTE_A]
    fresh_context = fake.context_id
    fresh_observation = fake.observation_id
    assert candidate["ref"] == "@e44"
    assert candidate["context_id"] == fresh_context
    assert candidate["observation_id"] == fresh_observation
    fetched = driver.fetch_note(NOTE_A)
    assert fetched["note"]["note_id"] == NOTE_A
    click = next(call for call in fake.calls if call["argv"][0] == "click")
    assert click["argv"][1] == "@e44"
    assert click["argv"][click["argv"].index("--context") + 1] == fresh_context
    assert click["argv"][click["argv"].index("--observation") + 1] == fresh_observation


def test_bsk_adjacent_result_link_used_when_bare_link_is_not_a_note(tmp_path):
    context = _workspace(
        tmp_path / "adjacent",
        extra=["DEEPSALE_BSK_MAX_LINK_READS=24"],
        max_total_loads=10,
    )
    fake = DomFakeBsk(
        note_id=NOTE_B,
        href_overrides={"@e44": "/about?%s=1" % TOKEN_MARK},
    )
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_B]
    read_refs = _read_ref_calls(fake)
    assert read_refs[:4] == ["@e44", "@e45", "@e42", "@e46"]
    assert "@e30" in read_refs
    assert len(read_refs) <= 24 and len(read_refs) == len(set(read_refs))
    assert set(driver._search_candidates) == {NOTE_B}
    assert not any(call["argv"][0] == "click" for call in fake.calls)
    fetched = driver.fetch_note(NOTE_B)
    assert fetched["note"]["note_id"] == NOTE_B
    click = next(call for call in fake.calls if call["argv"][0] == "click")
    assert click["argv"][1] == "@e45"


def test_bsk_bare_link_read_identity_mismatch_walls_before_click(tmp_path):
    context = _workspace(
        tmp_path / "identity",
        extra=["DEEPSALE_BSK_MAX_LINK_READS=24"],
        max_total_loads=10,
    )
    fake = DomFakeBsk(
        read_page_url_override="https://www.xiaohongshu.com/explore/%s" % NOTE_B
    )
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "page_identity_changed"
    assert RiskGuard(context).walled() is True
    assert _read_ref_calls(fake) == ["@e44"]
    assert not any(call["argv"][0] == "click" for call in fake.calls)
    assert driver.loads_used == 1


def test_bsk_stop_after_verified_read_prevents_candidate_and_click(tmp_path):
    import threading

    context = _workspace(
        tmp_path / "stop",
        extra=["DEEPSALE_BSK_MAX_LINK_READS=24"],
        max_total_loads=10,
    )
    stop = threading.Event()
    fake = DomFakeBsk(stop_after_first_read=stop)
    driver = _driver(context, fake, should_stop=stop.is_set)
    with pytest.raises(bsk.BskBlocked) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "stopped"
    assert _read_ref_calls(fake) == ["@e44"]
    assert not any(call["argv"][0] == "click" for call in fake.calls)
    assert driver._search_candidates == {}
