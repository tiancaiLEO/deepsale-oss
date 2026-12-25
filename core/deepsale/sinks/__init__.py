"""Offline sink adapters and their single delivery result shape.

A sink is the only place a local decision becomes something outside the ledger.
It receives an already authorized payload and returns one of three outcomes:

* ``success``    the target accepted the content;
* ``failed``     the target explicitly refused it, so a retry is safe;
* ``ambiguous``  the call timed out or the answer could not be verified, so the
  delivery must be reconciled before anything is sent again.

The simulated adapters are deterministic and never touch the network. They are
the default sinks for the first phase; a real adapter can implement the same
protocol later.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

SUCCESS = "success"
FAILED = "failed"
AMBIGUOUS = "ambiguous"
OUTCOMES = (SUCCESS, FAILED, AMBIGUOUS)
_SUCCESS_WORDS = frozenset({"success", "ok", "sent", "delivered", "accepted"})
_FAILED_WORDS = frozenset({"failed", "failure", "error", "refused", "rejected"})
_AMBIGUOUS_WORDS = frozenset({"ambiguous", "timeout", "timed_out", "unknown", "needs_reconcile"})


@dataclass(frozen=True)
class SinkResult:
    """One normalized external result; no business state lives here."""

    status: str
    detail: str = ""
    external_id: str | None = None
    chat_id: str | None = None

    def __post_init__(self) -> None:
        if self.status not in OUTCOMES:
            raise ValueError("unknown_sink_outcome")


def normalize_result(value) -> SinkResult:
    """Accept our result object or a small dict/bool from a test adapter."""
    if isinstance(value, SinkResult):
        return value
    if isinstance(value, bool):
        return SinkResult(SUCCESS if value else FAILED, "" if value else "sink_refused")
    if isinstance(value, dict):
        status = str(value.get("status") or value.get("outcome") or "").strip().casefold()
        detail = str(value.get("detail") or value.get("reason") or "")
        external = value.get("external_id")
        chat = value.get("chat_id")
        if status in _SUCCESS_WORDS:
            return SinkResult(SUCCESS, detail, external, chat)
        if status in _FAILED_WORDS:
            return SinkResult(FAILED, detail, external, chat)
        if status in _AMBIGUOUS_WORDS:
            return SinkResult(AMBIGUOUS, detail, external, chat)
    return SinkResult(AMBIGUOUS, "sink_outcome_unknown")


@runtime_checkable
class SinkAdapter(Protocol):
    """A single-write-only external target."""

    def deliver(self, payload: dict, target: str) -> SinkResult: ...


@dataclass
class SimulatedIMCardSink:
    """An offline execution-card channel that counts only accepted cards."""

    fail_times: int = 0
    ambiguous_times: int = 0
    attempts: int = 0
    cards: list = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def deliver(self, payload: dict, target: str) -> SinkResult:
        with self._lock:
            self.attempts += 1
            if self.ambiguous_times > 0:
                self.ambiguous_times -= 1
                return SinkResult(AMBIGUOUS, "simulated_timeout")
            if self.fail_times > 0:
                self.fail_times -= 1
                return SinkResult(FAILED, "simulated_refusal")
            self.cards.append(
                {
                    "target": target,
                    "message_id": payload.get("message_id"),
                    "object_key": payload.get("object_key"),
                    "payload_hash": payload.get("payload_hash"),
                }
            )
            return SinkResult(SUCCESS, external_id="card-%d" % len(self.cards))

    @property
    def card_count(self) -> int:
        with self._lock:
            return len(self.cards)

    @property
    def execution_cards(self) -> int:
        return self.card_count

    def reset_failures(self) -> None:
        with self._lock:
            self.fail_times = 0
            self.ambiguous_times = 0
