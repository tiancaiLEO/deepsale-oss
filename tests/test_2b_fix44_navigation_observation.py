"""Phase 2B Fix 44: throttle wait precedes fresh sync before navigate."""

from __future__ import annotations

import json
from pathlib import Path

from deepsale.drivers import xhs_bsk as bsk
from deepsale.workspace import WorkspaceContext
from p2b_harness import (
    AUTHOR_A,
    NOTE_A,
    FakeBsk,
    bsk_secrets_lines,
    make_bsk_home,
)


def _workspace(root: Path):
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root)
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=20, min_interval=None)
        )
        + "\n",
        encoding="utf-8",
    )
    return context


def test_fix44_throttle_wait_precedes_fresh_sync_before_navigate(tmp_path) -> None:
    context = _workspace(tmp_path / "nav-fresh")
    cfg = bsk.BskConfig.from_workspace(context)
    assert cfg.min_interval_s == 3.0
    fake = FakeBsk(
        search_card_items=[
            {
                "values": {
                    "title_href": "/explore/" + NOTE_A,
                    "title": "设计需求",
                    "author": "作者",
                }
            }
        ],
        search_links=[],
        notes={
            NOTE_A: {
                "title": "设计需求",
                "body": "想找靠谱团队做方案，预算充足",
                "author_id": AUTHOR_A,
            }
        },
        navigate_reached="load",
    )
    now = {"t": 0.0}
    events: list[dict] = []

    def sleep_fn(seconds):
        events.append(
            {
                "kind": "sleep",
                "t": now["t"],
                "duration": round(float(seconds), 6),
            }
        )
        now["t"] += float(seconds)

    def exec_fn(argv, env, timeout, creationflags, cwd):
        command = argv[1]
        event = {
            "kind": "cli",
            "command": command,
            "t": now["t"],
            "argv": list(argv),
        }
        events.append(event)
        result = fake(argv, env, timeout, creationflags, cwd)
        if command == "sync" and result.returncode == 0:
            try:
                payload = json.loads(result.stdout)
            except (TypeError, ValueError):
                payload = {}
            event["context_id"] = payload.get("context_id")
            event["observation_id"] = payload.get("observation_id")
        return result

    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=exec_fn,
        clock=lambda: now["t"],
        sleep_fn=sleep_fn,
    )
    driver = bsk.BskDriver(context, cfg, runner=runner)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    assert fetched["note"]["note_id"] == NOTE_A

    opens = [
        (index, event)
        for index, event in enumerate(events)
        if event["kind"] == "cli" and event["command"] == "open"
    ]
    navigates = [
        (index, event)
        for index, event in enumerate(events)
        if event["kind"] == "cli" and event["command"] == "navigate"
    ]
    assert len(opens) == 1 and len(navigates) == 1
    open_index, open_event = opens[0]
    navigate_index, navigate_event = navigates[0]

    sleeps_before_open = [
        event
        for event in events[:open_index]
        if event["kind"] == "sleep"
    ]
    assert len(sleeps_before_open) == 1
    assert sleeps_before_open[0]["duration"] == 3.0
    assert open_event["t"] == 3.0

    syncs_before_navigate = [
        (index, event)
        for index, event in enumerate(events[:navigate_index])
        if event["kind"] == "cli" and event["command"] == "sync"
    ]
    assert syncs_before_navigate
    final_sync_index, final_sync = syncs_before_navigate[-1]
    sleeps_before_navigate = [
        (index, event)
        for index, event in enumerate(events[:navigate_index])
        if event["kind"] == "sleep"
    ]
    assert len(sleeps_before_navigate) == 2
    assert [event["duration"] for _index, event in sleeps_before_navigate] == [
        3.0,
        3.0,
    ]
    last_sleep_index, last_sleep = sleeps_before_navigate[-1]
    assert last_sleep_index < final_sync_index
    assert final_sync["t"] == 6.0
    assert navigate_event["t"] == 6.0
    assert not any(
        element["kind"] == "sleep"
        for element in events[final_sync_index + 1 : navigate_index]
    )
    assert not any(
        element["kind"] == "sleep"
        and final_sync["t"] <= element["t"] <= navigate_event["t"]
        for element in events
    )
    assert final_sync["observation_id"] == navigate_event["argv"][
        navigate_event["argv"].index("--observation") + 1
    ]
    assert final_sync["context_id"] == navigate_event["argv"][
        navigate_event["argv"].index("--context") + 1
    ]
    assert navigate_event["t"] - open_event["t"] >= cfg.min_interval_s
    assert last_sleep["t"] == 3.0
