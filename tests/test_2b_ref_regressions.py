"""2B click used_ref format regressions: real bare refs, full refs and walls."""

from __future__ import annotations

import json

import pytest

from deepsale.drivers import xhs_bsk as bsk
from deepsale.gates import RiskGuard
from deepsale.workspace import WorkspaceContext
from p2b_harness import NOTE_A, NOTE_B, FakeBsk, bsk_secrets_lines, make_bsk_home

_MISSING = object()


def _workspace(root, *, max_total_loads=10):
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root)
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=max_total_loads, min_interval="0")
        )
        + "\n",
        encoding="utf-8",
    )
    return context, home


def _driver(context, exec_fn):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=exec_fn,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner)


def _replay(fake, mutate=None, captured=None):
    def exec_fn(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if mutate is not None:
            mutate(argv, payload, fake)
        if captured is not None and argv[1] == "click":
            captured.append(dict(payload))
        return fake._ok(payload)

    return exec_fn


@pytest.mark.parametrize(
    "ref, override, expected_used_ref",
    [
        ("@e315", None, "e315"),
        ("@e315", "@e315", "@e315"),
        ("@e315", "e315", "e315"),
        ("@e1", "e1", "e1"),
        ("@e1", "@e1", "@e1"),
        ("@e01", "e01", "e01"),
        ("@e01", "@e01", "@e01"),
        ("@e123456", None, "e123456"),
    ],
)
def test_bsk_click_used_ref_accepts_exact_full_or_single_stripped_form(
    tmp_path, ref, override, expected_used_ref
):
    context, _ = _workspace(tmp_path / ("ok-" + expected_used_ref.replace("@", "at")))
    fake = FakeBsk(search_links=[(ref, "设计需求")], click_used_ref_override=override)
    clicks = []
    with _driver(context, _replay(fake, captured=clicks)) as driver:
        notes = driver.search_notes("设计")
        fetched = driver.fetch_note(NOTE_A, include_comments=True)
    assert [note["note_id"] for note in notes] == [NOTE_A]
    assert fetched["note"]["note_id"] == NOTE_A
    assert clicks and clicks[0]["used_ref"] == expected_used_ref
    assert fake.commands().count("click") == 1
    assert RiskGuard(context).walled() is False


@pytest.mark.parametrize(
    "used_ref",
    [
        pytest.param(_MISSING, id="missing"),
        pytest.param(None, id="none"),
        pytest.param(315, id="int"),
        pytest.param(True, id="bool"),
        pytest.param(["e315"], id="list"),
        pytest.param({"value": "e315"}, id="dict"),
        "@e999",
        "e999",
        "@e0315",
        "e0315",
        "@e3150",
        "e3150",
        "@E315",
        "E315",
        "e315.e",
        "e-315",
        "@e-315",
        "@e+315",
        "@e315x",
        "@@e315",
        "e@315",
        "@e315@",
        "@@e315@",
        "",
        " ",
        "\t",
        "@e315 ",
        " @e315",
        "e315 ",
        " e315",
        "@e 315",
        "e 315",
        "@e315\n",
        "e315\n",
        "@e315\t",
        "e315\t",
        "@e３１５",
        "e３１５",
    ],
)
def test_bsk_click_used_ref_rejects_missing_wrong_or_malformed_values(
    tmp_path, used_ref
):
    context, _ = _workspace(tmp_path / "bad")
    fake = FakeBsk()

    def mutate(argv, payload, fake):
        if argv[1] == "click":
            if used_ref is _MISSING:
                payload.pop("used_ref", None)
            else:
                payload["used_ref"] = used_ref

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with _driver(context, _replay(fake, mutate)) as driver:
            driver.search_notes("设计")
            driver.fetch_note(NOTE_A, include_comments=True)
    assert caught.value.reason == "click_ref_mismatch"
    assert RiskGuard(context).walled() is True
    view = bsk.bsk_status(context)
    assert view["available"] is False and view["status"] == "risk_wall"
    commands = fake.commands()
    assert commands[-1] == "click" and commands.count("click") == 1
    assert "read" not in commands[commands.index("click") + 1 :]


@pytest.mark.parametrize("used_ref", ["e315", "@e315"])
def test_bsk_click_error_payload_accepts_real_or_full_ref(tmp_path, used_ref):
    context, _ = _workspace(tmp_path / "error")
    fake = FakeBsk()

    def mutate(argv, payload, fake):
        if argv[1] == "click":
            payload["used_ref"] = used_ref
            payload["error"] = "ordinary"

    with pytest.raises(bsk.BskEnvironmentError) as caught:
        with _driver(context, _replay(fake, mutate)) as driver:
            driver.search_notes("设计")
            driver.fetch_note(NOTE_A, include_comments=True)
    assert caught.value.reason == "bsk_page_error"
    commands = fake.commands()
    assert commands[-1] == "click" and commands.count("click") == 1
    assert "read" not in commands[commands.index("click") + 1 :]


def test_bsk_click_error_payload_still_rejects_wrong_ref(tmp_path):
    context, _ = _workspace(tmp_path / "error-wrong")
    fake = FakeBsk()

    def mutate(argv, payload, fake):
        if argv[1] == "click":
            payload["used_ref"] = "e999"
            payload["error"] = "ordinary"

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with _driver(context, _replay(fake, mutate)) as driver:
            driver.search_notes("设计")
            driver.fetch_note(NOTE_A, include_comments=True)
    assert caught.value.reason == "click_ref_mismatch"
    assert RiskGuard(context).walled() is True
    commands = fake.commands()
    assert commands[-1] == "click" and commands.count("click") == 1
    assert "read" not in commands[commands.index("click") + 1 :]


@pytest.mark.parametrize(
    "case, reason",
    [
        ("tab_id", "session_identity_changed"),
        ("session_id", "session_identity_changed"),
        ("page_url", "page_identity_changed"),
        ("frame_url", "page_identity_changed"),
    ],
)
def test_bsk_click_real_ref_keeps_tab_session_url_and_first_hit_wall(
    tmp_path, case, reason
):
    context, _ = _workspace(tmp_path / case)
    fake = FakeBsk(click_used_ref_override="e315")

    def mutate(argv, payload, fake):
        if argv[1] == "click":
            if case == "tab_id":
                payload["tab_id"] = 2
            elif case == "session_id":
                payload["session_id"] = "sess-other"
            elif case == "page_url":
                payload["page_url"] = fake.detail_url(NOTE_B)
            else:
                payload["frame_url"] = fake.detail_url(NOTE_B)

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with _driver(context, _replay(fake, mutate)) as driver:
            driver.search_notes("设计")
            driver.fetch_note(NOTE_A, include_comments=True)
    assert caught.value.reason == reason
    assert RiskGuard(context).walled() is True
    commands = fake.commands()
    assert commands[-1] == "click" and commands.count("click") == 1
    assert "read" not in commands[commands.index("click") + 1 :]
