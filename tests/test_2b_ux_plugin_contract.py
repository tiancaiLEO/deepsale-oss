"""Static contract of the sidebar UX fixes D2/D3/D4/D5/D6/D7/D8/D9."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _texts() -> tuple[str, str]:
    source = (REPO / "plugin" / "src" / "client" / "index.js").read_text(
        encoding="utf-8"
    ).replace("\r\n", "\n")
    built = (REPO / "plugin" / "lib" / "client.js").read_text(encoding="utf-8")
    return source, built


def test_plugin_ux_markers_and_built_sync() -> None:
    source, built = _texts()
    assert source.strip() in built
    for marker in (
        "['未判定/中止', funnel.unresolved || 0]",
        "口径：总线索 = 待审核 + 待重判 + 未判定/中止 + 自动拒绝 + 已通过 + 人工拒绝；待推送为「已通过」中尚未交付的子集。",
        "{ value: 'unresolved', label: '未判定/中止' }",
        "已计入本包拒因直方图",
        "goto-tuning-",
        "查看调词与偏好",
        "min_tuning_count",
        "当前拒因直方图：",
        "同类拒因满 ",
        "push-withdraw-",
        "取消/撤出待推送",
        "sidebar_withdraw",
        "不会发生任何外发",
        "提示：目标中的逗号、顿号或斜杠（/）会拆分为多个独立查询词。",
        "selectedPackKey",
        "onSelectPackKey",
        "nextStopNotice",
        "refreshAll",
        "runId: run.run_id",
        "budget_cents || 0",
        "请先输入大于 0 的美元上限后再手动开闸",
    ):
        assert marker in source, marker
        assert marker in built, marker
    assert "useState('0.42')" not in source
    assert ".replace(/([+-]\\d\\d:\\d\\d|Z)$/, '')" not in source
