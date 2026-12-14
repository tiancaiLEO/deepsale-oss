"""A small standard-library CLI over the same 1B-1D business entry points.

The sidebar, a phone reply and this CLI all call :class:`ReviewChannel`,
:mod:`deepsale.delivery` and :mod:`deepsale.export`. There is no second review
or send path here, and no credential is required: an existing explicit instance
root is enough to review, export and inspect status locally. The CLI only opens
a workspace that already exists; it never creates a client or a database for a
name it does not recognise.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .delivery import (
    IM_CARD,
    WRITE_TABLE_ONLY,
    authorize_delivery,
    execute_delivery,
    request_confirmation,
    require_human,
    revoke_authorization,
)
from .errors import LedgerError, ReviewRejected
from .export import export_both, export_csv, export_html
from .feedback import feedback_summary
from .review import REVIEW_AND_AUTHORIZE, REVIEW_ONLY, ReviewChannel, review_state
from . import stats
from .sinks import SimulatedIMCardSink
from .store import Store
from .workspace import (
    AGENCY,
    CLIENTS_DIR,
    DEFAULT_CLIENT,
    SELF_HOSTED,
    WORKSPACES_DIR,
    UnknownClient,
    WorkspaceContext,
    WorkspaceError,
    validate_client_name,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="deepsale", description="DeepSale local console")
    parser.add_argument("--root", required=True, help="explicit instance root")
    parser.add_argument("--mode", choices=(SELF_HOSTED, AGENCY), default=SELF_HOSTED)
    parser.add_argument("--client", default=None)
    parser.add_argument("--task", default=None)
    parser.add_argument("--json", action="store_true", help="JSON output (always on)")
    commands = parser.add_subparsers(dest="command", required=True)

    status = commands.add_parser("status", help="show review, delivery and feedback counts")
    status.set_defaults(handler=cmd_status)

    review = commands.add_parser("review", help="record one human decision")
    review.add_argument("--code", default=None)
    review.add_argument("--object-key", default=None)
    review.add_argument("--decision", required=True, choices=("pass", "reject"))
    review.add_argument("--scope", choices=(REVIEW_ONLY, REVIEW_AND_AUTHORIZE), default=REVIEW_ONLY)
    review.add_argument("--revision", default=None)
    review.add_argument("--batch", default=None)
    review.add_argument("--target", default=None)
    review.add_argument("--delivery-scope", choices=(IM_CARD, WRITE_TABLE_ONLY), default=None)
    review.add_argument("--auth-id", default=None)
    review.add_argument("--message-id", default=None)
    review.add_argument("--reason-code", default=None)
    review.add_argument("--reason-text", default=None)
    review.add_argument("--actor", default=None)
    review.set_defaults(handler=cmd_review)

    export = commands.add_parser("export", help="write CSV, HTML or both")
    export.add_argument("--out", required=True)
    export.add_argument("--format", choices=("both", "csv", "html"), default="both")
    export.add_argument("--basename", default="pipeline-export")
    export.add_argument("--object-key", action="append", default=None)
    export.set_defaults(handler=cmd_export)

    deliver = commands.add_parser("deliver", help="confirmation, authorization or send")
    deliver.add_argument("--action", required=True, choices=("request", "authorize", "revoke", "send"))
    deliver.add_argument("--code", default=None)
    deliver.add_argument("--object-key", default=None)
    deliver.add_argument("--target", default=None)
    deliver.add_argument("--scope", choices=(IM_CARD, WRITE_TABLE_ONLY), default=IM_CARD)
    deliver.add_argument("--auth-id", default=None)
    deliver.add_argument("--task-ref", default=None)
    deliver.add_argument("--payload-hash", default=None)
    deliver.add_argument("--message-id", default=None)
    deliver.add_argument("--batch", default=None)
    deliver.add_argument("--actor", default=None)
    deliver.set_defaults(handler=cmd_deliver)

    serve = commands.add_parser("serve", help="serve this workspace on a dynamic loopback port")
    serve.add_argument("--init", action="store_true", help="create this client (agency only)")
    serve.add_argument("--replies-file", default=None, help="offline judge material")
    serve.add_argument("--sample-file", default=None, help="synthetic sample input")
    serve.add_argument("--instance-id", default=None)
    serve.set_defaults(handler=None)
    return parser


def _registered_clients(root) -> tuple[str, ...]:
    """Only the client directories that already exist under this instance root."""
    clients_dir = Path(root) / WORKSPACES_DIR / CLIENTS_DIR
    if not clients_dir.is_dir():
        return ()
    names = set()
    for entry in clients_dir.iterdir():
        if entry.is_symlink() or not entry.is_dir():
            continue
        try:
            names.add(validate_client_name(entry.name))
        except WorkspaceError:
            continue
    return tuple(sorted(names))


def _open_store(args) -> Store:
    """Open only an already-registered workspace; never create one for a name.

    An unknown ``--client`` must fail before a directory or a database appears,
    so the CLI never turns a typo into a new tenant on disk.
    """
    if args.mode == AGENCY:
        if not args.client:
            raise UnknownClient("client_required", "--client is required in agency mode")
        registered = _registered_clients(args.root)
        if args.client not in registered:
            raise UnknownClient("client_not_registered", str(args.client))
        context = WorkspaceContext.open(
            args.root,
            mode=AGENCY,
            clients=registered,
            client=args.client,
            create=False,
        )
    else:
        if args.client not in (None, DEFAULT_CLIENT):
            raise UnknownClient("self_hosted_only_default", str(args.client))
        context = WorkspaceContext.open(
            args.root,
            mode=SELF_HOSTED,
            client=DEFAULT_CLIENT,
            create=False,
        )
    return Store.open(context)


def _actor(args, default: str) -> str:
    """An explicit empty or non-human actor is a refusal, never a fallback."""
    return default if args.actor is None else args.actor


def _lead(store: Store, args) -> dict:
    if args.code:
        lead = store.lead_by_code(args.code)
        if lead is None:
            raise ReviewRejected("lead_missing")
        if args.task is not None and lead["task_id"] != args.task:
            raise ReviewRejected("task_mismatch")
        return lead
    if args.object_key:
        if not args.task:
            raise ReviewRejected("task_required_for_object_key")
        resolved = store.resolve_lead(args.task, args.object_key)
        if resolved is None:
            raise ReviewRejected("lead_missing")
        lead = store.lead_context(resolved["lead_id"])
        if lead is None:
            raise ReviewRejected("lead_missing")
        return lead
    raise ReviewRejected("lead_or_object_key_required")


def cmd_status(args, store: Store) -> dict:
    """The same funnel the sidebar and the HTTP surface read, plus 1D counts."""
    return {
        "ok": True,
        "status": stats.workspace_status(store, task_id=args.task),
        "review": review_state(store, args.task),
        "feedback": feedback_summary(store),
        "counts": store.stats(),
    }


def cmd_review(args, store: Store) -> dict:
    lead = _lead(store, args)
    result = ReviewChannel(store).apply_decision(
        actor=_actor(args, "human"),
        decision=args.decision,
        scope=args.scope,
        lead_id=lead["lead_id"],
        code=lead["code"],
        task_id=lead["task_id"],
        content_id=lead["content_id"],
        content_revision=args.revision or lead["content_revision"],
        batch_id=args.batch,
        target=args.target,
        delivery_scope=args.delivery_scope,
        authorization_id=args.auth_id,
        message_id=args.message_id,
        reason_code=args.reason_code,
        reason_text=args.reason_text,
    )
    return {"ok": True, "review": result}


def cmd_export(args, store: Store) -> dict:
    if args.format == "both":
        result = export_both(
            store,
            args.out,
            task_id=args.task,
            object_keys=args.object_key,
            basename=args.basename,
        )
    elif args.format == "csv":
        result = export_csv(
            store,
            args.out,
            task_id=args.task,
            object_keys=args.object_key,
        )
    else:
        result = export_html(
            store,
            args.out,
            task_id=args.task,
            object_keys=args.object_key,
        )
    return {"ok": True, "export": result}


def cmd_deliver(args, store: Store) -> dict:
    if args.action == "revoke":
        if not args.auth_id:
            raise ReviewRejected("authorization_id_required")
        return {
            "ok": True,
            "delivery": revoke_authorization(
                store, args.auth_id, actor=_actor(args, "human")
            ),
        }
    if args.action == "send":
        if not args.task_ref:
            raise ReviewRejected("task_ref_required")
        # The operator who dispatches the card is the human step; an explicit
        # empty or non-human actor is a refusal, not a fallback.
        require_human(_actor(args, "human"))
        return {
            "ok": True,
            "delivery": execute_delivery(
                store,
                args.task_ref,
                SimulatedIMCardSink(),
                sender_id="cli",
                target=args.target,
                payload_hash=args.payload_hash,
            ),
        }
    lead = _lead(store, args)
    if args.action == "request":
        return {
            "ok": True,
            "delivery": request_confirmation(
                store,
                lead_id=lead["lead_id"],
                content_id=lead["content_id"],
                scope=args.scope,
                target=args.target or "",
                actor=_actor(args, "agent"),
            ),
        }
    return {
        "ok": True,
        "delivery": authorize_delivery(
            store,
            actor=_actor(args, "human"),
            lead_id=lead["lead_id"],
            content_id=lead["content_id"],
            content_revision=lead["content_revision"],
            scope=args.scope,
            target=args.target or "",
            payload_hash=args.payload_hash,
            authorization_id=args.auth_id,
            batch_id=args.batch,
            message_id=args.message_id,
        ),
    }


def main(argv=None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "serve":
        # The service owns the workspace lock and its own lifecycle; the CLI must
        # not open the database first, or a second open would race the service.
        from .launcher import serve_main

        forwarded = ["--root", args.root, "--mode", args.mode]
        if args.client:
            forwarded.extend(["--client", args.client])
        if args.instance_id:
            forwarded.extend(["--instance-id", args.instance_id])
        if args.replies_file:
            forwarded.extend(["--replies-file", args.replies_file])
        if args.sample_file:
            forwarded.extend(["--sample-file", args.sample_file])
        if args.init:
            forwarded.append("--init")
        return serve_main(forwarded)
    store = None
    try:
        store = _open_store(args)
        result = args.handler(args, store)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except (LedgerError, WorkspaceError, ValueError) as error:
        code = getattr(error, "code", None) or type(error).__name__
        print(json.dumps({"ok": False, "error": code, "detail": str(error)}, ensure_ascii=False))
        return 2
    finally:
        if store is not None:
            store.close()


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    sys.exit(main())
