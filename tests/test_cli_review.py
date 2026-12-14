"""1D CLI: review, export and status through the same business entry points."""

from __future__ import annotations

import csv
import json

from c_harness import (
    DESIGN_PACK,
    RecordingJudgeClient,
    ingest,
    load_spec,
    registry_for,
    signals_from_batch,
    write_pack,
)
from d_harness import (
    alpha,
    batch,
    custom_task,
    judge_reply,
    observation,
)
from deepsale import cli
from deepsale.judge import judge_batch
from deepsale.review import review_state
from deepsale.store import Store
from deepsale.workspace import WorkspaceContext


def _run(capsys, *args):
    code = cli.main(list(args))
    output = capsys.readouterr().out.strip()
    return code, json.loads(output) if output else None


def _self_hosted(tmp_path):
    root = tmp_path / "self-hosted"
    context = WorkspaceContext.open(root, mode="self-hosted", client="default")
    write_pack(context, DESIGN_PACK)
    store = Store.open(context)
    task = custom_task(
        task_id="task-default", workspace_id="default", client_id="default"
    )
    store.bind_task(task["task_id"], task["workspace_id"])
    pack = registry_for(context).load("design", "0.1.0")
    spec = load_spec(task, pack)
    observations = [
        observation(
            "obs-cli-1",
            "SRC-CLI-0001",
            "We need packaging design for our own store and a design team.",
            driver_id="sim-xhs-a",
        ),
        observation(
            "obs-cli-2",
            "SRC-CLI-0002",
            "Our new brand needs packaging design; we want an outside design team.",
            driver_id="sim-xhs-a",
        ),
    ]
    document = batch("batch-cli-0001", observations)
    ingest(store, task, document)
    judge_batch(
        store,
        spec,
        RecordingJudgeClient(
            {
                "xiaohongshu|post|SRC-CLI-0001": judge_reply("packaging design", "our own store"),
                "xiaohongshu|post|SRC-CLI-0002": judge_reply(
                    "packaging design", "an outside design team"
                ),
            }
        ),
        signals=signals_from_batch(document),
    )
    store.close()
    return root, context, task


def test_self_hosted_cli_review_export_and_status(tmp_path, capsys) -> None:
    root, context, task = _self_hosted(tmp_path)
    assert not context.secrets_path.exists()

    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "self-hosted",
        "--task",
        task["task_id"],
        "status",
    )
    assert code == 0
    assert output["ok"] is True
    assert output["review"]["pending_review"] == 2
    assert output["review"]["decisions_recorded"] == 0
    assert output["counts"]["decisions"] == 0

    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "self-hosted",
        "--task",
        task["task_id"],
        "review",
        "--code",
        "DS-000001",
        "--decision",
        "pass",
        "--scope",
        "review_only",
    )
    assert code == 0
    assert output["review"]["decision"] == "pass"
    assert output["review"]["authorization_id"] is None

    out = tmp_path / "self-export-1"
    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "self-hosted",
        "--task",
        task["task_id"],
        "export",
        "--out",
        str(out),
        "--format",
        "both",
    )
    assert code == 0
    assert output["export"]["csv"]["rows"] == 1
    assert (out / "pipeline-export.csv").is_file()
    assert (out / "pipeline-export.html").is_file()

    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "self-hosted",
        "--task",
        task["task_id"],
        "status",
    )
    assert output["review"]["pending_review"] == 1
    assert output["review"]["passed_not_pushed"] == 1
    assert output["review"]["export_count"] == 2

    # A second explicit review changes both files on the next export.
    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "self-hosted",
        "--task",
        task["task_id"],
        "review",
        "--code",
        "DS-000002",
        "--decision",
        "pass",
        "--scope",
        "review_only",
    )
    assert code == 0
    out2 = tmp_path / "self-export-2"
    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "self-hosted",
        "--task",
        task["task_id"],
        "export",
        "--out",
        str(out2),
        "--format",
        "both",
    )
    assert code == 0
    with (out2 / "pipeline-export.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 2
    document = (out2 / "pipeline-export.html").read_text(encoding="utf-8")
    assert document.count('class="lead"') == 2
    assert "SRC-CLI-0001" in document and "SRC-CLI-0002" in document


def test_cli_deliver_uses_the_same_authorization_and_delivery_path(tmp_path, capsys) -> None:
    root, context, task = _self_hosted(tmp_path)
    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "self-hosted",
        "--task",
        task["task_id"],
        "review",
        "--code",
        "DS-000001",
        "--decision",
        "pass",
    )
    assert code == 0
    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "self-hosted",
        "deliver",
        "--action",
        "authorize",
        "--code",
        "DS-000001",
        "--target",
        "exec_group_alpha",
        "--scope",
        "im_card",
        "--auth-id",
        "auth-cli-1",
    )
    assert code == 0
    task_ref = output["delivery"]["task_ref"]
    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "self-hosted",
        "deliver",
        "--action",
        "send",
        "--task-ref",
        task_ref,
    )
    assert code == 0
    assert output["delivery"]["status"] == "delivered"
    store = Store.open(context)
    try:
        counts = store.stats()
        assert counts["deliveries"] == 1
        assert counts["delivery_tasks"] == 1
        assert review_state(store, task["task_id"])["execution_cards"] == 1
    finally:
        store.close()


def test_agency_cli_and_cross_client_refusal(tmp_path, capsys) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    store.close()

    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "agency",
        "--client",
        "client_alpha",
        "--task",
        task["task_id"],
        "status",
    )
    assert code == 0
    assert output["review"]["pending_review"] == 3

    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "agency",
        "--client",
        "client_alpha",
        "--task",
        task["task_id"],
        "review",
        "--code",
        "DS-000001",
        "--decision",
        "pass",
        "--scope",
        "review_only",
    )
    assert code == 0
    out = tmp_path / "agency-export"
    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "agency",
        "--client",
        "client_alpha",
        "--task",
        task["task_id"],
        "export",
        "--out",
        str(out),
        "--format",
        "both",
    )
    assert code == 0
    assert output["export"]["csv"]["rows"] == 1

    # Another registered client cannot borrow alpha's code or decision.
    code, output = _run(
        capsys,
        "--root",
        str(root),
        "--mode",
        "agency",
        "--client",
        "client_beta",
        "review",
        "--code",
        "DS-000001",
        "--decision",
        "pass",
        "--scope",
        "review_only",
    )
    assert code == 2
    assert output["ok"] is False
    beta = Store.open(
        WorkspaceContext.open(
            root, mode="agency", clients=("client_alpha", "client_beta"), client="client_beta"
        )
    )
    try:
        assert beta.stats()["decisions"] == 0
        assert beta.stats()["leads"] == 0
    finally:
        beta.close()

    # The alpha decision remains intact after the refused beta call.
    reopened = Store.open(
        WorkspaceContext.open(
            root, mode="agency", clients=("client_alpha", "client_beta"), client="client_alpha"
        )
    )
    try:
        state = review_state(reopened, task["task_id"])
        assert state["passed_not_pushed"] == 1
        assert state["pending_review"] == 2
    finally:
        reopened.close()
