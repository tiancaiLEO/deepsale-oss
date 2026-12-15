"""Shared helpers for the Phase 2A offline console tests."""

from __future__ import annotations

import http.client
import json
import sqlite3
import time
from pathlib import Path

from deepsale.launcher import start_service
from deepsale.service import HOST, _Settings

TERMINAL = ("completed", "stopped", "failed", "interrupted")


def settings(**kwargs):
    kwargs.setdefault("run_step_delay", 0.0)
    return _Settings(**kwargs)


def start_single(root, **kwargs):
    return start_service(
        Path(root),
        mode="self-hosted",
        client="default",
        settings=kwargs.pop("settings", settings()),
        **kwargs,
    )


def start_agency(root, client, clients=("client_alpha", "client_beta"), **kwargs):
    return start_service(
        Path(root),
        mode="agency",
        clients=tuple(clients),
        client=client,
        settings=kwargs.pop("settings", settings()),
        **kwargs,
    )


def raw(port, method, path, payload=None, *, credential=None, headers=None):
    connection = http.client.HTTPConnection(HOST, port, timeout=10)
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request_headers = {"Content-Type": "application/json"} if body is not None else {}
    if headers:
        request_headers.update(headers)
    if credential is not None:
        request_headers["X-Instance-Token"] = credential
    try:
        connection.request(method, path, body=body, headers=request_headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read().decode("utf-8"))
    finally:
        connection.close()


def start_run(client, pack_name, version="1.0.0", **extra):
    payload = {
        "pack": {"name": pack_name, "version": version},
        "source": "sample",
    }
    payload.update(extra)
    return client.v1_start_run(payload)


def wait_run(client, run_id, timeout=10.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = client.v1_run(run_id)["run"]
        if last["status"] in TERMINAL:
            return last
        time.sleep(0.02)
    raise AssertionError("run did not finish: %r" % (last,))


def run_sample(client, pack_name, version="1.0.0", **extra):
    started = start_run(client, pack_name, version, **extra)
    return wait_run(client, started["run_id"])


def rows(handle, sql, params=()):
    connection = sqlite3.connect(str(handle.context.db_path))
    connection.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in connection.execute(sql, params).fetchall()]
    finally:
        connection.close()


def scalar(handle, sql, params=()):
    connection = sqlite3.connect(str(handle.context.db_path))
    try:
        row = connection.execute(sql, params).fetchone()
        return row[0] if row is not None else None
    finally:
        connection.close()


def pending_leads(client, **query):
    return [
        lead
        for lead in client.v1_leads(state="pending_review", **query)["leads"]
        if lead["state"] == "pending_review"
    ]
