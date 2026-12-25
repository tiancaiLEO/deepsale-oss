"""Feishu zero-domain long-connection manager.

``lark_oapi.ws.client`` keeps a module-level event loop, so two workspaces
calling ``Client.start()`` from separate threads would fight over that global
loop. This manager owns one dedicated background event loop thread in the
process and drives every workspace client on that loop, with per-workspace
handlers and workspace-scoped storage. It supports injected fake clients and
dispatchers for deterministic offline tests and shuts down cleanly without
leaving orphan threads.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import feedback as feedback_module
from .errors import FeedbackInvalid, WorkspaceMismatch
from .sinks import config as sinks_config
from .sinks.feishu import (
    FeishuError,
    build_feishu_card,
    send_text_message,
)
from .store import Store


class FeishuWSConfigError(RuntimeError):
    pass


def _get(node: Any, *path, default=None):
    current = node
    for name in path:
        if current is None:
            return default
        if isinstance(current, dict):
            current = current.get(name)
        else:
            current = getattr(current, name, None)
    return default if current is None else current


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _toast_response(toast_type: str, content: str, card: dict | None = None):
    try:
        if "lark_oapi" not in sys.modules:
            raise RuntimeError("lark_not_loaded")
        from lark_oapi.event.callback.model.p2_card_action_trigger import (
            CallBackCard,
            CallBackToast,
            P2CardActionTriggerResponse,
        )

        response = P2CardActionTriggerResponse()
        toast = CallBackToast()
        toast.type = toast_type
        toast.content = content
        response.toast = toast
        if card is not None:
            card_wrapper = CallBackCard()
            card_wrapper.type = "raw"
            card_wrapper.data = card
            response.card = card_wrapper
        return response
    except Exception:
        class _Simple:
            pass

        response = _Simple()
        toast = _Simple()
        toast.type = toast_type
        toast.content = content
        response.toast = toast
        if card is not None:
            wrapper = _Simple()
            wrapper.type = "raw"
            wrapper.data = card
            response.card = wrapper
        else:
            response.card = None
        return response


@dataclass
class _WorkspaceConnection:
    context: Any
    workspace_id: str
    client_id: str
    app_id: str
    app_secret: str = field(repr=False)
    opener: Any = None
    client: Any = None
    dispatcher: Any = None
    task: Any = None
    ping_task: Any = None
    thread: threading.Thread | None = None
    status: str = "starting"
    error: str | None = None
    started_at: float = field(default_factory=time.monotonic)


class _InjectedDispatcher:
    """Small dispatcher holder for an injected fake client in offline tests."""

    def __init__(self, message_handler, card_handler) -> None:
        self.message_handler = message_handler
        self.card_handler = card_handler

    def on_message(self, data):
        return self.message_handler(data)

    def on_card(self, data):
        return self.card_handler(data)


class FeishuWSManager:
    """One event loop thread driving many workspace-scoped Feishu clients."""

    def __init__(
        self,
        *,
        client_factory=None,
        dispatcher_factory=None,
        opener=None,
    ) -> None:
        self._lock = threading.RLock()
        self._db_lock = threading.RLock()
        self._records: dict[str, _WorkspaceConnection] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._loop_ready = threading.Event()
        self._client_factory = client_factory
        self._dispatcher_factory = dispatcher_factory
        self._opener = opener

    # --- lifecycle ---------------------------------------------------------

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if (
                self._loop is not None
                and self._loop_thread is not None
                and self._loop_thread.is_alive()
            ):
                return self._loop
            loop = asyncio.new_event_loop()
            self._loop = loop
            self._loop_ready.clear()

            def runner() -> None:
                asyncio.set_event_loop(loop)
                self._loop_ready.set()
                loop.run_forever()
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    try:
                        loop.run_until_complete(
                            asyncio.gather(*pending, return_exceptions=True)
                        )
                    except Exception:
                        pass
                loop.close()

            thread = threading.Thread(
                target=runner,
                name="deepsale-feishu-ws",
                daemon=True,
            )
            self._loop_thread = thread
            thread.start()
            self._loop_ready.wait(5.0)
            return loop

    @staticmethod
    def _install_lark_loop(loop: asyncio.AbstractEventLoop) -> None:
        try:
            from lark_oapi.ws import client as lark_ws_client

            lark_ws_client.loop = loop
        except Exception:
            pass

    def _build_dispatcher(self, record: _WorkspaceConnection):
        if record.dispatcher is not None:
            return record.dispatcher
        if self._dispatcher_factory is not None:
            factory = self._dispatcher_factory
            attempts = (
                lambda: factory(
                    context=record.context,
                    workspace_id=record.workspace_id,
                    message_handler=lambda data: self._handle_message_event(
                        record, data
                    ),
                    card_handler=lambda data: self._handle_card_action(record, data),
                ),
                lambda: factory(record.context, self._message_handler_for(record), self._card_handler_for(record)),
                lambda: factory(record),
                lambda: factory(),
            )
            for attempt in attempts:
                try:
                    record.dispatcher = attempt()
                    return record.dispatcher
                except TypeError:
                    continue
            raise FeishuWSConfigError("dispatcher_factory_invalid")
        if self._client_factory is not None:
            # An injected fake client must not import the real lark SDK in
            # offline tests; expose the same two handlers on a tiny holder.
            record.dispatcher = _InjectedDispatcher(
                self._message_handler_for(record),
                self._card_handler_for(record),
            )
            return record.dispatcher
        from lark_oapi.event.dispatcher_handler import EventDispatcherHandler

        builder = EventDispatcherHandler.builder("", "")
        builder = builder.register_p2_im_message_receive_v1(
            self._message_handler_for(record)
        )
        builder = builder.register_p2_card_action_trigger(
            self._card_handler_for(record)
        )
        record.dispatcher = builder.build()
        return record.dispatcher

    def _message_handler_for(self, record: _WorkspaceConnection):
        def handler(data):
            self._handle_message_event(record, data)
            return None

        return handler

    def _card_handler_for(self, record: _WorkspaceConnection):
        def handler(data):
            return self._handle_card_action(record, data)

        return handler

    def _build_client(self, record: _WorkspaceConnection, dispatcher):
        if record.client is not None:
            return record.client
        if self._client_factory is not None:
            factory = self._client_factory
            attempts = (
                lambda: factory(
                    app_id=record.app_id,
                    app_secret=record.app_secret,
                    event_handler=dispatcher,
                    workspace_id=record.workspace_id,
                    context=record.context,
                ),
                lambda: factory(
                    app_id=record.app_id,
                    app_secret=record.app_secret,
                    event_handler=dispatcher,
                ),
                lambda: factory(record.app_id, record.app_secret, dispatcher),
                lambda: factory(record),
                lambda: factory(),
            )
            for attempt in attempts:
                try:
                    record.client = attempt()
                    return record.client
                except TypeError:
                    continue
            raise FeishuWSConfigError("client_factory_invalid")
        from lark_oapi.ws.client import Client
        from lark_oapi.ws import client as lark_ws_client

        if self._loop is not None:
            lark_ws_client.loop = self._loop

        record.client = Client(
            record.app_id,
            record.app_secret,
            event_handler=dispatcher,
        )
        return record.client

    def start_workspace(
        self,
        context=None,
        *,
        workspace_id: str | None = None,
        app_id: str | None = None,
        app_secret: str | None = None,
        client: Any = None,
        dispatcher: Any = None,
        opener: Any = None,
    ) -> dict:
        if context is None:
            raise FeishuWSConfigError("context_required")
        chosen_workspace = workspace_id or context.workspace
        with self._lock:
            existing = self._records.get(chosen_workspace)
            if existing is not None and existing.status == "running":
                return self._connection_status(existing)
            chosen_app_id = (
                app_id
                if isinstance(app_id, str) and app_id.strip()
                else sinks_config.read_credential(context, sinks_config.FEISHU_APP_ID_KEY)
            )
            chosen_secret = (
                app_secret
                if isinstance(app_secret, str) and app_secret.strip()
                else sinks_config.read_credential(context, sinks_config.FEISHU_APP_SECRET_NAME)
            )
            if not chosen_app_id or not chosen_secret:
                raise FeishuWSConfigError("feishu_credentials_missing")
            record = _WorkspaceConnection(
                context=context,
                workspace_id=chosen_workspace,
                client_id=context.client,
                app_id=chosen_app_id,
                app_secret=chosen_secret,
                opener=opener if opener is not None else self._opener,
                client=client,
                dispatcher=dispatcher,
            )
            loop = self._ensure_loop()
            dispatcher_obj = self._build_dispatcher(record)
            record.dispatcher = dispatcher_obj
            self._build_client(record, dispatcher_obj)
            self._records[chosen_workspace] = record
        future_tasks = []
        try:
            future = asyncio.run_coroutine_threadsafe(
                self._start_record_async(record), loop
            )
            try:
                future.result(timeout=5.0)
                future_tasks.append(future)
            except Exception:
                future.cancel()
        except Exception as failure:
            # A sync fake client may be started on its own worker thread inside
            # ``_start_record_async``; never turn that into a config failure.
            record.error = type(failure).__name__
        if record.status == "failed":
            if loop.is_running():
                try:
                    cleanup = asyncio.run_coroutine_threadsafe(
                        self._stop_record_async(record), loop
                    )
                    cleanup.result(timeout=2.0)
                except Exception:
                    pass
            with self._lock:
                still_active = any(
                    item.status in ("running", "starting")
                    for item in self._records.values()
                )
            if not still_active:
                self._stop_loop()
        return self._connection_status(record)

    async def _start_record_async(self, record: _WorkspaceConnection) -> None:
        client = record.client
        if client is None:
            record.status = "failed"
            record.error = "client_missing"
            return
        connect = getattr(client, "_connect", None)
        if callable(connect):
            try:
                await connect()
                ping = getattr(client, "_ping_loop", None)
                if callable(ping):
                    record.ping_task = asyncio.ensure_future(ping())
                record.status = "running"
                record.error = None
            except Exception as failure:
                record.status = "failed"
                record.error = type(failure).__name__
            return
        start = getattr(client, "start", None)
        if callable(start):
            if inspect.iscoroutinefunction(start):
                try:
                    record.task = asyncio.ensure_future(start())
                    await asyncio.sleep(0)
                    record.status = "running"
                    record.error = None
                except Exception as failure:
                    record.status = "failed"
                    record.error = type(failure).__name__
                return

            def runner() -> None:
                try:
                    start()
                except Exception as failure:
                    record.status = "failed"
                    record.error = type(failure).__name__

            thread = threading.Thread(
                target=runner,
                name="deepsale-feishu-fake-%s" % record.client_id,
                daemon=True,
            )
            record.thread = thread
            thread.start()
            record.status = "running"
            record.error = None
            return
        record.status = "running"
        record.error = None

    def stop_workspace(self, workspace_id: str, *, timeout: float = 5.0) -> dict:
        with self._lock:
            record = self._records.get(workspace_id)
            if record is None:
                scope_workspace = str(workspace_id)
                return {
                    "ok": True,
                    "workspace_id": scope_workspace,
                    "running": False,
                    "status": "stopped",
                }
            loop = self._loop
        client = record.client
        try:
            setattr(client, "_auto_reconnect", False)
        except Exception:
            pass
        if loop is not None and loop.is_running():
            try:
                future = asyncio.run_coroutine_threadsafe(
                    self._stop_record_async(record), loop
                )
                try:
                    future.result(timeout=timeout)
                except Exception:
                    future.cancel()
            except Exception:
                pass
        else:
            stop = getattr(client, "stop", None)
            if callable(stop):
                try:
                    stop()
                except Exception:
                    pass
        thread = record.thread
        if thread is not None and thread.is_alive():
            thread.join(min(timeout, 2.0))
        record.status = "stopped"
        record.task = None
        record.ping_task = None
        result = self._connection_status(record)
        with self._lock:
            still_active = any(
                item.status in ("running", "starting")
                for item in self._records.values()
            )
        if not still_active:
            self._stop_loop()
        return result

    def _stop_loop(self) -> None:
        with self._lock:
            loop = self._loop
            thread = self._loop_thread
            self._loop = None
            self._loop_thread = None
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(5.0)

    async def _stop_record_async(self, record: _WorkspaceConnection) -> None:
        client = record.client
        if record.ping_task is not None:
            try:
                record.ping_task.cancel()
            except Exception:
                pass
        if record.task is not None:
            try:
                record.task.cancel()
            except Exception:
                pass
        stop = getattr(client, "stop", None)
        disconnect = getattr(client, "_disconnect", None)
        try:
            if inspect.iscoroutinefunction(stop):
                await asyncio.wait_for(stop(), timeout=3.0)
            elif callable(stop):
                stop()
            elif inspect.iscoroutinefunction(disconnect):
                await asyncio.wait_for(disconnect(), timeout=3.0)
            elif callable(disconnect):
                result = disconnect()
                if inspect.isawaitable(result):
                    await asyncio.wait_for(result, timeout=3.0)
        except Exception:
            pass

    def shutdown(self) -> dict:
        with self._lock:
            workspace_ids = list(self._records.keys())
        for workspace_id in workspace_ids:
            self.stop_workspace(workspace_id)
        self._stop_loop()
        with self._lock:
            for record in self._records.values():
                record.status = "stopped"
        return self.status()

    def _connection_status(self, record: _WorkspaceConnection) -> dict:
        return {
            "workspace_id": record.workspace_id,
            "client_id": record.client_id,
            "app_id_masked": sinks_config.mask_secret(record.app_id),
            "status": record.status,
            "running": record.status
            in ("running", "starting")
            and (record.thread is None or record.thread.is_alive()),
            "error": record.error,
            "uptime_s": round(time.monotonic() - record.started_at, 3),
        }

    def status(self, workspace_id: str | None = None) -> dict:
        with self._lock:
            records = list(self._records.values())
            loop_thread = self._loop_thread
        if workspace_id is not None:
            record = next(
                (item for item in records if item.workspace_id == workspace_id),
                None,
            )
            if record is None:
                scope_workspace = str(workspace_id)
                return {
                    "ok": True,
                    "workspace_id": scope_workspace,
                    "running": False,
                    "status": "stopped",
                    "workspaces": {},
                    "loop_thread_alive": bool(
                        loop_thread is not None and loop_thread.is_alive()
                    ),
                }
            info = self._connection_status(record)
            return {
                "ok": True,
                **info,
                "workspaces": {workspace_id: info},
                "loop_thread_alive": bool(
                    loop_thread is not None and loop_thread.is_alive()
                ),
            }
        workspaces = {
            record.workspace_id: self._connection_status(record)
            for record in records
        }
        running = any(
            info["running"] for info in workspaces.values()
        )
        return {
            "ok": True,
            "running": running,
            "status": "running" if running else "stopped",
            "workspaces": workspaces,
            "loop_thread_alive": bool(
                loop_thread is not None and loop_thread.is_alive()
            ),
        }

    # --- event handlers ----------------------------------------------------

    def _record_for(self, workspace_id: str) -> _WorkspaceConnection | None:
        with self._lock:
            return self._records.get(workspace_id)

    def handle_message_event(self, workspace_id: str, data) -> dict:
        record = self._record_for(workspace_id)
        if record is None:
            return {"bound": False, "reason": "workspace_not_running"}
        return self._handle_message_event(record, data)

    def handle_card_action(self, workspace_id: str, data):
        record = self._record_for(workspace_id)
        if record is None:
            return _toast_response("error", "当前工作区长连接未运行")
        return self._handle_card_action(record, data)

    def _handle_message_event(self, record: _WorkspaceConnection, data) -> dict:
        try:
            event = _get(data, "event")
            message = _get(event, "message")
            sender = _get(event, "sender")
            chat_id = _get(message, "chat_id", default="")
            chat_type = str(_get(message, "chat_type", default="") or "").casefold()
            sender_open_id = _get(sender, "sender_id", "open_id", default="")
            if not isinstance(chat_id, str) or not chat_id:
                return {"bound": False, "reason": "chat_id_missing"}
            if chat_type != "p2p":
                return {"bound": False, "reason": "not_p2p"}
            with self._lock:
                config = sinks_config.read_sinks_config(record.context)
                feishu = dict(config.get("feishu") or {})
                if feishu.get("auto_bind_p2p", True) is False:
                    return {"bound": False, "reason": "auto_bind_disabled"}
                current_chat_id = str(feishu.get("chat_id") or "").strip()
                current_chat_type = str(feishu.get("chat_type") or "").strip().casefold()
                if current_chat_id and current_chat_type != "p2p":
                    # Never overwrite a manually selected group chat with an
                    # ordinary p2p message.
                    return {"bound": False, "reason": "chat_already_bound"}
                feishu.update(
                    {
                        "chat_id": chat_id,
                        "chat_type": "p2p",
                        "bound_open_id": sender_open_id or "",
                    }
                )
                if not feishu.get("chat_name"):
                    feishu["chat_name"] = "单聊"
                config["feishu"] = feishu
                saved = sinks_config.write_sinks_config(record.context, config)
            reply_text = "已绑定本工作区单聊，可以开始接收执行反馈卡。"
            opener = record.opener

            def send_reply() -> None:
                try:
                    send_text_message(
                        record.app_id,
                        record.app_secret,
                        chat_id,
                        reply_text,
                        opener=opener,
                    )
                except Exception:
                    pass

            if opener is not None:
                send_reply()
            else:
                threading.Thread(
                    target=send_reply,
                    name="deepsale-feishu-bind-reply",
                    daemon=True,
                ).start()
            return {
                "bound": True,
                "workspace_id": record.workspace_id,
                "client_id": record.client_id,
                "chat_id": chat_id,
                "chat_type": "p2p",
                "bound_open_id": sender_open_id or "",
                "config": saved,
                "reply_sent": True,
            }
        except Exception as failure:
            return {
                "bound": False,
                "reason": type(failure).__name__,
            }

    def _handle_card_action(self, record: _WorkspaceConnection, data):
        try:
            event = _get(data, "event")
            operator_id = _get(event, "operator", "open_id", default="")
            if not isinstance(operator_id, str):
                operator_id = ""
            value = _get(event, "action", "value")
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    value = None
            if not isinstance(value, dict):
                return _toast_response("error", "点击载荷无效，已拒绝")
            for required in (
                "workspace_id",
                "client_id",
                "delivery_id",
                "lead_code",
                "reply",
            ):
                if value.get(required) in (None, ""):
                    return _toast_response("error", "点击载荷缺少归属信息，已拒绝")
            context = record.context
            scope_workspace = context.workspace
            scope_client = context.client
            if (
                value.get("workspace_id") != scope_workspace
                or value.get("client_id") != scope_client
            ):
                return _toast_response("error", "回调归属不匹配，已拒绝")
            current_app_id = sinks_config.read_credential(
                context, sinks_config.FEISHU_APP_ID_KEY
            )
            if current_app_id and record.app_id and current_app_id != record.app_id:
                return _toast_response("error", "应用归属已变更，已拒绝")
            event_chat_id = _get(event, "context", "open_chat_id", default="")
            event_message_id = _get(event, "context", "open_message_id", default="")
            config = sinks_config.read_sinks_config(context)
            feishu_config = config.get("feishu") or {}
            configured_chat = str(feishu_config.get("chat_id") or "")
            if not event_chat_id or (configured_chat and event_chat_id != configured_chat):
                return _toast_response("error", "会话归属不匹配，已拒绝")
            allowed_operators = feishu_config.get("allowed_operators") or []
            if allowed_operators and operator_id not in allowed_operators:
                return _toast_response("error", "当前账号不在允许操作人白名单内")
            if not operator_id:
                return _toast_response("error", "无法识别操作人，已拒绝")
            event_id = _get(data, "header", "event_id", default="")
            if not isinstance(event_id, str):
                event_id = ""
            with self._lock, self._db_lock:
                store = Store.open(context)
                try:
                    delivery = self._resolve_callback_delivery(
                        store,
                        value,
                        context=context,
                        event_chat_id=event_chat_id,
                        event_message_id=event_message_id,
                    )
                    if delivery is None:
                        return _toast_response("error", "交付归属不匹配，已拒绝")
                    try:
                        result = feedback_module.record_feedback(
                            store,
                            delivery_id=int(delivery["delivery_id"]),
                            reply=value.get("reply"),
                            workspace_id=scope_workspace,
                            client_id=scope_client,
                            content_revision=value.get("content_revision"),
                            batch_id=value.get("batch_id")
                            if value.get("batch_id") == delivery.get("batch_id")
                            else None,
                            operator_id=operator_id,
                            event_id=event_id or None,
                            source="feishu_card",
                            allowed_operators=list(allowed_operators),
                        )
                    except (FeedbackInvalid, WorkspaceMismatch) as error:
                        reason = str(error)
                        if "operator_not_allowed" in reason:
                            message = "当前账号不在允许操作人白名单内"
                        elif "event_id_conflict" in reason:
                            message = "事件归属冲突，已拒绝"
                        else:
                            message = "状态变更未通过校验，已拒绝"
                        return _toast_response("error", message)
                    copy = self._snapshot_copy(store, delivery, context)
                    updated_card = build_feishu_card(
                        copy,
                        workspace_id=scope_workspace,
                        client_id=scope_client,
                        delivery_id=value.get("delivery_id"),
                        lead_code=delivery.get("lead_code"),
                        content_revision=delivery.get("content_revision"),
                        message_id=delivery.get("message_id"),
                        batch_id=delivery.get("batch_id"),
                        state=result.get("state"),
                        reply=result.get("reply"),
                        operator_id=operator_id,
                        updated_at=_now(),
                    )
                    label = {
                        "A": "已联系",
                        "B": "未联系",
                        "C": "不感兴趣",
                        "D": "已成单",
                    }.get(result.get("reply"), "已记录")
                    message = (
                        "已记录（重复点击已忽略）：%s" % label
                        if result.get("duplicate")
                        else "已记录：%s" % label
                    )
                    return _toast_response("success", message, updated_card)
                finally:
                    store.close()
        except Exception:
            return _toast_response("error", "处理回调失败，请稍后重试")

    def _resolve_callback_delivery(
        self,
        store,
        value: dict,
        *,
        context,
        event_chat_id: str,
        event_message_id: str,
    ) -> dict | None:
        raw = value.get("delivery_id")
        row = None
        base_select = (
            "SELECT d.*, l.code AS lead_code, l.client AS lead_client, "
            "l.task_id AS lead_task_id, t.workspace_id AS task_workspace "
            "FROM deliveries d JOIN leads l ON l.lead_id = d.lead_id "
            "LEFT JOIN tasks t ON t.task_id = l.task_id "
        )
        if isinstance(raw, int) and not isinstance(raw, bool):
            row = store._connection.execute(
                base_select + "WHERE d.delivery_id = ?",
                (raw,),
            ).fetchone()
        elif isinstance(raw, str) and raw.strip():
            text = raw.strip()
            if text.startswith("task-") and text[5:].isdigit():
                task_row = store._connection.execute(
                    "SELECT authorization_id, lead_id, content_id, target "
                    "FROM delivery_tasks WHERE delivery_task_id = ?",
                    (int(text[5:]),),
                ).fetchone()
                if task_row is not None:
                    row = store._connection.execute(
                        base_select
                        + "WHERE d.authorization_id = ? AND d.lead_id = ? "
                        "AND d.content_id = ? ORDER BY d.delivery_id DESC LIMIT 1",
                        (
                            task_row["authorization_id"],
                            task_row["lead_id"],
                            task_row["content_id"],
                        ),
                    ).fetchone()
            elif text.startswith("auth-"):
                row = store._connection.execute(
                    base_select
                    + "WHERE d.authorization_id = ? ORDER BY d.delivery_id DESC LIMIT 1",
                    (text,),
                ).fetchone()
            elif text.startswith("delivery-") or text.isdigit():
                if text.startswith("delivery-"):
                    row = store._connection.execute(
                        base_select + "WHERE d.delivery_ref = ?",
                        (text,),
                    ).fetchone()
                else:
                    row = store._connection.execute(
                        base_select + "WHERE d.delivery_id = ?",
                        (int(text),),
                    ).fetchone()
        if row is None:
            return None
        delivery = dict(row)
        if delivery.get("lead_client") != context.client:
            return None
        workspace_id = delivery.get("workspace_id") or delivery.get("task_workspace")
        workspace_aliases = {
            context.workspace,
            context.client,
            str(context.workspace).rsplit("/", 1)[-1],
        }
        if workspace_id not in (None, "", *workspace_aliases):
            return None
        if delivery.get("lead_code") != value.get("lead_code"):
            return None
        claimed_revision = value.get("content_revision")
        if (
            claimed_revision not in (None, "")
            and delivery.get("content_revision") is not None
            and claimed_revision != delivery.get("content_revision")
        ):
            return None
        claimed_message = value.get("message_id")
        if (
            claimed_message not in (None, "")
            and delivery.get("message_id") is not None
            and claimed_message != delivery.get("message_id")
        ):
            return None
        claimed_batch = value.get("batch_id")
        if (
            claimed_batch not in (None, "")
            and delivery.get("batch_id") is not None
            and claimed_batch != delivery.get("batch_id")
        ):
            return None
        stored_chat = delivery.get("chat_id")
        if stored_chat and event_chat_id != stored_chat:
            return None
        if configured_chat := str(
            (sinks_config.read_sinks_config(context).get("feishu") or {}).get(
                "chat_id"
            )
            or ""
        ):
            if event_chat_id != configured_chat:
                return None
        external_id = delivery.get("external_id")
        if external_id and event_message_id and event_message_id != external_id:
            return None
        if (
            not external_id
            and event_message_id
            and claimed_message
            and event_message_id != claimed_message
        ):
            return None
        return delivery

    @staticmethod
    def _snapshot_copy(store, delivery: dict, context) -> dict:
        raw = delivery.get("card_snapshot_json")
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                if isinstance(parsed.get("card_copy"), dict):
                    return parsed["card_copy"]
                return parsed
        lead = store.lead_context(int(delivery["lead_id"]))
        if lead is not None:
            try:
                from .card_copy import generate_card_copy

                return generate_card_copy(
                    store,
                    lead,
                    context=context,
                    allow_llm=False,
                )
            except Exception:
                pass
        return {
            "lead_code": delivery.get("lead_code") or "",
            "title": delivery.get("lead_code") or "线索",
            "platform_label": "未知平台",
        }

    start = start_workspace
    stop = stop_workspace
    stop_all = shutdown


__all__ = ["FeishuWSConfigError", "FeishuWSManager"]
