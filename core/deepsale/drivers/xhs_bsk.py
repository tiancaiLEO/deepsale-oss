"""Read-only free source line: the isolated bsk 0.6.0 CLI.

The only accepted configuration is an explicit dedicated environment stored in
this workspace's ``secrets.env``:

* ``DEEPSALE_BSK_HOME``       absolute dedicated BSK home directory
* ``DEEPSALE_BSK_BROWSER``    the dedicated browser instance id (never the first)
* ``DEEPSALE_BSK_SCOPE``      an explicit dedicated caller scope
* ``DEEPSALE_BSK_DEDICATED=1`` explicit confirmation that both are dedicated

Every child process runs with ``BSK_AUTO_START=0``, a minimal environment and
paths under this workspace's ``tmp`` directory. Only the documented read-only
CLI surface is exposed: ``status``, ``open``, ``sync``, ``navigate``, ``read``,
``click`` on a verified snapshot link reference, and a self-scoped ``close``
used only to recover this workspace's own session when a dynamic page changes
the strict observation. There is no subcommand for writing, interacting,
scrolling, evaluating scripts or starting a daemon, and no arbitrary URL or
CSS-selector click is ever issued.

Quotas and safety state are persisted per workspace under ``run/bsk_usage.json``
and ``run/env_guard.json`` so a restart or a different industry pack never
resets them:

* bounded per-round search/detail/comment limits, no pagination, no retry;
* a configurable minimum between collection batches (default 45s);
* a daily page-load quota (default 120/day) with an optional explicit lifetime
  cap preserved for backwards compatibility, atomically consumed before each
  load;
* already-read notes are skipped, failures cool down, zero-output searches stop;
* login/verification/rate-limit/risk/takeover signals stop on the first hit and
  wall the workspace for human resume; ordinary environment errors need two
  consecutive hits before the same single risk wall trips.
"""

from __future__ import annotations

import json
import hashlib
import math
import os
import random
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit

from ..adapters.xiaohongshu import (
    PLATFORM,
    XiaohongshuAdapter,
    build_comment_records,
    build_post_record,
    canonical_note_url,
    canonical_search_url,
    detect_note_unavailable,
    is_official_url,
    note_deliverable_url,
    normalize_timestamp,
    safe_note_source_url,
    valid_xsec_token,
    validate_note_id,
)
from ..env_guard import EnvironmentGuard
from ..gates import GateError, RiskGuard
from ..state import StateError, StateStore, owned_state_store
from ..timeval import normalize_publish_time
from ..workspace import WorkspaceError

DRIVER_ID = "bsk-readonly"
SOURCE_ID = "bsk"
_ALLOWED_SUBCOMMANDS = frozenset(
    {"status", "open", "sync", "navigate", "read", "click", "close"}
)
_THROTTLED_SUBCOMMANDS = frozenset({"open", "navigate", "click"})
_REACHED_OK_VALUES = frozenset({"load", "domcontentloaded", "networkidle", "commit"})
_ALLOWED_READ_SELECTORS = frozenset(
    {
        "body",
        ".author-container a",
        ".comments-container .comment-item",
        "section.note-item",
    }
)
_FORBIDDEN_FLAGS = frozenset(
    {
        "--focus",
        "--button",
        "--click-count",
        "--modifiers",
        "--image-x",
        "--image-y",
        "--capture",
        "--script",
        "--evaluate",
        "--fill",
        "--drag",
        "--upload",
        "--download",
    }
)
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")
_IDLE_SESSION_REASONS = frozenset({"session_idle_timeout"})
_MAX_TAB_ID = (1 << 53) - 1
_READ_DOM_SCOPE = "current_dom"
_REF_RE = re.compile(r"^@e[0-9]{1,6}$")
_LINK_LINE_RE = re.compile(
    r"(@e[0-9]{1,6})\s+link(?:\s+[\"']([^\"']*)[\"'])?(?=\s|$)",
    re.IGNORECASE,
)
_NOTE_PATH_RE = re.compile(r"^/(?:search_result|explore)/([A-Za-z0-9_-]{24})$")
_AUTHOR_PATH_RE = re.compile(r"^/user/profile/([A-Za-z0-9_-]{6,64})/?$")
_COMMENT_ID_RE = re.compile(r"^(?:comment-)?([A-Za-z0-9_-]{24})$")
_DATE_RE = re.compile(r"((?:19|20)\d{2})[-年./](\d{1,2})[-月./](\d{1,2})")
_GENERIC_LINK_LABELS = frozenset(
    {
        "首页",
        "发现",
        "发布",
        "登录",
        "注册",
        "通知",
        "消息",
        "我",
        "我的",
        "帮助",
        "关于",
        "隐私",
        "设置",
        "搜索",
        "更多",
        "探索",
        "视频",
        "直播",
        "购物",
        "附近",
        "精选",
        "推荐",
        "反馈",
        "客服",
        "下载",
    }
)
_SIGNED_OUT_TITLES = frozenset(
    {
        "未登录",
        "登录",
        "登录/注册",
        "登录注册",
        "sign in",
        "log in",
        "login",
        "登录后查看",
    }
)
_SESSION_MISSING_MARKERS = (
    "no active session",
    "no session",
    "no active tab",
    "no browser session",
    "session not found",
    "session missing",
    "session does not exist",
    "scope not found",
    "no scope",
    "unknown scope",
    "scope does not exist",
    "no such scope",
    "not initialized",
    "uninitialized",
    "no open session",
    "no_open_session",
    "no_active_session",
    "not_open",
    "会话不存在",
    "未找到会话",
    "没有活动",
    "未打开",
)
_HUMAN_MARKERS = (
    (
        "user_aborted",
        (
            "user_aborted",
            "user aborted",
            "aborted_by_user",
            "user_cancelled",
            "用户中止",
        ),
    ),
    (
        "takeover_abnormal",
        (
            "takeover",
            "taken_over",
            "tab_taken_over",
            "接管异常",
            "接管冲突",
            "control_lost",
            "session_lost",
            "cooperate_conflict",
        ),
    ),
    (
        "login_required",
        (
            "登录后查看",
            "请先登录",
            "请登录后查看",
            "扫码登录",
            "手机号登录",
            "验证码登录",
            "登录已过期",
            "登录失效",
            "请完成登录",
            "账号登录异常",
            "login_required",
            "not_logged_in",
            "login wall",
        ),
    ),
    (
        "captcha_required",
        (
            "安全验证",
            "滑块验证",
            "拖动滑块",
            "滑动验证",
            "人机验证",
            "平台验证",
            "身份验证",
            "安全校验",
            "请完成验证",
            "完成验证",
            "验证码错误",
            "请输入验证码",
            "captcha_required",
            "verify_required",
            "verification_required",
            "captcha",
        ),
    ),
    (
        "rate_limited",
        (
            "请求过于频繁",
            "操作过于频繁",
            "访问过于频繁",
            "频繁访问",
            "rate_limited",
            "rate limit",
            "too_many_requests",
            "throttle_limited",
        ),
    ),
    (
        "restricted_page",
        (
            "风控拦截",
            "账号风控",
            "账号存在风险",
            "当前页面无法访问",
            "访问受限",
            "访问异常",
            "risk_control",
            "restricted_page",
            "risk_limited",
            "account_restricted",
            "unusual traffic",
            "unusual activity",
        ),
    ),
    (
        "access_restricted",
        (
            "300013",
            "异常访问",
        ),
    ),
)
_ERROR_PAGE_MARKERS = (
    "页面不存在",
    "内容不存在",
    "页面加载失败",
    "加载失败，请重试",
    "出错了",
    "系统异常",
    "服务异常",
    "网络异常，请稍后重试",
    "网络繁忙",
    "访问失败",
    "打开失败",
    "404 not found",
    "page not found",
    "something went wrong",
    "error page",
)
_ENV_ALLOWLIST = (
    "SYSTEMROOT",
    "WINDIR",
    "PATHEXT",
    "COMSPEC",
    "SYSTEMDRIVE",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
)
_CLI_DETAIL_CODES = frozenset(
    {"daemon_not_running", "browser_offline", "cli_argument_error"}
)
_CLI_DETAIL_MARKERS = (
    (
        "daemon_not_running",
        ("automatic daemon startup is disabled", "ensure daemon is running"),
    ),
    (
        "browser_offline",
        ("browser not connected", "no browser"),
    ),
    (
        "cli_argument_error",
        ("unrecognized", "unexpected argument"),
    ),
)
_MAX_SEARCHES_DEFAULT = 3
_MAX_SEARCHES_BOUNDS = (1, 6)
_MAX_DETAILS_DEFAULT = 15
_MAX_DETAILS_BOUNDS = (1, 25)
_MAX_COMMENTS_DEFAULT = 10
_MAX_COMMENTS_BOUNDS = (0, 20)
_MAX_LINK_READS_DEFAULT = 30
_MAX_LINK_READS_BOUNDS = (1, 60)
_DEFAULT_BATCH_INTERVAL_S = 45
_MIN_BATCH_INTERVAL_S = _DEFAULT_BATCH_INTERVAL_S
_DEFAULT_MIN_INTERVAL_S = 3.0
_PAGE_INTERVAL_MIN_S = 2.5
_PAGE_INTERVAL_MAX_S = 4.5
_MAX_DAILY_LOADS_DEFAULT = 120
_MAX_DAILY_LOADS_BOUNDS = (1, 800)
ADAPTIVE_DAILY_MIN = 120
ADAPTIVE_DAILY_MAX = 800
ADAPTIVE_STEP_UP = 20
ADAPTIVE_STEP_DOWN = 40
ADAPTIVE_USE_RATIO_NUM = 9
ADAPTIVE_USE_RATIO_DEN = 10
REAL_WALL_COOLDOWN_S = 6 * 3600
QUERY_COOLDOWN_DEFAULT_S = 2 * 3600
TRUE_WALL_CODES = frozenset(
    {
        "captcha_required",
        "login_required",
        "rate_limited",
        "restricted_page",
        "access_restricted",
        "risk_wall",
        "risk_limited",
        "account_restricted",
    }
)
_MAX_ROUND_LOADS_DEFAULT = 25
_MAX_ROUND_LOADS_BOUNDS = (1, 30)
_MAX_SEARCH_CANDIDATES = 20
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_TRACKED_READS = 500
_MAX_TRACKED_QUERIES = 500
_MAX_QUERY_COOLDOWN_S = 7 * 86400
_USAGE_FILENAME = "bsk_usage.json"
_OWNER_FILENAME = ".deepsale-owner.json"
_LOGIN_STATUSES = frozenset(
    {
        "not_checked",
        "connected",
        "session_active",
        "login_required",
        "browser_unavailable",
    }
)
_MAX_SETTLE_STEPS_DEFAULT = 2
_MAX_SETTLE_STEPS_BOUNDS = (0, 4)
_SETTLE_DELAY_DEFAULT_S = 0.2

# Re-entrant so a cyclic GC finalizer releasing an older lease cannot deadlock
# a lease acquisition running on the same thread.
_LEASE_GUARD = threading.RLock()
_LEASES: dict[str, dict] = {}


def _lock_fd_nonblocking(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_fd(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


class _BrowserLease:
    """Process-safe, thread-reentrant lease for one dedicated browser."""

    def __init__(self, home: Path, browser: str) -> None:
        lease_suffix = hashlib.sha256(browser.encode("utf-8")).hexdigest()[:12]
        self.path = Path(home) / (".deepsale-browser-%s.lock" % lease_suffix)
        self.key = os.path.normcase(os.path.abspath(self.path))
        self.held = False
        self.fd: int | None = None

    def acquire(self) -> None:
        ident = threading.get_ident()
        with _LEASE_GUARD:
            entry = _LEASES.get(self.key)
            if entry is not None:
                if entry["thread"] == ident:
                    entry["depth"] += 1
                    self.held = True
                    return
                raise BskBlocked("browser_busy")
            try:
                fd = os.open(
                    str(self.path),
                    os.O_CREAT | os.O_RDWR,
                    0o600,
                )
            except OSError:
                raise BskBlocked("browser_lock_unavailable") from None
            try:
                if os.fstat(fd).st_size < 1:
                    os.write(fd, b"\0")
                _lock_fd_nonblocking(fd)
            except OSError:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise BskBlocked("browser_busy") from None
            _LEASES[self.key] = {
                "thread": ident,
                "depth": 1,
                "fd": fd,
            }
            self.fd = fd
            self.held = True

    def release(self) -> None:
        if not self.held:
            return
        self.held = False
        with _LEASE_GUARD:
            entry = _LEASES.get(self.key)
            if entry is None:
                return
            entry["depth"] -= 1
            if entry["depth"] > 0:
                return
            _LEASES.pop(self.key, None)
            fd = entry.get("fd")
            if isinstance(fd, int):
                _unlock_fd(fd)
                try:
                    os.close(fd)
                except OSError:
                    pass
            self.fd = None

    def __del__(self) -> None:
        try:
            self.release()
        except Exception:
            pass


class BskConfigError(RuntimeError):
    code = "bsk_config_error"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


CONFIG_ERROR = BskConfigError


class BskEnvironmentError(RuntimeError):
    code = "bsk_environment_error"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class BskCliError(BskEnvironmentError):
    code = "bsk_cli_error"

    def __init__(
        self,
        reason: str,
        *,
        session_missing: bool = False,
        session_idle_timeout: bool = False,
        idle_sid: str | None = None,
        error_payload: dict | None = None,
        cli_command: str | None = None,
        exit_code: int | None = None,
        detail: str | None = None,
    ) -> None:
        self.session_missing = bool(session_missing)
        self.session_idle_timeout = bool(session_idle_timeout)
        self.idle_sid = idle_sid
        self.error_payload = error_payload
        self.cli_command = (
            cli_command
            if isinstance(cli_command, str)
            and cli_command in _ALLOWED_SUBCOMMANDS
            else None
        )
        self.exit_code = (
            int(exit_code)
            if isinstance(exit_code, int)
            and not isinstance(exit_code, bool)
            and 0 <= exit_code <= 255
            else None
        )
        self.detail = (
            detail
            if isinstance(detail, str) and detail in _CLI_DETAIL_CODES
            else None
        )
        super().__init__(reason)


class BskHumanRequired(RuntimeError):
    """A platform or takeover signal that stops immediately for a human."""

    code = "bsk_human_required"

    def __init__(
        self, reason: str, *, error_payload: dict | None = None
    ) -> None:
        self.reason = reason
        self.error_payload = (
            error_payload if isinstance(error_payload, dict) else None
        )
        super().__init__(reason)


class BskBlocked(RuntimeError):
    code = "bsk_blocked"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class BskNoteUnavailable(RuntimeError):
    code = "bsk_note_unavailable"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class BskRenderPending(BskEnvironmentError):
    """Same-page snapshot is not rendered yet; bounded read-only wait allowed."""

    def __init__(self, reason: str = "render_pending") -> None:
        super().__init__(reason)


@dataclass(frozen=True)
class BskConfig:
    home: Path = field(repr=False)
    browser: str = field(repr=False)
    scope: str = field(repr=False)
    bsk_bin: str = field(repr=False)
    timeout_s: float = 20.0
    min_interval_s: float = _DEFAULT_MIN_INTERVAL_S
    cooldown_s: int = 60
    ocr: bool = False
    max_total_loads: int = _MAX_DAILY_LOADS_DEFAULT
    explicit_total_cap: bool = False
    max_daily_loads: int = _MAX_DAILY_LOADS_DEFAULT
    max_round_loads: int = _MAX_ROUND_LOADS_DEFAULT
    min_batch_interval_s: int = _MIN_BATCH_INTERVAL_S
    max_link_reads: int = _MAX_LINK_READS_DEFAULT
    max_settle_steps: int = _MAX_SETTLE_STEPS_DEFAULT
    settle_delay_s: float = _SETTLE_DELAY_DEFAULT_S
    query_cooldown_s: int = 0
    uses_adaptive_daily: bool = True
    explicit_daily_limit: bool = False

    def __repr__(self) -> str:
        return "BskConfig(configured=True, ocr=%r, max_total_loads=%d)" % (
            self.ocr,
            self.max_total_loads,
        )

    @classmethod
    def from_workspace(cls, context) -> "BskConfig":
        def read(key):
            try:
                value = context.read_credential(key)
            except Exception:
                return None
            if not isinstance(value, str):
                return None
            text = value.strip()
            if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
                text = text[1:-1]
            return text or None

        required = ("DEEPSALE_BSK_HOME", "DEEPSALE_BSK_BROWSER", "DEEPSALE_BSK_SCOPE")
        missing = [key for key in required if read(key) is None]
        if missing:
            raise BskConfigError("missing:%s" % ",".join(missing))
        if (read("DEEPSALE_BSK_DEDICATED") or "").strip().casefold() not in (
            "1",
            "true",
            "yes",
            "on",
        ):
            raise BskConfigError("dedicated_not_confirmed")
        browser = read("DEEPSALE_BSK_BROWSER") or ""
        scope = read("DEEPSALE_BSK_SCOPE") or ""
        for name, value in (("browser", browser), ("scope", scope)):
            if not _SAFE_TOKEN.match(value) or value.casefold() in ("all", "*"):
                raise BskConfigError("invalid_%s" % name)
        raw_home = read("DEEPSALE_BSK_HOME") or ""
        candidate = Path(raw_home)
        if not candidate.is_absolute():
            raise BskConfigError("bsk_home_not_absolute")
        try:
            if candidate.is_symlink() or not candidate.is_dir():
                raise BskConfigError("bsk_home_missing")
        except OSError:
            raise BskConfigError("bsk_home_missing") from None
        resolved_home = Path(os.path.realpath(candidate))
        default_home = Path(os.path.realpath(Path.home() / ".bsk"))
        if os.path.normcase(str(resolved_home)) == os.path.normcase(str(default_home)):
            raise BskConfigError("default_bsk_home_forbidden")
        _validate_home_path(context, resolved_home)
        bsk_bin = read("DEEPSALE_BSK_BIN") or "bsk"
        if os.path.sep in bsk_bin or (os.path.altsep and os.path.altsep in bsk_bin):
            if not Path(bsk_bin).is_absolute():
                raise BskConfigError("bsk_bin_not_absolute")
        timeout_s = 20.0
        raw_timeout = read("DEEPSALE_BSK_TIMEOUT_S")
        if raw_timeout is not None:
            try:
                timeout_s = float(raw_timeout)
            except ValueError:
                raise BskConfigError("invalid_timeout") from None
        if not (0 < timeout_s <= 120):
            raise BskConfigError("invalid_timeout")
        min_interval_s = _DEFAULT_MIN_INTERVAL_S
        raw_interval = read("DEEPSALE_BSK_MIN_INTERVAL_S")
        if raw_interval is not None:
            try:
                min_interval_s = float(raw_interval)
            except ValueError:
                raise BskConfigError("invalid_min_interval") from None
        if not (0 <= min_interval_s <= 60):
            raise BskConfigError("invalid_min_interval")
        cooldown_s = 60
        raw_cooldown = read("DEEPSALE_BSK_COOLDOWN_S")
        if raw_cooldown is not None:
            try:
                cooldown_s = int(raw_cooldown)
            except ValueError:
                raise BskConfigError("invalid_cooldown") from None
        if not (0 <= cooldown_s <= 86400):
            raise BskConfigError("invalid_cooldown")
        ocr = (read("DEEPSALE_BSK_OCR") or "").strip().casefold() in ("1", "true", "yes", "on")
        max_daily_loads = _MAX_DAILY_LOADS_DEFAULT
        raw_daily = read("DEEPSALE_BSK_MAX_DAILY_LOADS")
        explicit_daily_limit = raw_daily is not None
        if raw_daily is not None:
            try:
                max_daily_loads = int(raw_daily)
            except ValueError:
                raise BskConfigError("invalid_max_daily_loads") from None
            low, high = _MAX_DAILY_LOADS_BOUNDS
            if not (low <= max_daily_loads <= high):
                raise BskConfigError("invalid_max_daily_loads")
        max_round_loads = _MAX_ROUND_LOADS_DEFAULT
        raw_round = read("DEEPSALE_BSK_MAX_ROUND_LOADS")
        if raw_round is not None:
            try:
                max_round_loads = int(raw_round)
            except ValueError:
                raise BskConfigError("invalid_max_round_loads") from None
            low, high = _MAX_ROUND_LOADS_BOUNDS
            if not (low <= max_round_loads <= high):
                raise BskConfigError("invalid_max_round_loads")
        raw_cap = read("DEEPSALE_BSK_MAX_TOTAL_LOADS")
        explicit_total_cap = raw_cap is not None
        if raw_cap is not None:
            try:
                max_total_loads = int(raw_cap)
            except ValueError:
                raise BskConfigError("invalid_max_total_loads") from None
            if not (0 <= max_total_loads <= 100000):
                raise BskConfigError("invalid_max_total_loads")
        else:
            max_total_loads = max_daily_loads
        uses_adaptive_daily = raw_daily is None and raw_cap is None
        if uses_adaptive_daily:
            # Neither cap was configured explicitly: follow the persisted
            # workspace adaptive limit (default 120, clamped to 120..800).
            try:
                adaptive = BskUsage(context).adaptive_daily_limit()
            except Exception:
                adaptive = _MAX_DAILY_LOADS_DEFAULT
            adaptive = max(ADAPTIVE_DAILY_MIN, min(ADAPTIVE_DAILY_MAX, int(adaptive)))
            max_daily_loads = adaptive
            max_total_loads = adaptive
        min_batch_interval_s = _MIN_BATCH_INTERVAL_S
        raw_batch = read("DEEPSALE_BSK_MIN_BATCH_INTERVAL_S")
        if raw_batch is not None:
            try:
                min_batch_interval_s = int(raw_batch)
            except ValueError:
                raise BskConfigError("invalid_batch_interval") from None
            if not (0 <= min_batch_interval_s <= 7 * 86400):
                raise BskConfigError("invalid_batch_interval")
        max_link_reads = _MAX_LINK_READS_DEFAULT
        raw_links = read("DEEPSALE_BSK_MAX_LINK_READS")
        if raw_links is not None:
            try:
                max_link_reads = int(raw_links)
            except ValueError:
                raise BskConfigError("invalid_max_link_reads") from None
            low, high = _MAX_LINK_READS_BOUNDS
            if not (low <= max_link_reads <= high):
                raise BskConfigError("invalid_max_link_reads")
        max_settle_steps = _MAX_SETTLE_STEPS_DEFAULT
        raw_settle = read("DEEPSALE_BSK_MAX_SETTLE_STEPS")
        if raw_settle is not None:
            try:
                max_settle_steps = int(raw_settle)
            except ValueError:
                raise BskConfigError("invalid_max_settle_steps") from None
            low, high = _MAX_SETTLE_STEPS_BOUNDS
            if not (low <= max_settle_steps <= high):
                raise BskConfigError("invalid_max_settle_steps")
        settle_delay_s = _SETTLE_DELAY_DEFAULT_S
        raw_delay = read("DEEPSALE_BSK_SETTLE_DELAY_S")
        if raw_delay is not None:
            try:
                settle_delay_s = float(raw_delay)
            except ValueError:
                raise BskConfigError("invalid_settle_delay") from None
            if not (0 <= settle_delay_s <= 2.0):
                raise BskConfigError("invalid_settle_delay")
        query_cooldown_s = 0
        raw_query_cooldown = read("DEEPSALE_BSK_QUERY_COOLDOWN_S")
        if raw_query_cooldown is not None:
            try:
                query_cooldown_s = int(raw_query_cooldown)
            except ValueError:
                raise BskConfigError("invalid_query_cooldown") from None
            if not (0 <= query_cooldown_s <= _MAX_QUERY_COOLDOWN_S):
                raise BskConfigError("invalid_query_cooldown")
        return cls(
            home=resolved_home,
            browser=browser,
            scope=scope,
            bsk_bin=bsk_bin,
            timeout_s=timeout_s,
            min_interval_s=min_interval_s,
            cooldown_s=cooldown_s,
            ocr=ocr,
            max_total_loads=max_total_loads,
            explicit_total_cap=explicit_total_cap,
            max_daily_loads=max_daily_loads,
            max_round_loads=max_round_loads,
            min_batch_interval_s=min_batch_interval_s,
            max_link_reads=max_link_reads,
            max_settle_steps=max_settle_steps,
            settle_delay_s=settle_delay_s,
            query_cooldown_s=query_cooldown_s,
            uses_adaptive_daily=uses_adaptive_daily,
            explicit_daily_limit=explicit_daily_limit,
        )


def _now_local(now=None) -> datetime:
    if isinstance(now, datetime):
        value = now
    else:
        value = datetime.now().astimezone()
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return value


def _today_key(now=None) -> str:
    return _now_local(now).date().isoformat()


def _normalize_query_key(query) -> str:
    if not isinstance(query, str):
        return ""
    return " ".join(query.strip().casefold().split())


def _safe_wall_code(value) -> str:
    text = str(value or "").strip()
    return text if _SAFE_ID.match(text) else "risk_wall"


def _adaptive_threshold(limit: int) -> int:
    return (
        int(limit) * ADAPTIVE_USE_RATIO_NUM + ADAPTIVE_USE_RATIO_DEN - 1
    ) // ADAPTIVE_USE_RATIO_DEN


def _scope_fingerprint(config: BskConfig) -> str:
    material = "%s\0%s\0%s" % (
        os.path.normcase(str(config.home)),
        config.browser,
        config.scope,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def _owner_identity(context) -> str:
    material = "%s\0%s" % (
        os.path.normcase(os.path.realpath(context.root)),
        context.workspace,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def _is_within(path: Path, parent: Path) -> bool:
    try:
        return os.path.commonpath(
            [os.path.normcase(str(path)), os.path.normcase(str(parent))]
        ) == os.path.normcase(str(parent))
    except ValueError:
        return False


def _read_home_owner(marker: Path) -> str | None:
    """Return the recorded owner identity, or None when the marker is invalid."""
    if os.path.islink(marker):
        return None
    try:
        info = os.lstat(marker)
    except FileNotFoundError:
        return None
    except OSError:
        return None
    if not os.path.isfile(marker) or getattr(info, "st_nlink", 1) != 1:
        return None
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return None
    owner = payload.get("owner")
    if not isinstance(owner, str) or len(owner) != 32:
        return None
    return owner


def _validate_home_owner(context, home: Path) -> None:
    marker = Path(home) / _OWNER_FILENAME
    if not os.path.lexists(marker):
        return
    owner = _read_home_owner(marker)
    if owner is None:
        raise BskConfigError("bsk_home_owner_abnormal")
    if owner != _owner_identity(context):
        raise BskConfigError("bsk_home_owned_by_other")


def _claim_home_owner(context, home: Path) -> None:
    marker = Path(home) / _OWNER_FILENAME
    identity = _owner_identity(context)
    payload = json.dumps(
        {"version": 1, "owner": identity}, ensure_ascii=False, sort_keys=True
    ).encode("utf-8")
    try:
        fd = os.open(str(marker), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        for _ in range(20):
            owner = _read_home_owner(marker)
            if owner is not None:
                if owner != identity:
                    raise BskConfigError("bsk_home_owned_by_other")
                return
            time.sleep(0.01)
        raise BskConfigError("bsk_home_owner_abnormal") from None
    except OSError:
        raise BskBlocked("bsk_home_not_writable") from None
    try:
        os.write(fd, payload)
    except OSError:
        try:
            os.close(fd)
        finally:
            try:
                os.unlink(marker)
            except OSError:
                pass
        raise BskBlocked("bsk_home_not_writable") from None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _validate_home_path(context, home: Path) -> None:
    """Refuse another workspace's directory before any marker or lock write."""
    workspaces_root = Path(os.path.realpath(Path(context.root) / "workspaces"))
    own_base = Path(os.path.realpath(context.base_dir))
    if _is_within(home, workspaces_root) and not _is_within(home, own_base):
        raise BskConfigError("bsk_home_foreign_workspace")
    _validate_home_owner(context, home)


def _parse_time(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return parsed


def _rollover_usage_day(data: dict, now) -> None:
    """Settle the previous running day and reset today's counters.

    A completed day with zero real verification walls and at least 90% of its
    adaptive ceiling used raises the persisted ceiling by 20 (capped at 800).
    """
    today = _today_key(now)
    previous = data.get("day")
    if previous is None:
        data["day"] = today
        data["loads_today"] = 0
        data["real_wall_day"] = today
        return
    if previous == today:
        return
    limit = int(data.get("adaptive_daily_limit", ADAPTIVE_DAILY_MIN))
    hits = int(data.get("day_real_wall_hits", 0))
    loads_previous = int(data.get("loads_today", 0))
    if (
        hits == 0
        and data.get("last_adjusted_day") != previous
        and loads_previous > 0
        and loads_previous >= _adaptive_threshold(limit)
    ):
        data["adaptive_daily_limit"] = min(
            ADAPTIVE_DAILY_MAX, limit + ADAPTIVE_STEP_UP
        )
        data["last_adjusted_day"] = previous
    data["day"] = today
    data["loads_today"] = 0
    data["day_real_wall_hits"] = 0
    data["real_wall_day"] = today


def _maybe_raise_adaptive_today(data: dict, now) -> None:
    today = _today_key(now)
    if data.get("last_adjusted_day") == today:
        return
    if int(data.get("day_real_wall_hits", 0)) > 0:
        return
    limit = int(data.get("adaptive_daily_limit", ADAPTIVE_DAILY_MIN))
    loads_today = int(data.get("loads_today", 0))
    if loads_today > 0 and loads_today >= _adaptive_threshold(limit):
        data["adaptive_daily_limit"] = min(
            ADAPTIVE_DAILY_MAX, limit + ADAPTIVE_STEP_UP
        )
        data["last_adjusted_day"] = today


def _effective_daily_limit(data: dict, config: "BskConfig") -> int:
    if getattr(config, "explicit_daily_limit", False):
        return int(config.max_daily_loads)
    if getattr(config, "explicit_total_cap", False):
        return int(config.max_daily_loads)
    if getattr(config, "uses_adaptive_daily", True):
        return int(data.get("adaptive_daily_limit", config.max_daily_loads))
    return int(config.max_daily_loads)


class BskUsage:
    """Persisted workspace-scoped load counter, batch clock and read ledger."""

    def __init__(self, context) -> None:
        self.state = owned_state_store(
            context, context.base_dir / "run" / _USAGE_FILENAME
        )

    @staticmethod
    def _normalize(raw, *, initial: bool = False) -> dict:
        if not isinstance(raw, dict):
            raise ValueError("usage_not_object")
        if not initial:
            required = {
                "loads",
                "last_batch_at",
                "read_notes",
                "session",
                "login_status",
            }
            if not required <= set(raw):
                raise ValueError("usage_incomplete")
        loads = raw.get("loads", 0)
        if isinstance(loads, bool) or not isinstance(loads, int) or loads < 0:
            raise ValueError("usage_loads_invalid")
        raw_day = raw.get("day")
        if raw_day is None:
            day = None
        else:
            if not isinstance(raw_day, str) or not _DAY_RE.match(raw_day):
                raise ValueError("usage_day_invalid")
            try:
                date.fromisoformat(raw_day)
            except ValueError:
                raise ValueError("usage_day_invalid")
            day = raw_day
        loads_today = raw.get("loads_today", 0)
        if (
            isinstance(loads_today, bool)
            or not isinstance(loads_today, int)
            or loads_today < 0
        ):
            raise ValueError("usage_loads_today_invalid")
        if day is None:
            loads_today = 0
        last_batch_at = raw.get("last_batch_at")
        if last_batch_at is not None:
            if not isinstance(last_batch_at, str) or not last_batch_at.strip():
                raise ValueError("usage_last_batch_invalid")
            if _parse_time(last_batch_at) is None:
                raise ValueError("usage_last_batch_invalid")
        raw_notes = raw.get("read_notes", {})
        if not isinstance(raw_notes, dict):
            raise ValueError("usage_read_notes_invalid")
        cleaned: dict[str, str] = {}
        for key, value in raw_notes.items():
            if not isinstance(key, str) or not key:
                raise ValueError("usage_read_notes_invalid")
            if not isinstance(value, str) or _parse_time(value) is None:
                raise ValueError("usage_read_notes_invalid")
            cleaned[key] = value
        if len(cleaned) > _MAX_TRACKED_READS:
            cleaned = dict(list(cleaned.items())[-_MAX_TRACKED_READS:])
        raw_session = raw.get("session")
        session = None
        if raw_session is not None:
            if not isinstance(raw_session, dict):
                raise ValueError("usage_session_invalid")
            fingerprint = raw_session.get("scope_fingerprint")
            if not isinstance(fingerprint, str) or not fingerprint:
                raise ValueError("usage_session_invalid")
            sid_value = _strict_session_id(raw_session.get("session_id"))
            tid_value = _strict_tab_id(raw_session.get("tab_id"))
            if sid_value is None or tid_value is None:
                raise ValueError("usage_session_invalid")
            owned_at = raw_session.get("owned_at")
            if owned_at is not None and (
                not isinstance(owned_at, str) or _parse_time(owned_at) is None
            ):
                raise ValueError("usage_session_invalid")
            session = {
                "scope_fingerprint": fingerprint,
                "session_id": sid_value,
                "tab_id": tid_value,
                "owned_at": owned_at,
            }
        login_status = raw.get("login_status")
        if login_status is None:
            login_status = "not_checked"
        elif not isinstance(login_status, str) or login_status not in _LOGIN_STATUSES:
            raise ValueError("usage_login_status_invalid")
        raw_adaptive = raw.get("adaptive_daily_limit", ADAPTIVE_DAILY_MIN)
        if isinstance(raw_adaptive, bool) or not isinstance(raw_adaptive, int):
            raise ValueError("usage_adaptive_limit_invalid")
        adaptive_daily_limit = max(
            ADAPTIVE_DAILY_MIN, min(ADAPTIVE_DAILY_MAX, raw_adaptive)
        )
        raw_wall_hits = raw.get("day_real_wall_hits", 0)
        if (
            isinstance(raw_wall_hits, bool)
            or not isinstance(raw_wall_hits, int)
            or raw_wall_hits < 0
        ):
            raise ValueError("usage_real_wall_hits_invalid")

        def _optional_day(key: str) -> str | None:
            value = raw.get(key)
            if value is None:
                return None
            if not isinstance(value, str) or not _DAY_RE.match(value):
                raise ValueError("usage_day_invalid")
            try:
                date.fromisoformat(value)
            except ValueError:
                raise ValueError("usage_day_invalid") from None
            return value

        last_adjusted_day = _optional_day("last_adjusted_day")
        real_wall_day = _optional_day("real_wall_day")
        real_wall_cooldown_until = raw.get("real_wall_cooldown_until")
        if real_wall_cooldown_until is not None and (
            not isinstance(real_wall_cooldown_until, str)
            or _parse_time(real_wall_cooldown_until) is None
        ):
            raise ValueError("usage_real_wall_cooldown_invalid")
        raw_queries = raw.get("query_last_run_at", {})
        if not isinstance(raw_queries, dict):
            raise ValueError("usage_query_cooldown_invalid")
        query_last_run_at: dict[str, str] = {}
        for key, value in raw_queries.items():
            normalized_key = _normalize_query_key(key)
            if not normalized_key:
                raise ValueError("usage_query_cooldown_invalid")
            if not isinstance(value, str) or _parse_time(value) is None:
                raise ValueError("usage_query_cooldown_invalid")
            query_last_run_at[normalized_key] = value
        if len(query_last_run_at) > _MAX_TRACKED_QUERIES:
            query_last_run_at = dict(
                list(query_last_run_at.items())[-_MAX_TRACKED_QUERIES:]
            )
        return {
            "loads": loads,
            "day": day,
            "loads_today": loads_today,
            "last_batch_at": last_batch_at,
            "read_notes": cleaned,
            "session": session,
            "login_status": login_status,
            "adaptive_daily_limit": adaptive_daily_limit,
            "day_real_wall_hits": raw_wall_hits,
            "last_adjusted_day": last_adjusted_day,
            "real_wall_day": real_wall_day,
            "real_wall_cooldown_until": real_wall_cooldown_until,
            "query_last_run_at": query_last_run_at,
        }

    def _data(self) -> dict:
        try:
            probe = self.state.inspect()
        except (StateError, WorkspaceError, OSError):
            raise BskBlocked("usage_state_abnormal") from None
        if not probe["valid"]:
            raise BskBlocked("usage_state_abnormal")
        try:
            return self._normalize(probe["data"], initial=not probe["exists"])
        except ValueError:
            raise BskBlocked("usage_state_abnormal") from None

    def _update(self, mutate):
        def apply(data: dict) -> dict:
            try:
                normalized = self._normalize(
                    data, initial=not self.state.path.exists()
                )
            except ValueError:
                raise BskBlocked("usage_state_abnormal") from None
            return mutate(normalized)

        try:
            self.state.update(apply, strict=True)
        except BskBlocked:
            raise
        except (StateError, WorkspaceError, OSError):
            raise BskBlocked("usage_state_abnormal") from None

    def snapshot(self, now=None) -> dict:
        data = self._data()
        if now is None:
            effective_hits = int(data["day_real_wall_hits"])
        else:
            effective_hits = (
                int(data["day_real_wall_hits"])
                if data.get("day") == _today_key(now)
                else 0
            )
        return {
            "loads": data["loads"],
            "day": data["day"],
            "loads_today": data["loads_today"],
            "last_batch_at": data["last_batch_at"],
            "read_count": len(data["read_notes"]),
            "login_status": data["login_status"],
            "adaptive_daily_limit": data["adaptive_daily_limit"],
            "day_real_wall_hits": effective_hits,
            "last_adjusted_day": data["last_adjusted_day"],
            "real_wall_day": data["real_wall_day"],
            "real_wall_cooldown_until": data["real_wall_cooldown_until"],
            "query_count": len(data["query_last_run_at"]),
        }

    def loads(self) -> int:
        return int(self._data()["loads"])

    def adaptive_daily_limit(self) -> int:
        return int(self._data()["adaptive_daily_limit"])

    def loads_today(self, now=None) -> int:
        data = self._data()
        if data.get("day") != _today_key(now):
            return 0
        return int(data.get("loads_today", 0))

    def remaining(self, max_total_loads: int) -> int:
        return max(0, int(max_total_loads) - self.loads())

    def remaining_daily(self, max_daily_loads: int, now=None) -> int:
        return max(0, int(max_daily_loads) - self.loads_today(now))

    def real_wall_cooldown_remaining(self, now=None) -> int:
        data = self._data()
        until = _parse_time(data.get("real_wall_cooldown_until"))
        if until is None:
            return 0
        remaining = (until - _now_local(now)).total_seconds()
        return max(0, int(math.ceil(remaining))) if remaining > 0 else 0

    def clear_real_wall_cooldown(self) -> None:
        def mutate(data: dict) -> dict:
            data["real_wall_cooldown_until"] = None
            return data

        self._update(mutate)

    def query_cooldown_remaining(self, query: str, cooldown_s: int, now=None) -> int:
        try:
            cooldown = max(0, int(cooldown_s))
        except (TypeError, ValueError):
            cooldown = 0
        if cooldown <= 0:
            return 0
        key = _normalize_query_key(query)
        if not key:
            return 0
        data = self._data()
        last = _parse_time(data["query_last_run_at"].get(key))
        if last is None:
            return 0
        remaining = float(cooldown) - (_now_local(now) - last).total_seconds()
        return max(0, int(math.ceil(remaining))) if remaining > 0 else 0

    def record_query_run(self, query: str, now=None) -> None:
        key = _normalize_query_key(query)
        if not key:
            return
        stamp = _now_local(now).isoformat(timespec="seconds")

        def mutate(data: dict) -> dict:
            queries = dict(data["query_last_run_at"])
            queries[key] = stamp
            if len(queries) > _MAX_TRACKED_QUERIES:
                queries = dict(list(queries.items())[-_MAX_TRACKED_QUERIES:])
            data["query_last_run_at"] = queries
            return data

        self._update(mutate)

    def record_real_wall(self, code: str, now=None) -> dict:
        stamp = _now_local(now)
        outcome = {
            "adaptive_daily_limit": ADAPTIVE_DAILY_MIN,
            "day_real_wall_hits": 0,
            "real_wall_cooldown_until": None,
        }

        def mutate(data: dict) -> dict:
            _rollover_usage_day(data, stamp)
            limit = max(
                ADAPTIVE_DAILY_MIN,
                int(data["adaptive_daily_limit"]) - ADAPTIVE_STEP_DOWN,
            )
            data["adaptive_daily_limit"] = limit
            data["day_real_wall_hits"] = int(data.get("day_real_wall_hits", 0)) + 1
            data["real_wall_day"] = _today_key(stamp)
            data["last_adjusted_day"] = _today_key(stamp)
            data["real_wall_cooldown_until"] = (
                stamp + timedelta(seconds=REAL_WALL_COOLDOWN_S)
            ).isoformat(timespec="seconds")
            outcome["adaptive_daily_limit"] = limit
            outcome["day_real_wall_hits"] = data["day_real_wall_hits"]
            outcome["real_wall_cooldown_until"] = data["real_wall_cooldown_until"]
            outcome["code"] = _safe_wall_code(code)
            return data

        self._update(mutate)
        return outcome

    def seen(self, note_id: str) -> bool:
        return isinstance(note_id, str) and note_id in self._data()["read_notes"]

    def session_record(self) -> dict | None:
        return self._data()["session"]

    def record_session(self, fingerprint: str, session_id=None, tab_id=None) -> None:
        if not isinstance(fingerprint, str) or not fingerprint:
            return
        normalized_session = _strict_session_id(session_id)
        normalized_tab = _strict_tab_id(tab_id)
        if normalized_session is None or normalized_tab is None:
            raise ValueError("usage_session_invalid")

        def mutate(data: dict) -> dict:
            data["session"] = {
                "scope_fingerprint": fingerprint,
                "session_id": normalized_session,
                "tab_id": normalized_tab,
                "owned_at": _now_local().isoformat(timespec="seconds"),
            }
            return data

        self._update(mutate)

    def record_login_status(self, status: str) -> None:
        if not isinstance(status, str) or status not in _LOGIN_STATUSES:
            raise ValueError("login_status_invalid")

        def mutate(data: dict) -> dict:
            data["login_status"] = status
            return data

        self._update(mutate)

    def mark_read(self, note_id: str, now=None) -> None:
        if not isinstance(note_id, str) or not note_id:
            return
        stamp = _now_local(now).isoformat(timespec="seconds")

        def mutate(data: dict) -> dict:
            notes = dict(data["read_notes"])
            notes[note_id] = stamp
            if len(notes) > _MAX_TRACKED_READS:
                notes = dict(list(notes.items())[-_MAX_TRACKED_READS:])
            data["read_notes"] = notes
            return data

        self._update(mutate)

    def consume_load(
        self,
        config: "BskConfig",
        kind: str = "search",
        *,
        round_loads: int = 0,
        now=None,
    ) -> int:
        del kind
        stamp = _now_local(now)
        consumed = {"loads": 0}

        def mutate(data: dict) -> dict:
            if int(round_loads) >= int(config.max_round_loads):
                raise BskBlocked("load_limit_reached")
            _rollover_usage_day(data, stamp)
            loads = data["loads"]
            if config.explicit_total_cap:
                if loads >= int(config.max_total_loads):
                    raise BskBlocked("load_limit_reached")
            else:
                if int(data["loads_today"]) >= _effective_daily_limit(data, config):
                    raise BskBlocked("load_limit_reached")
            loads += 1
            data["loads"] = loads
            data["loads_today"] = int(data["loads_today"]) + 1
            _maybe_raise_adaptive_today(data, stamp)
            consumed["loads"] = loads
            consumed["adaptive_daily_limit"] = int(data["adaptive_daily_limit"])
            return data

        self._update(mutate)
        return int(consumed["loads"])

    def batch_cooldown_remaining(self, min_batch_interval_s: int, now=None) -> int:
        data = self._data()
        last = _parse_time(data.get("last_batch_at"))
        if last is None:
            return 0
        elapsed = (_now_local(now) - last).total_seconds()
        remaining = float(min_batch_interval_s) - elapsed
        return max(0, int(math.ceil(remaining))) if remaining > 0 else 0

    def begin_batch(self, config: BskConfig, now=None) -> dict:
        stamp = _now_local(now)
        outcome = {"started": False}

        def mutate(data: dict) -> dict:
            loads = data["loads"]
            _rollover_usage_day(data, stamp)
            if config.explicit_total_cap:
                if loads >= int(config.max_total_loads):
                    raise BskBlocked("load_limit_reached")
            else:
                if int(data["loads_today"]) >= _effective_daily_limit(data, config):
                    raise BskBlocked("load_limit_reached")
            last = _parse_time(data.get("last_batch_at"))
            if last is not None:
                elapsed = (stamp - last).total_seconds()
                if elapsed < float(config.min_batch_interval_s):
                    raise BskBlocked("batch_cooldown")
            data["last_batch_at"] = stamp.isoformat()
            outcome["started"] = True
            return data

        self._update(mutate)
        return outcome

    def check_batch_gate(self, config: BskConfig, now=None) -> None:
        """Read-only mirror of the batch gates; never advances the clock."""
        data = self._data()
        if config.explicit_total_cap:
            if int(data["loads"]) >= int(config.max_total_loads):
                raise BskBlocked("load_limit_reached")
        else:
            effective_today = (
                int(data.get("loads_today", 0))
                if data.get("day") == _today_key(now)
                else 0
            )
            if effective_today >= _effective_daily_limit(data, config):
                raise BskBlocked("load_limit_reached")
        last = _parse_time(data.get("last_batch_at"))
        if last is not None:
            elapsed = (_now_local(now) - last).total_seconds()
            if elapsed < float(config.min_batch_interval_s):
                raise BskBlocked("batch_cooldown")


def bsk_status(context) -> dict:
    """Secret-free readiness entry: only booleans, counters and reason codes."""
    missing: list[str] = []
    try:
        config = BskConfig.from_workspace(context)
    except BskConfigError as error:
        reason = error.reason
        if reason.startswith("missing:"):
            missing = reason.split(":", 1)[1].split(",")
        return {
            "id": "bsk",
            "label": "BSK 免费只读线",
            "available": False,
            "configured": False,
            "status": "not_configured",
            "reason": reason,
            "missing_keys": missing,
            "synthetic": False,
            "login_status": "not_checked",
            "login_guide": (
                "仅使用显式配置的独立 BSK_HOME、专属 --browser 与 --scope；"
                "请在隔离浏览器完成公开页登录/验证；受限、未登录或验证会立即停止，不绕过。"
            ),
            "detail": "BSK 配置不完整；不会启动默认 daemon，也不会借用现有浏览器。",
        }
    now = _now_local()
    guard = EnvironmentGuard(context, cooldown_s=config.cooldown_s)
    env_status = guard.status()
    risk = RiskGuard(context).status(now)
    usage = BskUsage(context)
    usage_abnormal = False
    login_status = "not_checked"
    total_loads = 0
    loads_today = 0
    adaptive_limit = int(config.max_daily_loads)
    day_real_wall_hits = 0
    last_adjusted_day = None
    real_wall_cooldown_until = None
    real_wall_cooldown_remaining = 0
    query_count = 0
    try:
        total_loads = usage.loads()
        loads_today = usage.loads_today(now)
        batch_remaining = usage.batch_cooldown_remaining(config.min_batch_interval_s, now)
        snapshot = usage.snapshot(now)
        login_status = snapshot.get("login_status") or "not_checked"
        adaptive_limit = int(snapshot.get("adaptive_daily_limit") or config.max_daily_loads)
        day_real_wall_hits = int(snapshot.get("day_real_wall_hits") or 0)
        last_adjusted_day = snapshot.get("last_adjusted_day")
        real_wall_cooldown_until = snapshot.get("real_wall_cooldown_until")
        real_wall_cooldown_remaining = usage.real_wall_cooldown_remaining(now)
        query_count = int(snapshot.get("query_count") or 0)
    except BskBlocked:
        total_loads = 0
        loads_today = 0
        batch_remaining = 0
        usage_abnormal = True
    if config.explicit_total_cap:
        used = total_loads
        max_total_for_view = int(config.max_total_loads)
        remaining_loads = max(0, max_total_for_view - used)
    else:
        used = loads_today
        max_total_for_view = (
            int(adaptive_limit)
            if getattr(config, "uses_adaptive_daily", False)
            else int(config.max_daily_loads)
        )
        remaining_loads = max(0, max_total_for_view - used)
    cooldown_remaining = env_status.get("cooldown_remaining_s", 0)
    status = "ready"
    reason = None
    if usage_abnormal:
        status = "state_abnormal"
        reason = "usage_state_abnormal"
    elif env_status.get("abnormal") or risk.get("abnormal"):
        status = "state_abnormal"
        reason = "risk_state_abnormal"
    elif risk.get("walled"):
        status = "risk_wall"
        reason = str(risk.get("wall_reason") or "risk_wall")
    elif cooldown_remaining > 0:
        status = "cooldown"
        reason = "cooldown_active"
    elif real_wall_cooldown_remaining > 0:
        status = "cooldown"
        reason = "real_wall_cooldown"
    elif remaining_loads <= 0:
        status = "load_cap_reached"
        reason = "load_limit_reached"
    elif batch_remaining > 0:
        status = "batch_cooldown"
        reason = "batch_cooldown"
    ready = status == "ready"
    detail_map = {
        "ready": "已显式配置隔离 BSK_HOME、专属浏览器与作用域；仅只读公开搜索、详情与首屏评论。",
        "risk_wall": "风控/人工处置墙已触发，需在设置页人工解除后方可恢复。",
        "cooldown": "环境错误后的冷却尚未结束；冷却期内不会发起任何请求。",
        "load_cap_reached": (
            "已达到工作区持久化加载总上限；需在隔离配置中提高上限后才会继续。"
            if config.explicit_total_cap
            else "已达到当日加载上限；次日自动重置当日计数后才会继续。"
        ),
        "batch_cooldown": "距上一批不足设定批间间隔（当前 %d 秒）；批间冷却期内不会发起任何请求。"
        % int(config.min_batch_interval_s),
        "state_abnormal": "工作区 BSK 配额状态异常；按不放行处理，需人工检查隔离工作区文件。",
    }
    return {
        "id": "bsk",
        "label": "BSK 免费只读线",
        "available": ready,
        "configured": True,
        "status": status,
        "reason": reason,
        "missing_keys": [],
        "synthetic": False,
        "login_status": login_status,
        "login_guide": (
            "使用隔离 BSK_HOME 与专属浏览器/作用域；如遇未登录、验证码、限流或受限页面，"
            "运行立即停止并触发人工处置，不绕过、不改用其他浏览器。"
        ),
        "ocr": {"configured": config.ocr, "degradable": True},
        "cli_contract": "bsk 0.6.0 / status, sync, open, navigate, read, click(仅已核验 @ref)",
        "limits": {
            "max_searches_per_round": _MAX_SEARCHES_DEFAULT,
            "max_details_per_round": _MAX_DETAILS_DEFAULT,
            "max_comments": _MAX_COMMENTS_DEFAULT,
            "pagination": False,
            "retry": False,
            "min_batch_interval_s": config.min_batch_interval_s,
            "max_daily_loads": config.max_daily_loads,
            "adaptive_daily_limit": adaptive_limit,
            "day_real_wall_hits": day_real_wall_hits,
            "last_adjusted_day": last_adjusted_day,
            "real_wall_cooldown_until": real_wall_cooldown_until,
            "real_wall_cooldown_remaining_s": real_wall_cooldown_remaining,
            "query_cooldown_s": config.query_cooldown_s,
            "tracked_queries": query_count,
            "page_interval_range_s": [
                _PAGE_INTERVAL_MIN_S,
                _PAGE_INTERVAL_MAX_S,
            ],
            "real_wall_cooldown_s": REAL_WALL_COOLDOWN_S,
            "query_cooldown_default_s": QUERY_COOLDOWN_DEFAULT_S,
            "loads_today": loads_today,
            "max_round_loads": config.max_round_loads,
            "explicit_total_cap": config.explicit_total_cap,
            "max_total_loads": max_total_for_view,
            "loads_used": used,
            "loads_remaining": remaining_loads,
            "batch_cooldown_remaining_s": batch_remaining,
            "cooldown_remaining_s": cooldown_remaining,
            "failure_streak": guard.status().get("streak"),
            "failure_threshold": guard.status().get("threshold"),
            "max_settle_steps": config.max_settle_steps,
        },
        "detail": detail_map.get(status, detail_map["ready"]),
    }


def _creation_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def _default_exec(argv, env, timeout_s, creationflags, cwd):
    try:
        completed = subprocess.run(
            argv,
            env=env,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_s,
            check=False,
            creationflags=creationflags,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        raise BskEnvironmentError("bsk_not_found") from None
    except subprocess.TimeoutExpired:
        raise BskEnvironmentError("bsk_timeout") from None
    except OSError:
        raise BskEnvironmentError("bsk_launch_failed") from None
    return completed


def build_child_env(context, config: BskConfig) -> dict:
    """A minimal child environment bound only to the dedicated BSK home."""
    env: dict[str, str] = {}
    for key in _ENV_ALLOWLIST:
        value = os.environ.get(key)
        if isinstance(value, str) and value:
            env[key] = value
    system_root = env.get("SYSTEMROOT") or env.get("WINDIR") or ""
    system32 = os.path.join(system_root, "System32") if system_root else ""
    path_parts = [part for part in (system32,) if part]
    if os.path.sep in config.bsk_bin:
        path_parts.append(str(Path(config.bsk_bin).parent))
    env["PATH"] = os.pathsep.join(path_parts)
    profile = context.base_dir / "tmp" / "bsk-profile"
    temp = context.base_dir / "tmp" / "bsk-tmp"
    try:
        profile.mkdir(parents=True, exist_ok=True)
        temp.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    env.update(
        {
            "BSK_HOME": str(config.home),
            "BSK_AUTO_START": "0",
            "HOME": str(profile),
            "USERPROFILE": str(profile),
            "APPDATA": str(profile),
            "LOCALAPPDATA": str(profile),
            "TEMP": str(temp),
            "TMP": str(temp),
            "NO_COLOR": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return env


def _parse_json_output(text: str) -> dict:
    if not isinstance(text, str):
        raise BskCliError("bsk_output_invalid")
    stripped = text.strip()
    if not stripped:
        raise BskCliError("bsk_output_empty")
    candidates = [stripped]
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start >= 0 and end > start:
        candidates.append(stripped[start : end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    raise BskCliError("bsk_output_invalid")


def _detect_human_required(text) -> str | None:
    if not isinstance(text, str) or not text:
        return None
    folded = text.casefold()
    for reason, markers in _HUMAN_MARKERS:
        for marker in markers:
            if marker.casefold() in folded:
                return reason
    return None


def _detect_error_page(text) -> str | None:
    if not isinstance(text, str) or not text:
        return None
    folded = text.casefold()
    for marker in _ERROR_PAGE_MARKERS:
        if marker.casefold() in folded:
            return "error_page"
    return None


def _looks_like_missing_session(text) -> bool:
    if not isinstance(text, str):
        return False
    folded = text.casefold()
    if not any(marker in folded for marker in _SESSION_MISSING_MARKERS):
        return False
    return any(
        word in folded
        for word in ("session", "scope", "tab", "会话", "作用域", "标签", "窗口", "open")
    )


def _payload_structured_reason(payload) -> bool:
    return (
        isinstance(payload, dict)
        and isinstance(payload.get("data"), dict)
        and "reason" in payload["data"]
    )


def _cli_error_detail(error_payload) -> str | None:
    """Map a CLI JSON message to a fixed, non-echoing reason code."""
    if not isinstance(error_payload, dict):
        return None
    message = error_payload.get("message")
    if not isinstance(message, str) or not message:
        return None
    folded = message.casefold()
    for code, markers in _CLI_DETAIL_MARKERS:
        if any(marker in folded for marker in markers):
            return code
    return None


def _idle_timeout_session(payload, configured_scope) -> str | None:
    if (
        not isinstance(payload, dict)
        or not isinstance(configured_scope, str)
        or not configured_scope
    ):
        return None
    code = payload.get("code")
    if not isinstance(code, str) or code.strip() != "not_found":
        return None
    if "ok" in payload and payload.get("ok") is not False:
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    reason = data.get("reason")
    if not isinstance(reason, str) or reason not in _IDLE_SESSION_REASONS:
        return None
    for container in (payload, data):
        if "scope" in container:
            scope_value = container.get("scope")
            if not isinstance(scope_value, str) or scope_value != configured_scope:
                return None
    idle_sid = _strict_session_id(data.get("session_id"))
    if idle_sid is None:
        return None
    message = payload.get("message")
    if not isinstance(message, str):
        return None
    pattern = (
        r"\bsession\s+[\"']?%s[\"']?\s+in\s+scope\s+[\"']?%s[\"']?\s+has\s+ended\s+"
        r"\(session_idle_timeout\)"
    ) % (re.escape(idle_sid), re.escape(configured_scope))
    if re.search(pattern, message) is None:
        return None
    return idle_sid


def _string_values(payload) -> list[str]:
    values: list[str] = []

    def walk(node, depth: int = 0) -> None:
        if depth > 6 or len(values) > 400:
            return
        if isinstance(node, str):
            values.append(node)
        elif isinstance(node, dict):
            for key, value in node.items():
                if isinstance(key, str) and key in (
                    "error",
                    "error_code",
                    "code",
                    "message",
                    "reason",
                    "detail",
                    "title",
                    "url",
                    "text",
                    "vom",
                    "observation",
                    "page_url",
                ):
                    walk(value, depth + 1)
        elif isinstance(node, list):
            for item in node[:50]:
                walk(item, depth + 1)

    walk(payload)
    return values


def _payload_human_signal(payload) -> str | None:
    if not isinstance(payload, dict):
        return None
    signal = _detect_human_required("\n".join(_string_values(payload)))
    if signal:
        return signal
    for key in ("error", "error_code", "code"):
        value = payload.get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            folded = str(value).casefold()
            if "300013" in folded:
                return "access_restricted"
            if folded in (
                "user_aborted",
                "rate_limited",
                "too_many_requests",
                "captcha_required",
                "login_required",
                "risk_limited",
                "access_restricted",
            ):
                return folded
    return None


def _payload_error_text(payload) -> str:
    if not isinstance(payload, dict):
        return ""
    parts = []
    for key in ("error", "error_code", "message", "reason", "detail"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    if not parts:
        code = payload.get("code")
        if isinstance(code, str) and code.strip():
            folded = code.strip().casefold()
            if folded not in ("ok", "success", "0", "200"):
                parts.append(code.strip())
    return " ".join(parts)


_MISSING_SESSION_CONFLICT_MARKERS = (
    "scope_mismatch",
    "session_idle_timeout",
    "session_identity_changed",
)
_SCOPE_MENTION_RE = re.compile(
    r"\bin\s+scope\s+['\"]?([^'\"\s;)]+)", re.IGNORECASE
)


def _bounded_string_values(node, *, depth: int = 0) -> list[str]:
    values: list[str] = []

    def walk(item, level: int = 0) -> None:
        if level > 6 or len(values) > 400:
            return
        if isinstance(item, str):
            values.append(item)
        elif isinstance(item, dict):
            for value in item.values():
                walk(value, level + 1)
        elif isinstance(item, (list, tuple)):
            for value in item[:50]:
                walk(value, level + 1)

    walk(node, depth)
    return values


def _has_conflict_markers(text) -> bool:
    if not isinstance(text, str) or not text:
        return False
    folded = text.casefold()
    if any(marker in folded for marker in _MISSING_SESSION_CONFLICT_MARKERS):
        return True
    return _detect_human_required(text) is not None


def _payload_missing_session(payload) -> bool:
    if not isinstance(payload, dict):
        return False
    if "ok" in payload and payload.get("ok") is not False:
        return False
    if "exit_code" in payload:
        exit_code = payload.get("exit_code")
        if type(exit_code) is not int or exit_code != 1:
            return False
    code = payload.get("code")
    if not isinstance(code, str) or code.strip().casefold() != "not_found":
        return False
    if _has_conflict_markers("\n".join(_bounded_string_values(payload))):
        return False
    if _cli_error_detail(payload) is not None:
        return False
    message = payload.get("message")
    message_text = message.strip() if isinstance(message, str) else ""
    data = payload.get("data")
    if isinstance(data, dict) and "reason" in data:
        reason = data.get("reason")
        if not isinstance(reason, str):
            return False
        if reason.strip().casefold() != "no_active_session":
            return False
        return True
    return _looks_like_missing_session(message_text)


def _text_scope_mismatch(text, configured_scope) -> bool:
    if (
        not isinstance(text, str)
        or not isinstance(configured_scope, str)
        or not configured_scope
    ):
        return False
    for match in _SCOPE_MENTION_RE.finditer(text):
        if match.group(1) != configured_scope:
            return True
    return False


def _payload_scope_mismatch(payload, configured_scope) -> bool:
    if (
        not isinstance(payload, dict)
        or not isinstance(configured_scope, str)
        or not configured_scope
    ):
        return False
    containers = [payload]
    data = payload.get("data")
    if isinstance(data, dict):
        containers.append(data)
    for container in containers:
        if "scope" in container:
            value = container.get("scope")
            if not isinstance(value, str) or value != configured_scope:
                return True
        if _text_scope_mismatch(container.get("message"), configured_scope):
            return True
    return False


def _page_error_signal(payload: dict, marker_text: str) -> str | None:
    if not isinstance(payload, dict):
        return None
    explicit_parts = []
    for key in ("error", "error_code", "code", "message", "reason", "detail", "title", "url", "page_url"):
        value = payload.get(key)
        if isinstance(value, str):
            explicit_parts.append(value)
    explicit = _detect_error_page("\n".join(explicit_parts))
    if explicit:
        return explicit
    compact = " ".join((marker_text or "").split())
    if len(compact) <= 160 and not _LINK_LINE_RE.search(marker_text or ""):
        return _detect_error_page(compact)
    return None


_CLOSE_SESSION_GONE_REASONS = frozenset(
    {"session_stopped", "no_active_session", "missing"}
)


def _is_observation_changed_error(error) -> bool:
    """Only the recoverable strict-observation invalidation from navigate."""
    if not isinstance(error, BskCliError) or error.reason != "bsk_cli_exit":
        return False
    payload = error.error_payload
    if not isinstance(payload, dict) or payload.get("code") != "permission_denied":
        return False
    data = payload.get("data")
    if not isinstance(data, dict):
        return False
    if data.get("reason") != "observation_changed":
        return False
    return data.get("effect_state") == "none"


def _is_close_session_gone_error(error, configured_scope) -> bool:
    """Only an already-ended/missing own-scope session is benign on close."""
    if not isinstance(error, BskCliError) or error.reason != "bsk_cli_exit":
        return False
    if error.session_missing:
        return True
    payload = error.error_payload
    if not isinstance(payload, dict):
        return False
    if _payload_scope_mismatch(payload, configured_scope):
        return False
    code = payload.get("code")
    if isinstance(code, str) and code.strip().casefold() == "not_found":
        return True
    data = payload.get("data")
    if isinstance(data, dict):
        reason = data.get("reason")
        if (
            isinstance(reason, str)
            and reason.strip().casefold() in _CLOSE_SESSION_GONE_REASONS
        ):
            return True
    return False


class BskCliRunner:
    """Builds and executes only the allowlisted read-only bsk subcommands."""

    def __init__(
        self,
        context,
        config: BskConfig,
        *,
        exec_fn=None,
        clock=None,
        sleep_fn=None,
        rng_fn=None,
    ) -> None:
        self.context = context
        self.config = config
        self._exec = exec_fn or _default_exec
        self._clock = clock or time.monotonic
        self._sleep = sleep_fn or time.sleep
        self._rng = rng_fn
        self._allow_jitter = rng_fn is not None or (clock is None and sleep_fn is None)
        self._last_call: float | None = self._clock()
        self.before_exec = None
        bsk_bin = config.bsk_bin
        if os.path.sep not in bsk_bin and not (
            os.path.altsep and os.path.altsep in bsk_bin
        ):
            found = shutil.which(bsk_bin, path=os.environ.get("PATH") or "")
            if found:
                bsk_bin = found
        self._binary = bsk_bin

    def _throttle(self) -> None:
        interval = self.config.min_interval_s
        if interval <= 0 or self._last_call is None:
            return
        if self._allow_jitter:
            if abs(interval - _DEFAULT_MIN_INTERVAL_S) < 1e-9:
                low, high = _PAGE_INTERVAL_MIN_S, _PAGE_INTERVAL_MAX_S
            else:
                low, high = max(0.5, interval - 0.5), interval + 1.5
            interval = (self._rng or random.uniform)(low, high)
        remaining = interval - (self._clock() - self._last_call)
        if remaining > 0:
            self._sleep(min(remaining, interval))

    def _validate(self, argv: list[str]) -> None:
        if not isinstance(argv, list) or not argv or argv[0] not in _ALLOWED_SUBCOMMANDS:
            raise BskCliError("bsk_subcommand_forbidden")
        for item in argv:
            if not isinstance(item, str):
                raise BskCliError("bsk_argument_invalid")
            if item in _FORBIDDEN_FLAGS:
                raise BskCliError("bsk_flag_forbidden")
        command = argv[0]
        if command == "status":
            if argv != ["status", "--json"]:
                raise BskCliError("bsk_argument_invalid")
        elif command == "close":
            if argv != ["close", "--scope", self.config.scope, "--json"]:
                raise BskCliError("bsk_argument_invalid")
        elif command == "open":
            if len(argv) != 8:
                raise BskCliError("bsk_argument_invalid")
            if not _is_allowed_navigation_url(argv[1]):
                raise BskCliError("bsk_url_forbidden")
            if argv[2:4] != ["--browser", self.config.browser]:
                raise BskCliError("bsk_argument_invalid")
            if argv[4:6] != ["--scope", self.config.scope]:
                raise BskCliError("bsk_argument_invalid")
            if argv[6:] != ["--no-focus", "--json"]:
                raise BskCliError("bsk_argument_invalid")
        elif command == "sync":
            if argv != ["sync", "--scope", self.config.scope, "--json"]:
                raise BskCliError("bsk_argument_invalid")
        elif command == "navigate":
            if len(argv) != 9 or not _is_allowed_navigation_url(argv[1]):
                raise BskCliError("bsk_argument_invalid")
            if argv[2:4] != ["--scope", self.config.scope]:
                raise BskCliError("bsk_argument_invalid")
            if argv[4] != "--context" or argv[6] != "--observation" or argv[8] != "--json":
                raise BskCliError("bsk_argument_invalid")
            if not _SAFE_ID.match(argv[5]) or not _SAFE_ID.match(argv[7]):
                raise BskCliError("bsk_session_invalid")
        elif command == "read":
            self._validate_read(argv)
        elif command == "click":
            if len(argv) != 9 or not _REF_RE.match(argv[1]):
                raise BskCliError("bsk_click_target_forbidden")
            if "--selector" in argv or "--ref" in argv:
                raise BskCliError("bsk_click_target_forbidden")
            if argv[2] != "--context" or argv[4] != "--observation":
                raise BskCliError("bsk_argument_invalid")
            if argv[6:8] != ["--scope", self.config.scope] or argv[8] != "--json":
                raise BskCliError("bsk_argument_invalid")
            if not _SAFE_ID.match(argv[3]) or not _SAFE_ID.match(argv[5]):
                raise BskCliError("bsk_session_invalid")

    def _validate_read(self, argv: list[str]) -> None:
        allowed = {
            "--ref",
            "--selector",
            "--max-nodes",
            "--fields-json",
            "--scope",
            "--context",
            "--json",
        }
        options: dict[str, str | None] = {}
        index = 1
        while index < len(argv):
            flag = argv[index]
            if flag not in allowed:
                raise BskCliError("bsk_argument_invalid")
            if flag == "--json":
                options[flag] = None
                index += 1
                continue
            if index + 1 >= len(argv):
                raise BskCliError("bsk_argument_invalid")
            options[flag] = argv[index + 1]
            index += 2
        if "--json" not in options:
            raise BskCliError("bsk_argument_invalid")
        if options.get("--scope") != self.config.scope:
            raise BskCliError("bsk_argument_invalid")
        if not _SAFE_ID.match(options.get("--context", "")):
            raise BskCliError("bsk_session_invalid")
        has_ref = "--ref" in options
        has_selector = "--selector" in options
        if has_ref == has_selector:
            raise BskCliError("bsk_read_target_invalid")
        if has_ref and not _REF_RE.match(options["--ref"] or ""):
            raise BskCliError("bsk_read_ref_invalid")
        if has_selector and options["--selector"] not in _ALLOWED_READ_SELECTORS:
            raise BskCliError("bsk_read_selector_forbidden")
        if "--max-nodes" in options:
            raw = options["--max-nodes"] or ""
            if not raw.isdigit() or not (1 <= int(raw) <= 100):
                raise BskCliError("bsk_argument_invalid")
        if "--fields-json" not in options:
            raise BskCliError("bsk_argument_invalid")
        try:
            parsed = json.loads(options["--fields-json"] or "")
        except (TypeError, ValueError):
            raise BskCliError("bsk_argument_invalid") from None
        if not isinstance(parsed, list) or not parsed or len(parsed) > 16:
            raise BskCliError("bsk_argument_invalid")
        for entry in parsed:
            if not isinstance(entry, dict):
                raise BskCliError("bsk_argument_invalid")
            if entry.get("read") not in ("text", "attribute", "value", "checked", "exists"):
                raise BskCliError("bsk_argument_invalid")

    def wait_page_interval(self) -> None:
        self._throttle()

    def invoke(self, argv: list[str], *, already_throttled: bool = False) -> dict:
        self._validate(argv)
        throttled = argv[0] in _THROTTLED_SUBCOMMANDS
        if throttled and not already_throttled:
            self._throttle()
        try:
            if callable(self.before_exec):
                self.before_exec()
            env = build_child_env(self.context, self.config)
            completed = self._exec(
                [self._binary, *argv],
                env,
                self.config.timeout_s,
                _creation_flags(),
                self.context.base_dir / "tmp",
            )
        finally:
            if throttled:
                self._last_call = self._clock()
        returncode = getattr(completed, "returncode", 1)
        stdout = getattr(completed, "stdout", "") or ""
        stderr = getattr(completed, "stderr", "") or ""
        combined = "%s\n%s" % (stdout, stderr)
        signal = _detect_human_required(combined)
        if signal:
            error_payload = None
            for text in (stdout, combined):
                try:
                    parsed = _parse_json_output(text)
                except BskCliError:
                    continue
                if isinstance(parsed, dict):
                    error_payload = parsed
                    break
            raise BskHumanRequired(signal, error_payload=error_payload)
        if returncode != 0:
            cli_command = (
                argv[0]
                if isinstance(argv, list)
                and argv
                and argv[0] in _ALLOWED_SUBCOMMANDS
                else None
            )
            exit_code = (
                int(returncode)
                if isinstance(returncode, int)
                and not isinstance(returncode, bool)
                and 0 <= returncode <= 255
                else None
            )
            error_payload = None
            for text in (stdout, combined):
                try:
                    parsed = _parse_json_output(text)
                except BskCliError:
                    continue
                if isinstance(parsed, dict):
                    error_payload = parsed
                    break
            detail = _cli_error_detail(error_payload)
            if _payload_structured_reason(error_payload):
                idle_sid = _idle_timeout_session(
                    error_payload, self.config.scope
                )
                if idle_sid is not None:
                    raise BskCliError(
                        "bsk_cli_exit",
                        session_idle_timeout=True,
                        idle_sid=idle_sid,
                        error_payload=error_payload,
                        cli_command=cli_command,
                        exit_code=exit_code,
                        detail=detail,
                    )
                if (
                    exit_code == 1
                    and detail is None
                    and not _has_conflict_markers(combined)
                    and _payload_missing_session(error_payload)
                    and not _payload_scope_mismatch(
                        error_payload, self.config.scope
                    )
                ):
                    raise BskCliError(
                        "bsk_cli_exit",
                        session_missing=True,
                        error_payload=error_payload,
                        cli_command=cli_command,
                        exit_code=exit_code,
                        detail=detail,
                    )
                raise BskCliError(
                    "bsk_cli_exit",
                    error_payload=error_payload,
                    cli_command=cli_command,
                    exit_code=exit_code,
                    detail=detail,
                )
            if (
                exit_code == 1
                and detail is None
                and not _has_conflict_markers(combined)
                and _looks_like_missing_session(combined)
            ):
                if isinstance(error_payload, dict):
                    missing = _payload_missing_session(
                        error_payload
                    ) and not _payload_scope_mismatch(
                        error_payload, self.config.scope
                    )
                else:
                    missing = not _text_scope_mismatch(
                        combined, self.config.scope
                    )
                if missing:
                    raise BskCliError(
                        "bsk_cli_exit",
                        session_missing=True,
                        error_payload=error_payload,
                        cli_command=cli_command,
                        exit_code=exit_code,
                        detail=detail,
                    )
            raise BskCliError(
                "bsk_cli_exit",
                error_payload=error_payload,
                cli_command=cli_command,
                exit_code=exit_code,
                detail=detail,
            )
        try:
            payload = _parse_json_output(stdout)
        except BskCliError:
            payload = _parse_json_output(combined)
        signal = _payload_human_signal(payload)
        if signal:
            raise BskHumanRequired(signal, error_payload=payload)
        return payload

    def status(self) -> dict:
        return self.invoke(["status", "--json"])

    def open(self, url: str, *, already_throttled: bool = False) -> dict:
        if not is_official_url(url):
            raise BskEnvironmentError("unexpected_host")
        return self.invoke(
            [
                "open",
                url,
                "--browser",
                self.config.browser,
                "--scope",
                self.config.scope,
                "--no-focus",
                "--json",
            ],
            already_throttled=already_throttled,
        )

    def sync(self) -> dict:
        return self.invoke(["sync", "--scope", self.config.scope, "--json"])

    def close(self) -> dict:
        return self.invoke(["close", "--scope", self.config.scope, "--json"])

    def navigate(
        self,
        url: str,
        context_id: str,
        observation_id: str,
        *,
        already_throttled: bool = False,
    ) -> dict:
        if not is_official_url(url):
            raise BskEnvironmentError("unexpected_host")
        if not _SAFE_ID.match(str(context_id)) or not _SAFE_ID.match(str(observation_id)):
            raise BskCliError("bsk_session_invalid")
        return self.invoke(
            [
                "navigate",
                url,
                "--scope",
                self.config.scope,
                "--context",
                context_id,
                "--observation",
                observation_id,
                "--json",
            ],
            already_throttled=already_throttled,
        )

    def read(
        self,
        *,
        context_id: str,
        ref: str | None = None,
        selector: str | None = None,
        max_nodes: int | None = None,
        fields: list | None = None,
    ) -> dict:
        if ref is not None and selector is not None:
            raise BskCliError("bsk_read_target_invalid")
        if ref is None and selector is None:
            raise BskCliError("bsk_read_target_invalid")
        if ref is not None and not _REF_RE.match(str(ref)):
            raise BskCliError("bsk_read_ref_invalid")
        if selector is not None and selector not in _ALLOWED_READ_SELECTORS:
            raise BskCliError("bsk_read_selector_forbidden")
        if not _SAFE_ID.match(str(context_id)):
            raise BskCliError("bsk_session_invalid")
        argv = ["read"]
        if ref is not None:
            argv.extend(["--ref", ref])
        if selector is not None:
            argv.extend(["--selector", selector])
        if max_nodes is not None:
            argv.extend(["--max-nodes", str(max(1, int(max_nodes)))])
        argv.extend(
            [
                "--fields-json",
                json.dumps(fields or [{"key": "text", "read": "text"}], ensure_ascii=False),
                "--scope",
                self.config.scope,
                "--context",
                context_id,
                "--json",
            ]
        )
        return self.invoke(argv)

    def click(self, ref: str, context_id: str, observation_id: str) -> dict:
        if not _REF_RE.match(str(ref)):
            raise BskCliError("bsk_click_target_forbidden")
        if not _SAFE_ID.match(str(context_id)) or not _SAFE_ID.match(str(observation_id)):
            raise BskCliError("bsk_session_invalid")
        return self.invoke(
            [
                "click",
                ref,
                "--context",
                context_id,
                "--observation",
                observation_id,
                "--scope",
                self.config.scope,
                "--json",
            ]
        )


def _collect_marker_text(envelope: dict) -> str:
    parts: list[str] = []
    for key in ("title", "url", "vom", "observation", "text", "snapshot", "content", "html"):
        value = envelope.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, (dict, list)):
            try:
                parts.append(json.dumps(value, ensure_ascii=False))
            except (TypeError, ValueError):
                continue
    return "\n".join(parts)


def _flatten_text(value, limit: int = 12000) -> list[str]:
    texts: list[str] = []

    def walk(node):
        if len("\n".join(texts)) >= limit:
            return
        if isinstance(node, str):
            text = " ".join(node.split())
            if text:
                texts.append(text[:2000])
        elif isinstance(node, dict):
            for key in ("text", "name", "title", "desc", "description", "content", "value", "label"):
                candidate = node.get(key)
                if isinstance(candidate, str) and candidate.strip():
                    texts.append(" ".join(candidate.split())[:2000])
            for key in ("vom", "observation", "children", "nodes", "elements", "items", "body"):
                if key in node:
                    walk(node[key])
        elif isinstance(node, list):
            for item in node[:200]:
                walk(item)

    walk(value)
    deduped: list[str] = []
    seen: set[str] = set()
    for item in texts:
        if item in seen:
            continue
        seen.add(item)
        deduped.append(item)
    return deduped


def _vom_text(envelope: dict) -> str:
    parts: list[str] = []
    for key in ("vom", "observation"):
        value = envelope.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, dict):
            for subkey in ("text", "snapshot", "vom", "content"):
                sub = value.get(subkey)
                if isinstance(sub, str):
                    parts.append(sub)
                elif sub is not None:
                    parts.extend(_flatten_text(sub))
            if not any(isinstance(value.get(k), str) for k in ("text", "snapshot", "vom", "content")):
                parts.extend(_flatten_text(value))
    for key in ("text", "snapshot", "html"):
        value = envelope.get(key)
        if isinstance(value, str):
            parts.append(value)
    return "\n".join(parts)


def _link_refs_from_text(text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    if not isinstance(text, str):
        return found
    for match in _LINK_LINE_RE.finditer(text):
        ref = match.group(1)
        if ref in seen:
            continue
        seen.add(ref)
        label = " ".join((match.group(2) or "").split())[:300]
        found.append((ref, label))
    return found


def _ordered_search_refs(refs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Order search refs by likely result group, tail first, without index/word rules."""
    if not refs:
        return []
    bare_indices = [
        index for index, (_ref, label) in enumerate(refs) if not label.strip()
    ]
    if not bare_indices:
        return list(refs)
    ordered: list[tuple[str, str]] = []
    used: set[str] = set()

    def add(index: int) -> None:
        if index < 0 or index >= len(refs):
            return
        ref, label = refs[index]
        if ref in used:
            return
        used.add(ref)
        ordered.append((ref, label))

    for index in reversed(bare_indices):
        add(index)
        add(index + 1)
        add(index - 1)
    for index in range(len(refs) - 1, -1, -1):
        _ref, label = refs[index]
        if label.strip() and _is_generic_link_label(label):
            continue
        add(index)
    return ordered


def _is_generic_link_label(label: str) -> bool:
    text = " ".join((label or "").split()).strip()
    return not text or text in _GENERIC_LINK_LABELS


def _safe_official_path(value, *, allow_relative: bool = True) -> str | None:
    """Return the path of an official URL, never any query or fragment."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or any(ord(ch) < 32 for ch in text):
        return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme or parts.netloc:
        if parts.scheme.lower() not in ("http", "https"):
            return None
        host = (parts.hostname or "").lower()
        if host not in ("www.xiaohongshu.com", "xiaohongshu.com"):
            return None
        if parts.port not in (None, 80, 443):
            return None
    elif not allow_relative or not text.startswith("/") or text.startswith("//"):
        return None
    return parts.path or ""


def _is_allowed_navigation_url(value) -> bool:
    path = _safe_official_path(value, allow_relative=False)
    if path is None:
        return False
    if path == "/search_result":
        return True
    match = _NOTE_PATH_RE.match(path)
    return match is not None


def _url_human_signal(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    path = _safe_official_path(value, allow_relative=True)
    if path is None:
        return None
    marker = _detect_human_required(path)
    if marker:
        return marker
    folded = path.casefold()
    if any(part in folded for part in ("/login", "/signin", "website-login")):
        return "login_required"
    if any(part in folded for part in ("captcha", "verify", "security-check")):
        return "captcha_required"
    if "risk" in folded or "restricted" in folded:
        return "restricted_page"
    return None


def _search_url_keyword(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parts = urlsplit(value.strip())
        values = parse_qs(parts.query, keep_blank_values=True).get("keyword")
    except ValueError:
        return None
    if not isinstance(values, list) or len(values) != 1:
        return None
    return values[0]


def _search_url_matches_keyword(value, keyword) -> bool:
    if not isinstance(keyword, str) or not keyword.strip():
        return False
    return _search_url_keyword(value) == keyword.strip()


def _signed_out_signal(payload) -> str | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("logged_in") is False:
        return "login_required"
    title = payload.get("title")
    if isinstance(title, str):
        compact = " ".join(title.split())
        folded = compact.casefold()
        if folded in _SIGNED_OUT_TITLES:
            return "login_required"
        if "未登录" in compact and len(compact) <= 16:
            return "login_required"
    return None


def _strict_session_id(value) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    if not _SESSION_ID_RE.match(value):
        return None
    return value


def _strict_tab_id(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value <= 0 or value > _MAX_TAB_ID:
        return None
    return value


def _strict_id_string(value) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    if not _SAFE_ID.match(value):
        return None
    return value


def _normalize_session_field(value, *, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise BskHumanRequired("session_identity_missing")
        return None
    normalized = _strict_session_id(value)
    if normalized is None:
        raise BskHumanRequired("session_identity_invalid")
    return normalized


def _normalize_tab_field(value, *, required: bool = True) -> int | None:
    if value is None:
        if required:
            raise BskHumanRequired("session_identity_missing")
        return None
    normalized = _strict_tab_id(value)
    if normalized is None:
        raise BskHumanRequired("session_identity_invalid")
    return normalized


def _normalize_id_field(value, *, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise BskHumanRequired("session_identity_missing")
        return None
    normalized = _strict_id_string(value)
    if normalized is None:
        raise BskHumanRequired("session_identity_invalid")
    return normalized


def _note_id_from_path(value, *, allow_relative: bool = True) -> str | None:
    path = _safe_official_path(value, allow_relative=allow_relative)
    if path is None:
        return None
    match = _NOTE_PATH_RE.match(path)
    return match.group(1) if match else None


def _is_navigation_reached(value) -> bool:
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip().casefold() in _REACHED_OK_VALUES
    return False


def _normalize_note_href(raw_href) -> tuple[str, str] | None:
    """Validate one note href and normalize its path to /explore/<note_id>.

    A search-result xsec_token is preserved in the deliverable format
    ``/explore/<id>?xsec_token=<token>&xsec_source=pc_search`` so navigation
    and later manual review links open the note instead of Xiaohongshu's
    unavailable page. Malformed token parameters reject the whole href.
    """
    if not isinstance(raw_href, str):
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_href):
        return None
    text = raw_href.strip()
    if not text:
        return None
    path = _safe_official_path(text, allow_relative=True)
    if path is None:
        return None
    match = _NOTE_PATH_RE.match(path)
    if match is None:
        return None
    note_id = match.group(1)
    if text.startswith("http://") or text.startswith("https://"):
        if not is_official_url(text):
            return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme or parts.netloc:
        if not is_official_url(text):
            return None
        if parts.username is not None or parts.password is not None:
            return None
    token_values = parse_qs(parts.query, keep_blank_values=True).get("xsec_token")
    if token_values is not None:
        if len(token_values) != 1:
            return None
        xsec = valid_xsec_token(token_values[0])
        if xsec is None:
            return None
        deliverable = note_deliverable_url(note_id, xsec)
        if not is_official_url(deliverable):
            return None
        return note_id, deliverable
    scheme = parts.scheme or "https"
    netloc = parts.netloc or "www.xiaohongshu.com"
    target_path = "/explore/" + note_id
    in_memory_url = urlunsplit(
        (scheme, netloc, target_path, parts.query, parts.fragment)
    )
    if not is_official_url(in_memory_url):
        return None
    return note_id, in_memory_url


def _clean_card_text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    chars = []
    for ch in value.replace("\x00", ""):
        if ord(ch) < 32 or ord(ch) == 127:
            chars.append(" ")
        else:
            chars.append(ch)
    text = " ".join("".join(chars).split()).strip()
    return text[:limit].strip()


def _used_ref_matches(used_ref, ref) -> bool:
    if not isinstance(used_ref, str) or not isinstance(ref, str):
        return False
    if _REF_RE.fullmatch(ref) is None:
        return False
    return used_ref == ref or used_ref == ref[1:]


def _author_id_from_href(value) -> str | None:
    path = _safe_official_path(value, allow_relative=True)
    if path is None:
        return None
    match = _AUTHOR_PATH_RE.match(path)
    if not match:
        return None
    return match.group(1)


def _parse_detail_date(value, *, now=None) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.replace("\x00", " ").split()).strip()
    if not text or len(text) > 80:
        return None
    for prefix in ("编辑于", "发布于", "更新于", "编辑", "发布"):
        if text.startswith(prefix):
            text = text[len(prefix) :].strip()
            break
    if now is not None:
        normalized = normalize_publish_time(text, now=now, timezone="+08:00")
        if normalized:
            return normalized
    normalized = normalize_timestamp(text)
    if normalized:
        return normalized
    match = _DATE_RE.search(text)
    if match:
        iso = "%04d-%02d-%02d" % (
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
        )
        return normalize_timestamp(iso)
    return None


def _valid_comment_id(value) -> str | None:
    if not isinstance(value, str):
        return None
    match = _COMMENT_ID_RE.match(value.strip())
    return match.group(1) if match else None


class BskDriver:
    driver_id = DRIVER_ID
    platform = PLATFORM
    read_only = True
    paid = False
    synthetic = False

    def __init__(
        self,
        context,
        config: BskConfig | None = None,
        *,
        runner: BskCliRunner | None = None,
        exec_fn=None,
        env_guard: EnvironmentGuard | None = None,
        clock=None,
        sleep_fn=None,
        now_fn=None,
        ocr_fn=None,
        should_stop=None,
        rng_fn=None,
        query_cooldown_s: int | None = None,
        max_requests: int | None = None,
        max_searches: int = _MAX_SEARCHES_DEFAULT,
        max_details: int = _MAX_DETAILS_DEFAULT,
        max_comments: int = _MAX_COMMENTS_DEFAULT,
    ) -> None:
        self.context = context
        self.config = config or BskConfig.from_workspace(context)
        self.runner = runner or BskCliRunner(
            context,
            self.config,
            exec_fn=exec_fn,
            clock=clock,
            sleep_fn=sleep_fn,
            rng_fn=rng_fn,
        )
        self.env_guard = env_guard or EnvironmentGuard(
            context, cooldown_s=self.config.cooldown_s
        )
        self.usage = BskUsage(context)
        self.adapter = XiaohongshuAdapter()
        self.ocr_fn = ocr_fn
        self.ocr_status = "not_requested"
        self.should_stop = should_stop
        self.max_requests = max_requests
        self.max_searches = max(
            _MAX_SEARCHES_BOUNDS[0], min(_MAX_SEARCHES_BOUNDS[1], int(max_searches))
        )
        self.max_details = max(
            _MAX_DETAILS_BOUNDS[0], min(_MAX_DETAILS_BOUNDS[1], int(max_details))
        )
        self.max_comments = max(
            _MAX_COMMENTS_BOUNDS[0], min(_MAX_COMMENTS_BOUNDS[1], int(max_comments))
        )
        self._now_fn = now_fn
        if query_cooldown_s is None:
            query_cooldown_s = getattr(self.config, "query_cooldown_s", 0)
        if (
            isinstance(query_cooldown_s, bool)
            or not isinstance(query_cooldown_s, int)
            or not (0 <= query_cooldown_s <= _MAX_QUERY_COOLDOWN_S)
        ):
            raise BskConfigError("invalid_query_cooldown")
        self.query_cooldown_s = int(query_cooldown_s)
        self.skipped_query_cooldown = 0
        self.last_search_status: str | None = None
        self.requests_made = 0
        self.searches_made = 0
        self.details_made = 0
        self._round_loads = 0
        self.loads_used = 0
        self.page_loads = 0
        self._preflight_ok = False
        self._batch_started = False
        self._session_id = None
        self._tab_id = None
        self._context_id = None
        self._observation_id = None
        self._page_kind = None
        self._page_note_id = None
        self._search_keyword = None
        self._search_candidates: dict[str, dict] = {}
        self._search_url = None
        self._search_link_reads_left = 0
        self._search_refs_seen: set[str] = set()
        self._sleep = sleep_fn or time.sleep
        self._scope_fingerprint = _scope_fingerprint(self.config)
        self._lease = _BrowserLease(self.config.home, self.config.browser)
        self._lease_acquired = False
        self.runner.before_exec = self._pre_exec_check

    def __repr__(self) -> str:
        return "BskDriver(configured=True, loads_used=%d)" % self.loads_used

    def _now(self) -> datetime:
        return _now_local(self._now_fn() if callable(self._now_fn) else None)

    def configure_limits(
        self,
        *,
        max_requests: int | None = None,
        should_stop=None,
        max_comments: int | None = None,
    ) -> None:
        if max_requests is not None:
            self.max_requests = int(max_requests)
        if should_stop is not None:
            self.should_stop = should_stop
        if max_comments is not None:
            self.max_comments = max(
                _MAX_COMMENTS_BOUNDS[0],
                min(_MAX_COMMENTS_BOUNDS[1], int(max_comments)),
            )

    def stats(self) -> dict:
        if self.config.explicit_total_cap:
            remaining = self.usage.remaining(self.config.max_total_loads)
        else:
            remaining = self.usage.remaining_daily(
                self.config.max_daily_loads, self._now()
            )
        return {
            "requests_made": self.requests_made,
            "billable_requests": 0,
            "cost_cents": 0,
            "searches_made": self.searches_made,
            "details_made": self.details_made,
            "loads_used": self.usage.loads(),
            "loads_today": self.usage.loads_today(self._now()),
            "page_loads": self.page_loads,
            "loads_remaining": remaining,
            "skipped_query_cooldown": self.skipped_query_cooldown,
        }

    def candidate_id(self, note) -> str | None:
        if not isinstance(note, dict):
            return None
        value = note.get("note_id")
        return value if isinstance(value, str) else None

    def skip_reason(self, note) -> str | None:
        source_id = self.candidate_id(note)
        if source_id and self.usage.seen(source_id):
            return "already_read"
        return None

    def _check_before_call(self) -> None:
        if callable(self.should_stop) and self.should_stop():
            raise BskBlocked("stopped")
        try:
            risk = RiskGuard(self.context).status()
        except GateError:
            raise BskBlocked("risk_state_abnormal") from None
        if risk.get("abnormal"):
            raise BskBlocked("risk_state_abnormal")
        if risk.get("walled"):
            raise BskBlocked("risk_wall")
        env_status = self.env_guard.status()
        if env_status.get("abnormal"):
            raise BskBlocked("risk_state_abnormal")
        if env_status.get("cooldown_remaining_s", 0) > 0:
            raise BskBlocked("cooldown_active")
        try:
            if self.usage.real_wall_cooldown_remaining(self._now()) > 0:
                raise BskBlocked("real_wall_cooldown")
        except BskBlocked:
            raise
        except Exception:
            raise BskBlocked("usage_state_abnormal") from None
        if self.max_requests is not None and self.requests_made >= int(self.max_requests):
            raise BskBlocked("request_limit_reached")

    def _consume_load(self, kind: str) -> None:
        if self._round_loads >= int(self.config.max_round_loads):
            raise BskBlocked("load_limit_reached")
        used = self.usage.consume_load(
            self.config,
            kind,
            round_loads=self._round_loads,
            now=self._now(),
        )
        self._round_loads += 1
        self.loads_used = used
        self.page_loads += 1

    def _ensure_browser_lease(self) -> None:
        if not self._lease_acquired:
            _claim_home_owner(self.context, self.config.home)
            self._lease.acquire()
            self._lease_acquired = True

    def _settle_wait(self) -> None:
        delay = self.config.settle_delay_s
        if delay > 0:
            self._check_before_call()
            try:
                self._sleep(delay)
            except Exception:
                pass
            self._check_before_call()

    def _pre_exec_check(self) -> None:
        self._check_before_call()
        self.requests_made += 1

    def _invoke(self, fn):
        self._ensure_browser_lease()
        self._check_before_call()
        return fn()

    def _with_human_wall(self, fn):
        try:
            return fn()
        except BskHumanRequired as error:
            try:
                self.env_guard.record_human_required(error.reason)
            except Exception:
                pass
            if error.reason == "login_required":
                try:
                    self.usage.record_login_status("login_required")
                except Exception:
                    pass
            raise

    def _record_success(self) -> None:
        try:
            self.env_guard.record_success()
        except Exception:
            pass

    def _parse_session(
        self, payload: dict, *, require_identity: bool = False
    ) -> tuple[str, str, str | None, int | None]:
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        signal = _payload_human_signal(payload)
        if not signal:
            signal = _signed_out_signal(payload)
        if signal:
            raise BskHumanRequired(signal)
        error_text = _payload_error_text(payload)
        if error_text:
            signal = _detect_human_required(error_text)
            if signal:
                raise BskHumanRequired(signal)
            if _looks_like_missing_session(error_text) or _payload_missing_session(payload):
                raise BskCliError("bsk_cli_exit", session_missing=True)
            raise BskEnvironmentError("bsk_page_error")
        context_id = _normalize_id_field(payload.get("context_id"), required=True)
        observation_id = _normalize_id_field(
            payload.get("observation_id"), required=True
        )
        sid_value = _normalize_session_field(
            payload.get("session_id"), required=require_identity
        )
        tid_value = _normalize_tab_field(
            payload.get("tab_id"), required=require_identity
        )
        if require_identity and (not sid_value or not tid_value):
            raise BskHumanRequired("session_identity_missing")
        return context_id, observation_id, sid_value, tid_value

    def _checked_identity(
        self, payload: dict, *, require: bool = False, check_stored: bool = True
    ) -> tuple[str | None, int | None]:
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        has_any = "session_id" in payload or "tab_id" in payload
        sid_value = (
            _normalize_session_field(payload.get("session_id"), required=False)
            if "session_id" in payload
            else None
        )
        tid_value = (
            _normalize_tab_field(payload.get("tab_id"), required=False)
            if "tab_id" in payload
            else None
        )
        if require:
            if sid_value is None or tid_value is None:
                raise BskHumanRequired("session_identity_missing")
        elif not has_any:
            return None, None
        if sid_value is None and tid_value is None:
            return None, None
        if (
            sid_value is not None
            and self._session_id
            and sid_value != self._session_id
        ):
            raise BskHumanRequired("session_identity_changed")
        if tid_value is not None and self._tab_id and tid_value != self._tab_id:
            raise BskHumanRequired("session_identity_changed")
        if check_stored:
            try:
                record = self.usage.session_record()
            except BskBlocked:
                raise
            if record and record.get("scope_fingerprint") == self._scope_fingerprint:
                stored_session = _strict_session_id(record.get("session_id"))
                stored_tab = _strict_tab_id(record.get("tab_id"))
                if sid_value is not None and (
                    stored_session is None or sid_value != stored_session
                ):
                    raise BskHumanRequired("session_identity_changed")
                if tid_value is not None and (
                    stored_tab is None or tid_value != stored_tab
                ):
                    raise BskHumanRequired("session_identity_changed")
        return sid_value, tid_value

    def _refresh_session(
        self,
        payload: dict,
        *,
        require_identity: bool = False,
        check_stored: bool = True,
    ) -> None:
        context_id, observation_id, session_id, tab_id = self._parse_session(
            payload, require_identity=require_identity
        )
        self._checked_identity(
            payload, require=require_identity, check_stored=check_stored
        )
        self._context_id = context_id
        self._observation_id = observation_id
        if session_id is not None:
            self._session_id = session_id
        if tab_id is not None:
            self._tab_id = tab_id

    def _validate_owned_session(self, payload: dict) -> None:
        record = self.usage.session_record()
        if not record or record.get("scope_fingerprint") != self._scope_fingerprint:
            raise BskHumanRequired("unowned_session")
        stored_session = _strict_session_id(record.get("session_id"))
        stored_tab = _strict_tab_id(record.get("tab_id"))
        if stored_session is None:
            raise BskHumanRequired("session_identity_missing")
        if stored_tab is None:
            raise BskHumanRequired("session_identity_missing")
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        sid_value = _normalize_session_field(
            payload.get("session_id"), required=True
        )
        tid_value = _normalize_tab_field(payload.get("tab_id"), required=True)
        if sid_value is None:
            raise BskHumanRequired("session_identity_missing")
        if tid_value is None:
            raise BskHumanRequired("session_identity_missing")
        if sid_value != stored_session:
            raise BskHumanRequired("session_identity_changed")
        if tid_value != stored_tab:
            raise BskHumanRequired("session_identity_changed")

    def _validate_click_identity(self, payload: dict) -> int:
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        tab_id = _normalize_tab_field(payload.get("tab_id"), required=True)
        record = self.usage.session_record()
        if not record or record.get("scope_fingerprint") != self._scope_fingerprint:
            raise BskHumanRequired("unowned_session")
        stored_tab = _strict_tab_id(record.get("tab_id"))
        if stored_tab is None:
            raise BskHumanRequired("session_identity_missing")
        if tab_id != stored_tab:
            raise BskHumanRequired("session_identity_changed")
        if self._tab_id is not None and tab_id != self._tab_id:
            raise BskHumanRequired("session_identity_changed")
        if "session_id" in payload:
            sid_value = _normalize_session_field(
                payload.get("session_id"), required=True
            )
            stored_session = _strict_session_id(record.get("session_id"))
            if stored_session is None:
                raise BskHumanRequired("session_identity_missing")
            if sid_value != stored_session:
                raise BskHumanRequired("session_identity_changed")
            if self._session_id is not None and sid_value != self._session_id:
                raise BskHumanRequired("session_identity_changed")
        for key in ("context_id", "observation_id"):
            if key in payload:
                _normalize_id_field(payload.get(key), required=True)
        return tab_id

    def _validate_read_identity(self, payload: dict) -> int:
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        tab_id = _normalize_tab_field(payload.get("tab_id"), required=True)
        record = self.usage.session_record()
        if not record or record.get("scope_fingerprint") != self._scope_fingerprint:
            raise BskHumanRequired("unowned_session")
        stored_tab = _strict_tab_id(record.get("tab_id"))
        if stored_tab is None:
            raise BskHumanRequired("session_identity_missing")
        if tab_id != stored_tab:
            raise BskHumanRequired("session_identity_changed")
        if self._tab_id is not None and tab_id != self._tab_id:
            raise BskHumanRequired("session_identity_changed")
        if "session_id" in payload:
            sid_value = _normalize_session_field(
                payload.get("session_id"), required=True
            )
            stored_session = _strict_session_id(record.get("session_id"))
            if stored_session is None:
                raise BskHumanRequired("session_identity_missing")
            if sid_value != stored_session or (
                self._session_id is not None and sid_value != self._session_id
            ):
                raise BskHumanRequired("session_identity_changed")
        scope = payload.get("scope")
        if not isinstance(scope, str) or scope != _READ_DOM_SCOPE:
            raise BskHumanRequired("scope_mismatch")
        if "frame_url" in payload:
            frame_url = payload.get("frame_url")
            if not isinstance(frame_url, str):
                raise BskHumanRequired("page_identity_changed")
            if frame_url.strip():
                frame_path = _safe_official_path(frame_url, allow_relative=True)
                if frame_path is None:
                    raise BskEnvironmentError("unexpected_host")
                marker = _url_human_signal(frame_url)
                if marker:
                    raise BskHumanRequired(marker)
        if "page_url" in payload and payload.get("page_url") is not None and not isinstance(
            payload.get("page_url"), str
        ):
            raise BskHumanRequired("page_identity_changed")
        if "items" in payload and not isinstance(payload.get("items"), list):
            raise BskCliError("bsk_output_invalid")
        if "truncated" in payload and not isinstance(payload.get("truncated"), bool):
            raise BskCliError("bsk_output_invalid")
        return tab_id

    @staticmethod
    def _classify_read_url(value: str) -> tuple[str, str | None]:
        path = _safe_official_path(value, allow_relative=True)
        if path is None:
            raise BskEnvironmentError("unexpected_host")
        marker = _url_human_signal(value)
        if marker:
            raise BskHumanRequired(marker)
        if path == "/search_result":
            return "search", None
        note_id = _note_id_from_path(value, allow_relative=True)
        if note_id is not None:
            return "note", note_id
        raise BskHumanRequired("page_identity_changed")

    def _validate_read_page_identity(
        self,
        payload: dict,
        *,
        expected_note_id: str | None = None,
        require_page_url: bool = False,
    ) -> None:
        page_url = payload.get("page_url")
        frame_url = payload.get("frame_url")
        expected = expected_note_id
        if expected is None and self._page_kind == "detail":
            expected = self._page_note_id
        mode = None
        page_note = None
        if page_url is not None and not isinstance(page_url, str):
            raise BskHumanRequired("page_identity_changed")
        if isinstance(page_url, str) and page_url.strip():
            page_kind, page_note = self._classify_read_url(page_url)
            if self._page_kind == "search":
                if page_kind != "search":
                    raise BskHumanRequired("page_identity_changed")
                if self._search_keyword and not _search_url_matches_keyword(
                    page_url, self._search_keyword
                ):
                    raise BskHumanRequired("page_identity_changed")
                mode = "search"
            else:
                if page_kind == "search":
                    if self._search_keyword and not _search_url_matches_keyword(
                        page_url, self._search_keyword
                    ):
                        raise BskHumanRequired("page_identity_changed")
                    if require_page_url:
                        raise BskHumanRequired("page_identity_changed")
                    mode = "pending_search"
                else:
                    if expected is not None and page_note != expected:
                        raise BskHumanRequired("page_identity_changed")
                    if (
                        self._page_note_id is not None
                        and page_note != self._page_note_id
                    ):
                        raise BskHumanRequired("page_identity_changed")
                    mode = "note"
        else:
            if require_page_url:
                raise BskHumanRequired("page_identity_changed")
            if frame_url is not None and isinstance(frame_url, str) and frame_url.strip():
                if self._page_kind == "search":
                    mode = "search"
                elif expected is not None or self._page_kind == "detail":
                    mode = "note"
                else:
                    mode = "search" if self._search_keyword else "note"
        if frame_url is not None:
            if not isinstance(frame_url, str):
                raise BskHumanRequired("page_identity_changed")
            if frame_url.strip():
                frame_kind, frame_note = self._classify_read_url(frame_url)
                if mode == "search":
                    if frame_kind != "search":
                        raise BskHumanRequired("page_identity_changed")
                    if self._search_keyword and not _search_url_matches_keyword(
                        frame_url, self._search_keyword
                    ):
                        raise BskHumanRequired("page_identity_changed")
                elif mode == "pending_search":
                    if frame_kind != "search":
                        raise BskHumanRequired("page_identity_changed")
                    if self._search_keyword and not _search_url_matches_keyword(
                        frame_url, self._search_keyword
                    ):
                        raise BskHumanRequired("page_identity_changed")
                else:
                    target = page_note if mode == "note" and page_note else expected
                    if frame_kind != "note" or (
                        target is not None and frame_note != target
                    ):
                        raise BskHumanRequired("page_identity_changed")

    def _precheck_read(
        self,
        payload: dict,
        *,
        expected_note_id: str | None = None,
        require_page_url: bool = False,
    ) -> None:
        """Check login/risk/page/identity before any ordinary read failure."""
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        signal = _payload_human_signal(payload)
        if signal:
            raise BskHumanRequired(signal)
        signed_out = _signed_out_signal(payload)
        if signed_out:
            raise BskHumanRequired(signed_out)
        for key in ("page_url", "frame_url"):
            candidate = payload.get(key)
            if isinstance(candidate, str) and candidate.strip():
                marker = _url_human_signal(candidate)
                if marker:
                    raise BskHumanRequired(marker)
        page_url = payload.get("page_url")
        if isinstance(page_url, str) and page_url.strip():
            marker = _url_human_signal(page_url)
            if marker:
                raise BskHumanRequired(marker)
        self._validate_read_identity(payload)
        self._validate_read_page_identity(
            payload,
            expected_note_id=expected_note_id,
            require_page_url=require_page_url,
        )

    def _record_open_session(self) -> None:
        self.usage.record_session(
            self._scope_fingerprint, self._session_id, self._tab_id
        )

    def _validate_page(
        self,
        payload: dict,
        kind: str,
        expected_note_id: str | None = None,
        *,
        allow_pending_detail: bool = False,
    ) -> None:
        signal = _payload_human_signal(payload)
        if signal:
            raise BskHumanRequired(signal)
        signed_out = _signed_out_signal(payload)
        if signed_out:
            raise BskHumanRequired(signed_out)
        marker_text = _collect_marker_text(payload)
        marker = _detect_human_required(marker_text)
        if marker:
            raise BskHumanRequired(marker)
        url = payload.get("url")
        if isinstance(url, str) and url.strip():
            path = _safe_official_path(url, allow_relative=False)
            if path is None:
                raise BskEnvironmentError("unexpected_host")
            marker = _url_human_signal(url)
            if marker:
                raise BskHumanRequired(marker)
            if kind == "search":
                if path != "/search_result":
                    raise BskHumanRequired("page_identity_changed")
                if self._search_keyword and not _search_url_matches_keyword(
                    url, self._search_keyword
                ):
                    raise BskHumanRequired("page_identity_changed")
            elif kind == "detail":
                if path == "/search_result":
                    if not allow_pending_detail:
                        raise BskHumanRequired("page_identity_changed")
                    if self._search_keyword and not _search_url_matches_keyword(
                        url, self._search_keyword
                    ):
                        raise BskHumanRequired("page_identity_changed")
                else:
                    found = _note_id_from_path(url)
                    if not found:
                        raise BskHumanRequired("page_identity_changed")
                    if expected_note_id and found != expected_note_id:
                        raise BskHumanRequired("page_identity_changed")
        frame_url = payload.get("frame_url")
        if frame_url is not None:
            if not isinstance(frame_url, str):
                raise BskHumanRequired("page_identity_changed")
            if frame_url.strip():
                frame_path = _safe_official_path(frame_url, allow_relative=True)
                if frame_path is None:
                    raise BskEnvironmentError("unexpected_host")
                marker = _url_human_signal(frame_url)
                if marker:
                    raise BskHumanRequired(marker)
                if kind == "search":
                    if frame_path != "/search_result":
                        raise BskHumanRequired("page_identity_changed")
                    if self._search_keyword and not _search_url_matches_keyword(
                        frame_url, self._search_keyword
                    ):
                        raise BskHumanRequired("page_identity_changed")
                elif kind == "detail":
                    if frame_path == "/search_result":
                        if not allow_pending_detail:
                            raise BskHumanRequired("page_identity_changed")
                        if self._search_keyword and not _search_url_matches_keyword(
                            frame_url, self._search_keyword
                        ):
                            raise BskHumanRequired("page_identity_changed")
                    else:
                        frame_note = _note_id_from_path(frame_url)
                        if not frame_note or (
                            expected_note_id and frame_note != expected_note_id
                        ):
                            raise BskHumanRequired("page_identity_changed")
        if _page_error_signal(payload, marker_text):
            raise BskEnvironmentError("error_page")
        unavailable = detect_note_unavailable(marker_text)
        if unavailable and kind == "detail":
            raise BskNoteUnavailable(unavailable)
        error_text = _payload_error_text(payload)
        if error_text:
            marker = _detect_human_required(error_text)
            if marker:
                raise BskHumanRequired(marker)
            if _looks_like_missing_session(error_text) or _payload_missing_session(payload):
                raise BskCliError("bsk_cli_exit", session_missing=True)
            raise BskEnvironmentError("bsk_page_error")
        if "reached" in payload and not _is_navigation_reached(payload.get("reached")):
            raise BskEnvironmentError("navigation_not_reached")

    def _validate_final_url(self, payload: dict, kind: str, expected_note_id: str | None = None) -> None:
        final_url = payload.get("final_url")
        if not _is_navigation_reached(payload.get("reached")):
            raise BskEnvironmentError("navigation_not_reached")
        if not isinstance(final_url, str) or not final_url.strip():
            raise BskEnvironmentError("navigation_unconfirmed")
        path = _safe_official_path(final_url, allow_relative=False)
        if path is None:
            raise BskEnvironmentError("unexpected_host")
        marker = _url_human_signal(final_url)
        if marker:
            raise BskHumanRequired(marker)
        if kind == "search":
            if path != "/search_result":
                raise BskHumanRequired("page_identity_changed")
            if self._search_keyword and not _search_url_matches_keyword(
                final_url, self._search_keyword
            ):
                raise BskHumanRequired("page_identity_changed")
        elif kind == "detail":
            found = _note_id_from_path(final_url)
            if not found or (expected_note_id and found != expected_note_id):
                raise BskHumanRequired("page_identity_changed")

    def _idle_session_owned(self, session_id) -> bool:
        if _strict_session_id(session_id) is None:
            return False
        record = self.usage.session_record()
        if not isinstance(record, dict):
            return False
        if record.get("scope_fingerprint") != self._scope_fingerprint:
            return False
        stored_session = _strict_session_id(record.get("session_id"))
        stored_tab = _strict_tab_id(record.get("tab_id"))
        if stored_session is None or stored_tab is None:
            return False
        if stored_session != session_id:
            return False
        if self._session_id is not None and self._session_id != stored_session:
            return False
        return True

    def _validate_idle_preflight_payload(self, payload: dict) -> None:
        if not isinstance(payload, dict):
            return
        data = payload.get("data")
        containers = [payload]
        if isinstance(data, dict):
            containers.append(data)
        for container in containers:
            signal = _payload_human_signal(container)
            if not signal:
                signal = _signed_out_signal(container)
            if signal:
                raise BskHumanRequired(signal)
        record = self.usage.session_record()
        stored_session = None
        stored_tab = None
        if isinstance(record, dict):
            stored_session = _strict_session_id(record.get("session_id"))
            stored_tab = _strict_tab_id(record.get("tab_id"))
        seen_session = None
        seen_tab = None
        for container in containers:
            if "session_id" in container:
                value = _normalize_session_field(
                    container.get("session_id"), required=True
                )
                if (
                    (stored_session is not None and value != stored_session)
                    or (seen_session is not None and value != seen_session)
                    or (self._session_id is not None and value != self._session_id)
                ):
                    raise BskHumanRequired("session_identity_changed")
                seen_session = value
            if "tab_id" in container:
                value = _normalize_tab_field(
                    container.get("tab_id"), required=True
                )
                if (
                    (stored_tab is not None and value != stored_tab)
                    or (seen_tab is not None and value != seen_tab)
                    or (self._tab_id is not None and value != self._tab_id)
                ):
                    raise BskHumanRequired("session_identity_changed")
                seen_tab = value
            if "scope" in container:
                value = container.get("scope")
                if not isinstance(value, str) or value != self.config.scope:
                    raise BskHumanRequired("scope_mismatch")

    def _probe_sync(self, *, allow_idle_timeout: bool = False) -> dict | None:
        try:
            payload = self._invoke(self.runner.sync)
        except BskCliError as error:
            if (
                (allow_idle_timeout or error.session_missing)
                and isinstance(error.error_payload, dict)
            ):
                self._validate_idle_preflight_payload(error.error_payload)
            if error.session_missing:
                return None
            if error.session_idle_timeout:
                if (
                    allow_idle_timeout
                    and self._idle_session_owned(error.idle_sid)
                ):
                    return None
                raise BskCliError(
                    "bsk_cli_exit",
                    cli_command=getattr(error, "cli_command", None),
                    exit_code=getattr(error, "exit_code", None),
                    detail=getattr(error, "detail", None),
                ) from None
            raise
        except BskHumanRequired:
            raise
        except BskEnvironmentError:
            raise
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        signal = _payload_human_signal(payload)
        if not signal:
            signal = _signed_out_signal(payload)
        if signal:
            raise BskHumanRequired(signal)
        if _payload_scope_mismatch(payload, self.config.scope):
            raise BskHumanRequired("scope_mismatch")
        if _payload_structured_reason(payload):
            error_text = _payload_error_text(payload)
            signal = _detect_human_required(error_text)
            if signal:
                raise BskHumanRequired(signal)
            raise BskCliError("bsk_cli_exit")
        if "session_idle_timeout" in _payload_error_text(payload).casefold():
            error_text = _payload_error_text(payload)
            signal = _detect_human_required(error_text)
            if signal:
                raise BskHumanRequired(signal)
            raise BskCliError("bsk_cli_exit")
        if _payload_missing_session(payload):
            return None
        code = payload.get("code")
        if (
            isinstance(code, str)
            and code.strip().casefold() == "not_found"
            and not payload.get("context_id")
            and not payload.get("observation_id")
        ):
            return None
        error_text = _payload_error_text(payload)
        if error_text:
            signal = _detect_human_required(error_text)
            if signal:
                raise BskHumanRequired(signal)
            if _looks_like_missing_session(error_text):
                return None
            raise BskEnvironmentError("bsk_page_error")
        url = payload.get("url")
        if isinstance(url, str) and url.strip():
            path = _safe_official_path(url, allow_relative=False)
            if path is None:
                raise BskEnvironmentError("unexpected_host")
            marker = _url_human_signal(url)
            if marker:
                raise BskHumanRequired(marker)
        if "context_id" not in payload or "observation_id" not in payload:
            raise BskHumanRequired("session_unverified")
        _normalize_id_field(payload.get("context_id"), required=True)
        _normalize_id_field(payload.get("observation_id"), required=True)
        self._checked_identity(payload, require=True, check_stored=True)
        return payload

    def _sync_existing(self, *, allow_pending_detail: bool = False) -> dict:
        payload = self._invoke(self.runner.sync)
        self._validate_page(
            payload,
            self._page_kind or "search",
            self._page_note_id,
            allow_pending_detail=allow_pending_detail,
        )
        self._refresh_session(payload, require_identity=True, check_stored=True)
        try:
            self.usage.record_login_status("session_active")
        except Exception:
            pass
        return payload

    def preflight(self) -> dict:
        return self._with_human_wall(self._preflight_unwrapped)

    def _preflight_unwrapped(self) -> dict:
        if self._preflight_ok:
            return {"ok": True, "browser_configured": True, "browser_connected": True}
        self._check_before_call()
        payload = self._invoke(self.runner.status)
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        signal = _payload_human_signal(payload)
        if signal:
            raise BskHumanRequired(signal)
        signed_out = _signed_out_signal(payload)
        if signed_out:
            raise BskHumanRequired(signed_out)
        error_text = _payload_error_text(payload)
        if error_text:
            signal = _detect_human_required(error_text)
            if signal:
                raise BskHumanRequired(signal)
            raise BskEnvironmentError("browser_list_unavailable")
        browsers = payload.get("browsers")
        if not isinstance(browsers, list):
            raise BskEnvironmentError("browser_list_unavailable")
        matches = []
        for entry in browsers:
            if not isinstance(entry, dict):
                raise BskEnvironmentError("browser_list_unavailable")
            instance_id = _strict_id_string(entry.get("instance_id"))
            if instance_id is None:
                raise BskEnvironmentError("browser_list_unavailable")
            if instance_id == self.config.browser:
                matches.append(entry)
        if not matches:
            try:
                self.usage.record_login_status("browser_unavailable")
            except Exception:
                pass
            raise BskEnvironmentError("configured_browser_not_connected")
        if len(matches) > 1:
            try:
                self.usage.record_login_status("browser_unavailable")
            except Exception:
                pass
            raise BskEnvironmentError("browser_identity_ambiguous")
        match = matches[0]
        if "logged_in" in match:
            if not isinstance(match.get("logged_in"), bool):
                try:
                    self.usage.record_login_status("browser_unavailable")
                except Exception:
                    pass
                raise BskEnvironmentError("browser_state_invalid")
            if match.get("logged_in") is False:
                try:
                    self.usage.record_login_status("login_required")
                except Exception:
                    pass
                raise BskHumanRequired("login_required")
        version_skew = match.get("version_skew")
        unresponsive = match.get("unresponsive")
        if not isinstance(version_skew, bool) or not isinstance(unresponsive, bool):
            try:
                self.usage.record_login_status("browser_unavailable")
            except Exception:
                pass
            raise BskEnvironmentError("browser_state_invalid")
        if unresponsive:
            try:
                self.usage.record_login_status("browser_unavailable")
            except Exception:
                pass
            raise BskEnvironmentError("browser_unresponsive")
        if version_skew:
            try:
                self.usage.record_login_status("browser_unavailable")
            except Exception:
                pass
            raise BskEnvironmentError("browser_version_skew")
        ws_port = payload.get("ws_port")
        if (
            isinstance(ws_port, bool)
            or not isinstance(ws_port, int)
            or not (1 <= ws_port <= 65535)
        ):
            try:
                self.usage.record_login_status("browser_unavailable")
            except Exception:
                pass
            raise BskEnvironmentError("browser_endpoint_unavailable")
        if "logged_in" in match:
            try:
                self.usage.record_login_status("session_active")
            except Exception:
                pass
        else:
            try:
                self.usage.record_login_status("connected")
            except Exception:
                pass
        self._preflight_ok = True
        return {
            "ok": True,
            "browser_configured": True,
            "browser_connected": True,
        }

    def _ensure_batch_started(self) -> None:
        if self._batch_started:
            return
        self._check_before_call()
        self.usage.begin_batch(self.config, self._now())
        self._batch_started = True

    def _persist_open_identity(self, payload) -> None:
        """Best-effort store a valid open identity before page validation.

        A reopened page can fail validation after BSK already rotated the
        session. Persist its own-scope identity first so a later probe compares
        against the live session rather than the stale one. Never mask the
        original validation error and never clear a stored record.
        """
        if not isinstance(payload, dict):
            return
        try:
            ctx_value = _normalize_id_field(
                payload.get("context_id"), required=True
            )
            obs_value = _normalize_id_field(
                payload.get("observation_id"), required=True
            )
            sid_value = _normalize_session_field(
                payload.get("session_id"), required=True
            )
            tid_value = _normalize_tab_field(payload.get("tab_id"), required=True)
        except Exception:
            return
        if sid_value is None or tid_value is None:
            return
        if self._session_id is not None and sid_value != self._session_id:
            return
        if self._tab_id is not None and tid_value != self._tab_id:
            return
        self._context_id = ctx_value
        self._observation_id = obs_value
        self._session_id = sid_value
        self._tab_id = tid_value
        try:
            self._record_open_session()
        except Exception:
            pass

    def _accept_open_payload(
        self,
        payload: dict,
        *,
        kind: str,
        expected_note_id: str | None = None,
    ) -> dict:
        self._persist_open_identity(payload)
        signal = _payload_human_signal(payload)
        if not signal:
            signal = _signed_out_signal(payload)
        if signal:
            raise BskHumanRequired(signal)
        if isinstance(payload, dict):
            marker = _detect_human_required(_payload_error_text(payload))
            if marker:
                raise BskHumanRequired(marker)
        self._validate_page(payload, kind, expected_note_id)
        self._refresh_session(payload, require_identity=True, check_stored=False)
        self._record_open_session()
        try:
            self.usage.record_login_status("session_active")
        except Exception:
            pass
        self._page_kind = kind
        self._page_note_id = expected_note_id
        return payload

    def _recover_open_after_observation_changed(
        self,
        url: str,
        *,
        kind: str,
        expected_note_id: str | None = None,
    ) -> dict:
        try:
            self._invoke(self.runner.close)
        except BskCliError as error:
            if not _is_close_session_gone_error(error, self.config.scope):
                raise
        self._check_before_call()
        self._session_id = None
        self._tab_id = None
        self._context_id = None
        self._observation_id = None
        try:
            payload = self._invoke(lambda: self.runner.open(url))
        except BskHumanRequired as error:
            self._persist_open_identity(error.error_payload)
            raise
        return self._accept_open_payload(
            payload, kind=kind, expected_note_id=expected_note_id
        )

    def _check_batch_gate(self) -> None:
        self._check_before_call()
        if self._round_loads >= int(self.config.max_round_loads):
            raise BskBlocked("load_limit_reached")
        if self._batch_started:
            return
        self.usage.check_batch_gate(self.config, self._now())

    def _open_url(
        self,
        url: str,
        *,
        kind: str,
        expected_note_id: str | None = None,
        allow_idle_timeout: bool = False,
    ) -> dict:
        if self._round_loads >= int(self.config.max_round_loads):
            raise BskBlocked("load_limit_reached")
        if not is_official_url(url):
            raise BskEnvironmentError("unexpected_host")
        path = _safe_official_path(url, allow_relative=False)
        if path is None:
            raise BskEnvironmentError("unexpected_host")
        if kind == "search" and path != "/search_result":
            raise BskEnvironmentError("navigation_target_forbidden")
        if kind == "detail":
            target_id = _note_id_from_path(url)
            if not target_id or (expected_note_id and target_id != expected_note_id):
                raise BskEnvironmentError("navigation_target_forbidden")
        self.preflight()
        recorded_session = False
        try:
            record = self.usage.session_record()
        except BskBlocked:
            record = None
        if isinstance(record, dict) and record.get("session_id"):
            recorded_session = True
        if recorded_session:
            self.runner.wait_page_interval()
            existing = self._probe_sync(allow_idle_timeout=allow_idle_timeout)
        else:
            existing = self._probe_sync(allow_idle_timeout=allow_idle_timeout)
            if existing is not None:
                self._validate_owned_session(existing)
            self.runner.wait_page_interval()
            if existing is not None:
                existing = self._probe_sync(allow_idle_timeout=allow_idle_timeout)
        if existing is not None:
            self._validate_owned_session(existing)
            self._refresh_session(existing, require_identity=True, check_stored=True)
            self._check_before_call()
            self._ensure_batch_started()
            self._consume_load(kind)
            try:
                payload = self._invoke(
                    lambda: self.runner.navigate(
                        url,
                        self._context_id,
                        self._observation_id,
                        already_throttled=True,
                    )
                )
            except BskCliError as error:
                if not _is_observation_changed_error(error):
                    raise
                return self._recover_open_after_observation_changed(
                    url,
                    kind=kind,
                    expected_note_id=expected_note_id,
                )
            signal = _payload_human_signal(payload)
            if not signal:
                signal = _signed_out_signal(payload)
            if signal:
                raise BskHumanRequired(signal)
            if isinstance(payload, dict):
                marker = _detect_human_required(_payload_error_text(payload))
                if marker:
                    raise BskHumanRequired(marker)
            self._validate_final_url(payload, kind, expected_note_id)
            self._validate_page(payload, kind, expected_note_id)
            self._checked_identity(
                payload, require=False, check_stored=True
            )
            if "context_id" in payload or "observation_id" in payload:
                self._refresh_session(
                    payload, require_identity=False, check_stored=True
                )
            self._page_kind = kind
            self._page_note_id = expected_note_id
            fresh = self._sync_existing(allow_pending_detail=(kind == "detail"))
            self._validate_page(
                fresh,
                kind,
                expected_note_id,
                allow_pending_detail=(kind == "detail"),
            )
            return fresh
        self._check_before_call()
        self._ensure_batch_started()
        self._consume_load(kind)
        try:
            payload = self._invoke(
                lambda: self.runner.open(url, already_throttled=True)
            )
        except BskHumanRequired as error:
            self._persist_open_identity(error.error_payload)
            raise
        return self._accept_open_payload(
            payload, kind=kind, expected_note_id=expected_note_id
        )

    def _read_href(self, ref: str) -> str | None:
        payload = self._invoke(
            lambda: self.runner.read(
                context_id=self._context_id,
                ref=ref,
                fields=[{"key": "href", "read": "attribute", "attribute": "href"}],
            )
        )
        self._precheck_read(payload)
        error_text = _payload_error_text(payload)
        if error_text:
            signal = _detect_human_required(error_text)
            if signal:
                raise BskHumanRequired(signal)
            return None
        page_url = payload.get("page_url")
        if not isinstance(page_url, str) or not page_url.strip():
            raise BskHumanRequired("page_identity_changed")
        path = _safe_official_path(page_url, allow_relative=True)
        if path is None:
            raise BskEnvironmentError("unexpected_host")
        marker = _url_human_signal(page_url)
        if marker:
            raise BskHumanRequired(marker)
        if path != "/search_result":
            raise BskHumanRequired("page_identity_changed")
        if self._search_keyword and not _search_url_matches_keyword(
            page_url, self._search_keyword
        ):
            raise BskHumanRequired("page_identity_changed")
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            return None
        values = items[0].get("values") if isinstance(items[0], dict) else None
        if not isinstance(values, dict):
            return None
        href = values.get("href")
        if not isinstance(href, str) or not href.strip():
            return None
        normalized = _normalize_note_href(href)
        return normalized[1] if normalized else None

    def _harvest_search_cards_batch(self, max_items: int) -> list[dict]:
        card_limit = min(_MAX_SEARCH_CANDIDATES, max(1, int(max_items)))
        payload = self._invoke(
            lambda: self.runner.read(
                context_id=self._context_id,
                selector="section.note-item",
                max_nodes=card_limit,
                fields=[
                    {
                        "key": "title_href",
                        "selector": "a.title",
                        "read": "attribute",
                        "attribute": "href",
                    },
                    {
                        "key": "cover_href",
                        "selector": "a.cover",
                        "read": "attribute",
                        "attribute": "href",
                    },
                    {
                        "key": "title",
                        "selector": "a.title, .title",
                        "read": "text",
                    },
                    {
                        "key": "author",
                        "selector": ".author-wrapper .name, .name",
                        "read": "text",
                    },
                    {
                        "key": "list_time",
                        "selector": ".time",
                        "read": "text",
                    },
                ],
            )
        )
        if isinstance(payload, dict) and not payload:
            return []
        self._precheck_read(payload)
        error_text = _payload_error_text(payload)
        if error_text:
            signal = _detect_human_required(error_text)
            if signal:
                raise BskHumanRequired(signal)
            return []
        page_url = payload.get("page_url")
        if not isinstance(page_url, str) or not page_url.strip():
            raise BskHumanRequired("page_identity_changed")
        path = _safe_official_path(page_url, allow_relative=True)
        if path is None:
            raise BskEnvironmentError("unexpected_host")
        marker = _url_human_signal(page_url)
        if marker:
            raise BskHumanRequired(marker)
        if path != "/search_result":
            raise BskHumanRequired("page_identity_changed")
        if self._search_keyword and not _search_url_matches_keyword(
            page_url, self._search_keyword
        ):
            raise BskHumanRequired("page_identity_changed")
        if callable(self.should_stop) and self.should_stop():
            raise BskBlocked("stopped")
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            return []
        notes: list[dict] = []
        seen_ids: set[str] = set()
        for item in items[:card_limit]:
            values = item.get("values") if isinstance(item, dict) else None
            if not isinstance(values, dict):
                continue
            normalized_options = []
            for key in ("title_href", "cover_href"):
                candidate = _normalize_note_href(values.get(key))
                if candidate is not None:
                    normalized_options.append(candidate)
            normalized = next(
                (
                    option
                    for option in normalized_options
                    if "xsec_token=" in option[1]
                ),
                normalized_options[0] if normalized_options else None,
            )
            if normalized is None:
                continue
            note_id, in_memory_url = normalized
            if note_id in seen_ids:
                continue
            seen_ids.add(note_id)
            raw_list_time = _clean_card_text(values.get("list_time"), 80)
            parsed_list_time = (
                normalize_publish_time(
                    raw_list_time, now=self._now(), timezone="+08:00"
                )
                if raw_list_time
                else None
            )
            list_time = parsed_list_time or raw_list_time or None
            self._search_candidates[note_id] = {
                "ref": None,
                "context_id": self._context_id,
                "observation_id": self._observation_id,
                "in_memory_url": in_memory_url,
                "published_at": parsed_list_time,
                "list_time": list_time,
            }
            notes.append(
                {
                    "note_id": note_id,
                    "title": _clean_card_text(values.get("title"), 300),
                    "body": "",
                    "cover_text": "",
                    "author_id": "",
                    "author_display": _clean_card_text(values.get("author"), 100),
                    "published_at": parsed_list_time,
                    "list_time": list_time,
                    "comments": [],
                }
            )
            if len(notes) >= card_limit:
                break
        return notes

    def _reload_search_page(self, keyword: str) -> None:
        url = canonical_search_url(keyword)
        self._search_url = url
        self._page_kind = "search"
        self._page_note_id = None
        self._search_link_reads_left = self.config.max_link_reads
        self._search_refs_seen = set()
        payload = self._open_url(url, kind="search")
        self._search_candidates = {}
        self._harvest_search_links(payload)

    def _harvest_search_links(
        self, payload: dict, *, max_reads: int | None = None
    ) -> list[dict]:
        batch_limit = (
            _MAX_SEARCH_CANDIDATES
            if max_reads is None
            else min(_MAX_SEARCH_CANDIDATES, max_reads)
        )
        batch_notes = self._harvest_search_cards_batch(batch_limit)
        if batch_notes:
            self._enrich_batch_candidate_tokens(
                payload, batch_notes, max_reads=batch_limit
            )
            return batch_notes
        text = _vom_text(payload)
        raw_refs = _link_refs_from_text(text)
        ref_positions = {}
        for index, (ref, _label) in enumerate(raw_refs):
            ref_positions.setdefault(ref, index)
        refs = _ordered_search_refs(raw_refs)
        notes: list[dict] = []
        seen_ids: set[str] = set()
        reads = 0
        for ref, label in refs:
            if len(notes) >= _MAX_SEARCH_CANDIDATES:
                break
            if label.strip() and _is_generic_link_label(label):
                continue
            if ref in self._search_refs_seen:
                continue
            if max_reads is not None and reads >= max_reads:
                break
            if self._search_link_reads_left <= 0:
                break
            if callable(self.should_stop) and self.should_stop():
                raise BskBlocked("stopped")
            reads += 1
            self._search_link_reads_left -= 1
            self._search_refs_seen.add(ref)
            href = self._read_href(ref)
            if callable(self.should_stop) and self.should_stop():
                raise BskBlocked("stopped")
            if not href:
                continue
            note_id = _note_id_from_path(href, allow_relative=True)
            if not note_id or note_id in seen_ids:
                continue
            seen_ids.add(note_id)
            self._search_candidates[note_id] = {
                "ref": ref,
                "context_id": self._context_id,
                "observation_id": self._observation_id,
                "in_memory_url": href,
            }
            title_hint = label
            if not title_hint.strip():
                position = ref_positions.get(ref)
                if position is not None:
                    for neighbor in (position + 1, position - 1):
                        if 0 <= neighbor < len(raw_refs):
                            candidate_label = raw_refs[neighbor][1].strip()
                            if candidate_label:
                                title_hint = candidate_label
                                break
            notes.append(
                {
                    "note_id": note_id,
                    "title": title_hint,
                    "body": "",
                    "cover_text": "",
                    "author_id": "",
                    "author_display": "",
                    "published_at": None,
                    "list_time": None,
                    "comments": [],
                }
            )
        return notes

    def _candidate_has_deliverable_token(self, note_id: str) -> bool:
        candidate = self._search_candidates.get(note_id)
        if not isinstance(candidate, dict):
            return False
        raw = candidate.get("in_memory_url")
        if not isinstance(raw, str) or not raw:
            return False
        return safe_note_source_url(note_id, raw) != canonical_note_url(note_id)

    def _enrich_batch_candidate_tokens(
        self, payload: dict, notes: list[dict], *, max_reads: int | None = None
    ) -> None:
        """Fill missing xsec tokens from any card anchor exposed by page links.

        Batch card fields only cover the known title and cover anchors. Some
        live cards put the tokenized link on another anchor; reading the VOM
        link refs in the same bounded/quota-checked way covers that shape
        without changing the batch selector contract.
        """
        missing = {
            note["note_id"]
            for note in notes
            if isinstance(note, dict)
            and isinstance(note.get("note_id"), str)
            and not self._candidate_has_deliverable_token(note["note_id"])
        }
        if not missing:
            return
        text = _vom_text(payload)
        refs = _ordered_search_refs(_link_refs_from_text(text))
        reads = 0
        for ref, _label in refs:
            if not missing:
                break
            if callable(self.should_stop) and self.should_stop():
                raise BskBlocked("stopped")
            if ref in self._search_refs_seen:
                continue
            if max_reads is not None and reads >= max_reads:
                break
            if self._search_link_reads_left <= 0:
                break
            reads += 1
            self._search_link_reads_left -= 1
            self._search_refs_seen.add(ref)
            href = self._read_href(ref)
            if callable(self.should_stop) and self.should_stop():
                raise BskBlocked("stopped")
            if not href:
                continue
            note_id = _note_id_from_path(href, allow_relative=True)
            if not note_id or note_id not in missing:
                continue
            candidate = self._search_candidates.get(note_id)
            if isinstance(candidate, dict):
                candidate["in_memory_url"] = href
            if self._candidate_has_deliverable_token(note_id):
                missing.discard(note_id)

    def search_notes(self, keyword: str, *, page: int = 1) -> list[dict]:
        return self._with_human_wall(
            lambda: self._search_notes_unwrapped(keyword, page=page)
        )

    def _search_notes_unwrapped(self, keyword: str, *, page: int = 1) -> list[dict]:
        if isinstance(page, bool) or not isinstance(page, int) or page != 1:
            raise BskBlocked("pagination_forbidden")
        try:
            url = canonical_search_url(keyword)
        except ValueError:
            raise BskBlocked("keyword_invalid") from None
        if self.searches_made >= self.max_searches:
            raise BskBlocked("search_limit_reached")
        query_key = _normalize_query_key(keyword)
        if self.query_cooldown_s > 0:
            remaining = self.usage.query_cooldown_remaining(
                query_key, self.query_cooldown_s, self._now()
            )
            if remaining > 0:
                self.skipped_query_cooldown += 1
                self.last_search_status = "skipped_query_cooldown"
                return []
        self.last_search_status = None
        new_batch_preflight = not self._batch_started
        self._ensure_browser_lease()
        self._check_batch_gate()
        if self.query_cooldown_s > 0:
            try:
                self.usage.record_query_run(query_key, self._now())
            except BskBlocked:
                raise
            except Exception:
                raise BskBlocked("usage_state_abnormal") from None
        self.searches_made += 1
        self._search_keyword = keyword
        self._search_url = url
        self._search_candidates = {}
        self._search_link_reads_left = self.config.max_link_reads
        self._search_refs_seen = set()
        self._page_kind = "search"
        self._page_note_id = None
        payload = self._open_url(
            url,
            kind="search",
            allow_idle_timeout=new_batch_preflight,
        )
        notes = self._harvest_search_links(
            payload, max_reads=self._search_link_reads_left
        )
        steps = 0
        while (
            not notes
            and steps < self.config.max_settle_steps
            and self._search_link_reads_left > 0
        ):
            self._settle_wait()
            payload = self._sync_existing()
            self._search_candidates = {}
            steps += 1
            notes = self._harvest_search_links(
                payload, max_reads=self._search_link_reads_left
            )
        return notes

    def _detail_read_body(self, note_id: str) -> dict:
        payload = self._invoke(
            lambda: self.runner.read(
                context_id=self._context_id,
                selector="body",
                max_nodes=1,
                fields=[
                    {"key": "title", "selector": "#detail-title", "read": "text"},
                    {"key": "desc", "selector": "#detail-desc", "read": "text"},
                    {"key": "date", "selector": ".note-content .date", "read": "text"},
                ],
            )
        )
        self._precheck_read(payload, expected_note_id=note_id)
        error_text = _payload_error_text(payload)
        if error_text:
            marker = _detect_human_required(error_text)
            if marker:
                raise BskHumanRequired(marker)
            raise BskEnvironmentError("detail_unparseable")
        page_url = payload.get("page_url")
        if not isinstance(page_url, str) or not page_url.strip():
            raise BskRenderPending("page_url_missing")
        marker = _url_human_signal(page_url)
        if marker:
            raise BskHumanRequired(marker)
        path = _safe_official_path(page_url, allow_relative=True)
        if path is None:
            raise BskEnvironmentError("page_url_mismatch")
        if path == "/search_result":
            raise BskRenderPending("old_page")
        found_id = _note_id_from_path(page_url, allow_relative=True)
        if found_id is None or found_id != note_id:
            raise BskHumanRequired("page_identity_changed")
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise BskRenderPending("detail_empty")
        values = items[0].get("values") if isinstance(items[0], dict) else None
        if not isinstance(values, dict):
            raise BskRenderPending("detail_empty")
        title = values.get("title")
        desc = values.get("desc")
        date_text = values.get("date")
        title = " ".join(str(title).split()) if isinstance(title, str) else ""
        desc = str(desc).replace("\x00", "").strip() if isinstance(desc, str) else ""
        combined = "%s\n%s" % (title, desc)
        unavailable = detect_note_unavailable(combined)
        if unavailable:
            raise BskNoteUnavailable(unavailable)
        error_page = _detect_error_page(title) or (
            len(combined) <= 160 and _detect_error_page(combined)
        )
        if error_page:
            raise BskEnvironmentError("error_page")
        if not title and not desc:
            raise BskRenderPending("detail_empty")
        human = _detect_human_required(combined)
        if human:
            raise BskHumanRequired(human)
        return {
            "title": title[:300],
            "body": desc[:20000],
            "published_at": _parse_detail_date(date_text, now=self._now()),
        }

    def _detail_read_body_settled(self, note_id: str) -> dict:
        pending_reason = "detail_unparseable"
        for attempt in range(self.config.max_settle_steps + 1):
            if attempt > 0:
                self._settle_wait()
                self._sync_existing(allow_pending_detail=True)
            try:
                return self._detail_read_body(note_id)
            except BskRenderPending as pending:
                pending_reason = pending.reason
        if pending_reason in ("page_url_missing", "old_page"):
            raise BskEnvironmentError("page_url_mismatch")
        raise BskEnvironmentError("detail_unparseable")

    def _detail_read_author(self) -> tuple[str, str]:
        payload = self._invoke(
            lambda: self.runner.read(
                context_id=self._context_id,
                selector=".author-container a",
                fields=[{"key": "href", "read": "attribute", "attribute": "href"}],
            )
        )
        self._precheck_read(
            payload,
            expected_note_id=self._page_note_id,
            require_page_url=True,
        )
        error_text = _payload_error_text(payload)
        if error_text:
            marker = _detect_human_required(error_text)
            if marker:
                raise BskHumanRequired(marker)
            return "", ""
        self._validate_read_page(payload)
        items = payload.get("items")
        ids: set[str] = set()
        if isinstance(items, list):
            for item in items[:2]:
                if not isinstance(item, dict):
                    continue
                values = item.get("values")
                if not isinstance(values, dict):
                    continue
                author_id = _author_id_from_href(values.get("href"))
                if author_id:
                    ids.add(author_id)
        if len(ids) == 1:
            author_id = next(iter(ids))
            return author_id, author_id
        return "", ""

    def _detail_read_comments(self, note_id: str, limit: int) -> list[dict]:
        max_items = max(
            _MAX_COMMENTS_BOUNDS[0], min(_MAX_COMMENTS_BOUNDS[1], int(limit))
        )
        if max_items <= 0:
            return []
        payload = self._invoke(
            lambda: self.runner.read(
                context_id=self._context_id,
                selector=".comments-container .comment-item",
                max_nodes=max_items,
                fields=[
                    {"key": "id", "read": "attribute", "attribute": "id"},
                    {"key": "content", "selector": ".content", "read": "text"},
                    {"key": "date", "selector": ".date", "read": "text"},
                    {"key": "author", "selector": ".author a", "read": "attribute", "attribute": "href"},
                ],
            )
        )
        self._precheck_read(
            payload, expected_note_id=note_id, require_page_url=True
        )
        error_text = _payload_error_text(payload)
        if error_text:
            marker = _detect_human_required(error_text)
            if marker:
                raise BskHumanRequired(marker)
            raise BskEnvironmentError("comments_unparseable")
        self._validate_read_page(payload, expected_note_id=note_id)
        items = payload.get("items")
        if not isinstance(items, list):
            return []
        comments: list[dict] = []
        seen: set[str] = set()
        for item in items[:max_items]:
            if len(comments) >= max_items:
                break
            if not isinstance(item, dict):
                continue
            values = item.get("values")
            if not isinstance(values, dict):
                continue
            comment_id = _valid_comment_id(values.get("id"))
            if not comment_id or comment_id in seen:
                continue
            content = values.get("content")
            if not isinstance(content, str) or not content.strip():
                continue
            author_id = _author_id_from_href(values.get("author")) or ""
            seen.add(comment_id)
            comments.append(
                {
                    "comment_id": comment_id,
                    "content": " ".join(content.replace("\x00", " ").split())[:5000],
                    "date": _parse_detail_date(values.get("date"), now=self._now()),
                    "user_id": author_id,
                    "nickname": author_id,
                }
            )
        return comments

    def _validate_read_page(
        self, payload: dict, *, expected_note_id: str | None = None
    ) -> None:
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        if payload.get("logged_in") is False:
            raise BskHumanRequired("login_required")
        page_url = payload.get("page_url")
        if not isinstance(page_url, str) or not page_url.strip():
            raise BskHumanRequired("page_identity_changed")
        path = _safe_official_path(page_url, allow_relative=True)
        if path is None:
            raise BskEnvironmentError("unexpected_host")
        marker = _url_human_signal(page_url)
        if marker:
            raise BskHumanRequired(marker)
        note_id = expected_note_id or self._page_note_id
        if note_id is not None:
            found = _note_id_from_path(page_url, allow_relative=True)
            if not found or found != note_id:
                raise BskHumanRequired("page_identity_changed")

    def _resolve_cover_text(self, note: dict) -> str:
        cover = note.get("cover_text") or ""
        if isinstance(cover, str) and cover.strip():
            self.ocr_status = "provided"
            return cover.strip()
        if self.config.ocr and callable(self.ocr_fn):
            try:
                result = self.ocr_fn(note)
            except Exception:
                self.ocr_status = "degraded"
                return ""
            if isinstance(result, str) and result.strip():
                self.ocr_status = "ok"
                return result.strip()
            self.ocr_status = "degraded"
            return ""
        if self.config.ocr:
            self.ocr_status = "degraded"
        else:
            self.ocr_status = "disabled"
        return ""

    def _read_detail(self, note_id: str, *, include_comments: bool, comment_limit: int) -> dict:
        body = self._detail_read_body_settled(note_id)
        author_id, author_display = self._detail_read_author()
        comments: list[dict] = []
        if include_comments:
            comments = self._detail_read_comments(note_id, comment_limit)
        candidate = self._search_candidates.get(note_id)
        card_published = (
            candidate.get("published_at") if isinstance(candidate, dict) else None
        )
        card_list_time = (
            candidate.get("list_time") if isinstance(candidate, dict) else None
        )
        body_published = body["published_at"]
        note = {
            "note_id": note_id,
            "title": body["title"],
            "body": body["body"],
            "cover_text": "",
            "author_id": author_id,
            "author_display": author_display,
            "published_at": body_published or card_published,
            "list_time": card_published or body_published or card_list_time or "",
            "comments": comments,
        }
        note["cover_text"] = self._resolve_cover_text(note)
        return {"note": note, "comments": comments}

    def _click_detail(self, note_id: str, candidate: dict, include_comments: bool, comment_limit: int) -> dict:
        if (
            not candidate
            or self._page_kind != "search"
            or candidate.get("context_id") != self._context_id
            or candidate.get("observation_id") != self._observation_id
        ):
            raise BskEnvironmentError("link_ref_unavailable")
        ref = candidate.get("ref")
        if not isinstance(ref, str) or not _REF_RE.match(ref):
            raise BskBlocked("click_target_forbidden")
        if self.details_made >= self.max_details:
            raise BskBlocked("detail_limit_reached")
        self._check_before_call()
        self._consume_load("detail")
        self.details_made += 1
        payload = self._invoke(
            lambda: self.runner.click(ref, self._context_id, self._observation_id)
        )
        signal = _payload_human_signal(payload)
        if signal:
            raise BskHumanRequired(signal)
        if not isinstance(payload, dict):
            raise BskCliError("bsk_output_invalid")
        signed_out = _signed_out_signal(payload)
        if signed_out:
            raise BskHumanRequired(signed_out)
        page_url = payload.get("page_url")
        if isinstance(page_url, str) and page_url.strip():
            if _safe_official_path(page_url, allow_relative=True) is None:
                raise BskEnvironmentError("unexpected_host")
            marker = _url_human_signal(page_url)
            if marker:
                raise BskHumanRequired(marker)
            page_note = _note_id_from_path(page_url, allow_relative=True)
            if page_note is not None and page_note != note_id:
                raise BskHumanRequired("page_identity_changed")
        frame_url = payload.get("frame_url")
        if frame_url is not None:
            if not isinstance(frame_url, str):
                raise BskHumanRequired("page_identity_changed")
            if frame_url.strip():
                if _safe_official_path(frame_url, allow_relative=True) is None:
                    raise BskEnvironmentError("unexpected_host")
                marker = _url_human_signal(frame_url)
                if marker:
                    raise BskHumanRequired(marker)
                frame_note = _note_id_from_path(frame_url, allow_relative=True)
                if frame_note != note_id:
                    raise BskHumanRequired("page_identity_changed")
        error_text = _payload_error_text(payload)
        has_identity = any(
            key in payload
            for key in ("tab_id", "session_id", "context_id", "observation_id")
        )
        if "used_ref" in payload and not _used_ref_matches(payload.get("used_ref"), ref):
            raise BskHumanRequired("click_ref_mismatch")
        if error_text:
            if has_identity:
                self._validate_click_identity(payload)
            marker = _detect_human_required(error_text)
            if marker:
                raise BskHumanRequired(marker)
            if _looks_like_missing_session(error_text):
                raise BskCliError("bsk_cli_exit", session_missing=True)
            raise BskEnvironmentError("bsk_page_error")
        self._validate_click_identity(payload)
        if not _used_ref_matches(payload.get("used_ref"), ref):
            raise BskHumanRequired("click_ref_mismatch")
        self._page_kind = "detail"
        self._page_note_id = note_id
        self._sync_existing(allow_pending_detail=True)
        return self._read_detail(
            note_id, include_comments=include_comments, comment_limit=comment_limit
        )

    def fetch_note(
        self, note_id: str, *, include_comments: bool = True, comment_limit: int = 20
    ) -> dict:
        result = self._with_human_wall(
            lambda: self._fetch_note_unwrapped(
                note_id, include_comments=include_comments, comment_limit=comment_limit
            )
        )
        self._record_success()
        return result

    def _fetch_note_unwrapped(
        self, note_id: str, *, include_comments: bool = True, comment_limit: int = 20
    ) -> dict:
        note_id = validate_note_id(note_id)
        if self.usage.seen(note_id):
            return {"note": None, "comments": [], "skipped": "already_read"}
        effective_limit = min(
            _MAX_COMMENTS_BOUNDS[1], max(0, int(comment_limit)), self.max_comments
        )
        if self.details_made >= self.max_details:
            raise BskBlocked("detail_limit_reached")
        self._ensure_browser_lease()
        self._check_batch_gate()
        candidate = self._search_candidates.get(note_id)
        if (
            candidate is not None
            and self._page_kind == "search"
            and candidate.get("ref")
        ):
            self._ensure_batch_started()
            result = self._click_detail(
                note_id, candidate, include_comments, effective_limit
            )
        elif (
            candidate is not None
            and isinstance(candidate.get("in_memory_url"), str)
            and candidate.get("in_memory_url")
        ):
            self._ensure_batch_started()
            self.details_made += 1
            payload = self._open_url(
                candidate["in_memory_url"],
                kind="detail",
                expected_note_id=note_id,
            )
            signal = _payload_human_signal(payload)
            if signal:
                raise BskHumanRequired(signal)
            result = self._read_detail(
                note_id,
                include_comments=include_comments,
                comment_limit=effective_limit,
            )
        elif candidate is not None and self._search_keyword:
            self._ensure_batch_started()
            self._reload_search_page(self._search_keyword)
            fresh_candidate = self._search_candidates.get(note_id)
            if fresh_candidate is None:
                raise BskEnvironmentError("link_ref_unavailable")
            result = self._click_detail(
                note_id, fresh_candidate, include_comments, effective_limit
            )
        else:
            self.details_made += 1
            payload = self._open_url(
                canonical_note_url(note_id), kind="detail", expected_note_id=note_id
            )
            signal = _payload_human_signal(payload)
            if signal:
                raise BskHumanRequired(signal)
            result = self._read_detail(
                note_id, include_comments=include_comments, comment_limit=effective_limit
            )
        self.usage.mark_read(note_id, self._now())
        return result

    def to_records(
        self,
        note: dict,
        comments,
        *,
        collected_at=None,
        include_comments: bool = True,
        comment_limit: int = 20,
    ) -> list[dict]:
        note_id = note.get("note_id") if isinstance(note, dict) else None
        deliverable_url = None
        if isinstance(note_id, str):
            candidate = self._search_candidates.get(note_id)
            if isinstance(candidate, dict):
                raw = candidate.get("in_memory_url")
                if isinstance(raw, str) and raw:
                    deliverable_url = safe_note_source_url(note_id, raw)
        record = build_post_record(
            self.driver_id,
            note,
            collected_at=collected_at,
            observation_prefix="bsk",
            source_url=deliverable_url,
        )
        records = [record]
        if include_comments:
            author_id = note.get("author_id")
            records.extend(
                build_comment_records(
                    self.driver_id,
                    note["note_id"],
                    comments or [],
                    note_author_id=author_id,
                    collected_at=collected_at,
                    limit=min(
                        _MAX_COMMENTS_BOUNDS[1],
                        max(0, int(comment_limit)),
                        self.max_comments,
                    ),
                    source_url=deliverable_url,
                )
            )
        return records

    def verify_note(
        self, note_id: str, expected: dict, *, open_url: str | None = None
    ) -> dict:
        """Re-verify one original note before any later delivery step.

        Deleted, expired, changed or unverifiable notes never pass; there is no
        paid-source fallback here.
        """
        checked_at = self._now().isoformat(timespec="seconds")
        if isinstance(expected, dict) and expected.get("object_type") == "comment":
            return {
                "ok": False,
                "status": "not_applicable",
                "reason": "comment_verification_unsupported",
                "source": self.driver_id,
                "checked_at": checked_at,
            }
        try:
            note_id = validate_note_id(note_id)
        except ValueError:
            return {
                "ok": False,
                "status": "unconfirmed",
                "reason": "invalid_note_id",
                "checked_at": checked_at,
            }
        base = {"note_id": note_id, "checked_at": checked_at, "source": self.driver_id}
        if callable(self.should_stop) and self.should_stop():
            return {**base, "ok": False, "status": "unconfirmed", "reason": "stopped"}
        if RiskGuard(self.context).walled():
            return {**base, "ok": False, "status": "unconfirmed", "reason": "risk_wall"}
        try:
            if self.env_guard.cooldown_remaining() > 0:
                return {
                    **base,
                    "ok": False,
                    "status": "unconfirmed",
                    "reason": "cooldown_active",
                }
        except GateError:
            return {
                **base,
                "ok": False,
                "status": "unconfirmed",
                "reason": "risk_state_abnormal",
            }
        try:
            self._ensure_browser_lease()
            self.preflight()
            # Re-verification reuses the current read budget instead of
            # starting a new collection batch clock.
            self._batch_started = True
            target_url = (
                safe_note_source_url(note_id, open_url)
                if isinstance(open_url, str) and open_url.strip()
                else canonical_note_url(note_id)
            )
            payload = self._open_url(
                target_url, kind="detail", expected_note_id=note_id
            )
            signal = _payload_human_signal(payload)
            if signal:
                raise BskHumanRequired(signal)
            fetched = self._read_detail(
                note_id, include_comments=False, comment_limit=0
            )
        except BskHumanRequired as error:
            self.env_guard.record_human_required(error.reason)
            return {
                **base,
                "ok": False,
                "status": "unconfirmed",
                "reason": "human_required:%s" % error.reason,
            }
        except BskNoteUnavailable as error:
            return {**base, "ok": False, "status": error.reason, "reason": error.reason}
        except BskBlocked as error:
            return {**base, "ok": False, "status": "unconfirmed", "reason": error.reason}
        except BskEnvironmentError as error:
            self.env_guard.record_environment_error(error.reason)
            return {**base, "ok": False, "status": "unconfirmed", "reason": error.reason}
        except BskConfigError as error:
            return {**base, "ok": False, "status": "unconfirmed", "reason": error.reason}
        note = fetched.get("note") or {}
        if not (note.get("title") or note.get("body")):
            return {**base, "ok": False, "status": "unconfirmed", "reason": "content_unparsed"}
        current = build_post_record(
            self.driver_id, note, observation_prefix="verify"
        )["fetch"]
        expected_text = expected.get("text") if isinstance(expected, dict) else None
        expected_extended = (
            expected.get("extended") if isinstance(expected, dict) else None
        )
        if not isinstance(expected_text, str) or not expected_text.strip():
            return {**base, "ok": False, "status": "unconfirmed", "reason": "expected_missing"}
        if current["text"] != expected_text:
            return {**base, "ok": False, "status": "changed", "reason": "content_changed"}
        if isinstance(expected_extended, dict):
            for key in ("title", "body"):
                expected_value = expected_extended.get(key)
                if isinstance(expected_value, str) and current["extended"].get(key) != expected_value:
                    return {
                        **base,
                        "ok": False,
                        "status": "changed",
                        "reason": "%s_changed" % key,
                    }
        expected_author = (
            expected.get("author_id") if isinstance(expected, dict) else None
        )
        if isinstance(expected_author, str) and expected_author.strip():
            current_author = note.get("author_id") or ""
            if not isinstance(current_author, str) or not current_author.strip():
                return {
                    **base,
                    "ok": False,
                    "status": "unconfirmed",
                    "reason": "author_unverified",
                }
            if current_author != expected_author:
                return {
                    **base,
                    "ok": False,
                    "status": "changed",
                    "reason": "author_changed",
                }
        expected_window = (
            expected.get("time_window_days") if isinstance(expected, dict) else None
        )
        current_published = current.get("published_at")
        if (
            isinstance(expected_window, int)
            and not isinstance(expected_window, bool)
            and expected_window > 0
        ):
            if not current_published:
                return {
                    **base,
                    "ok": False,
                    "status": "unconfirmed",
                    "reason": "published_at_unverified",
                }
            try:
                published_dt = datetime.fromisoformat(current_published)
            except ValueError:
                return {
                    **base,
                    "ok": False,
                    "status": "unconfirmed",
                    "reason": "published_at_unverified",
                }
            if published_dt.tzinfo is None:
                published_dt = published_dt.replace(tzinfo=self._now().tzinfo)
            if self._now() - published_dt > timedelta(days=int(expected_window)):
                return {
                    **base,
                    "ok": False,
                    "status": "expired",
                    "reason": "outside_time_window",
                }
        expected_published = (
            expected.get("published_at") if isinstance(expected, dict) else None
        )
        if isinstance(expected_published, str) and expected_published.strip():
            normalized_expected = (
                normalize_timestamp(expected_published) or expected_published.strip()
            )
            if current_published != normalized_expected:
                return {
                    **base,
                    "ok": False,
                    "status": "changed",
                    "reason": "published_at_changed",
                }
        self._record_success()
        return {**base, "ok": True, "status": "live", "reason": None}

    def close_session(self) -> dict:
        """Sessions are reused by scope; never close another batch's scope."""
        try:
            self._lease.release()
        finally:
            self._lease_acquired = False
        return {"closed": False}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close_session()
        return False


def verify_note_live(
    context,
    note_id: str,
    expected: dict,
    *,
    exec_fn=None,
    config=None,
    open_url: str | None = None,
) -> dict:
    try:
        cfg = config or BskConfig.from_workspace(context)
        driver = BskDriver(context, cfg, exec_fn=exec_fn)
    except BskConfigError as error:
        return {
            "ok": False,
            "status": "unconfirmed",
            "reason": error.reason,
            "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
    try:
        return driver.verify_note(note_id, expected, open_url=open_url)
    finally:
        driver.close_session()


def platform_name() -> str:
    return PLATFORM


def status(context) -> dict:
    return bsk_status(context)


def build_source(
    context,
    *,
    exec_fn=None,
    ocr_fn=None,
    should_stop=None,
    max_requests=None,
    max_searches=None,
    max_details=None,
    max_comments=None,
    query_cooldown_s=None,
    transport=None,
    max_retries=0,
    retry_backoff_s=0.0,
    refresh=False,
):
    del transport, max_retries, retry_backoff_s, refresh
    config = BskConfig.from_workspace(context)
    kwargs = {}
    if max_searches is not None:
        kwargs["max_searches"] = max_searches
    if max_details is not None:
        kwargs["max_details"] = max_details
    if max_comments is not None:
        kwargs["max_comments"] = max_comments
    if query_cooldown_s is not None:
        kwargs["query_cooldown_s"] = query_cooldown_s
    return BskDriver(
        context,
        config,
        exec_fn=exec_fn,
        ocr_fn=ocr_fn,
        should_stop=should_stop,
        max_requests=max_requests,
        **kwargs,
    )


def record_workspace_real_wall(context, code: str, *, now=None) -> dict:
    """Persist adaptive limit drop and 6h real-wall cooldown for one workspace."""
    try:
        return BskUsage(context).record_real_wall(code, now=now)
    except Exception:
        return {}


def clear_wall_cooldown(context) -> int:
    """Explicit human resume clears the real-wall cooldown only."""
    try:
        usage = BskUsage(context)
        if usage.snapshot().get("real_wall_cooldown_until") is None:
            return 0
        usage.clear_real_wall_cooldown()
        return 1
    except Exception:
        return 0


def real_wall_cooldown_remaining(context, now=None) -> int:
    try:
        return BskUsage(context).real_wall_cooldown_remaining(now)
    except Exception:
        return 0


def verify_source(
    context, source_id: str, expected: dict, *, exec_fn=None, open_url=None
) -> dict:
    return verify_note_live(
        context, source_id, expected, exec_fn=exec_fn, open_url=open_url
    )


def reconcile_startup(context) -> int:
    del context
    return 0
