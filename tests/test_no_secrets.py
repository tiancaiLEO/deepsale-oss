"""Offline privacy gate for the public DeepSale-OSS repository.

What this gate covers
---------------------
* Every Git-tracked file, every untracked-but-not-ignored file, and the Git
  index content of every tracked file. A leak staged into the index is caught
  even if the working copy was reverted to a clean state.
* Both the relative path string and the file content.
* Personal drive paths and user directories, credential material including
  request headers and unquoted assignments, webhook endpoints, IM / spreadsheet
  identifiers, private-repository references and obvious personal data.
* A SQLite database is refused by extension or by file header, before any NUL
  byte can hide its content. UTF-16 text is decoded before that decision.
* Symlinked or reparse-point (Windows junction) path components are refused
  before the file is opened, not only on the leaf.

Deliberate boundaries
---------------------
* Git excludes ignored, untracked files. Tracked artifacts are always checked.
  Text scans cannot establish the contents of compressed or encrypted data.
* Matched values are never echoed. Every report line carries a masked path, the
  rule id, the line and a short SHA-256 of the match. A path with several
  sensitive spans is masked in all of them, and engine diagnostics contribute
  an exit code and a digest, never raw text.
* Staging itself is not exercised here: ``git add`` is outside this package's
  write boundary. Index coverage is proven by reading ``git show :<path>`` for
  every tracked path, and the reader is the same scanner used everywhere else.
* Detection is shape based. An arbitrary real name, or a secret with no
  recognisable shape or header, still needs human review.

Detector literals are assembled from fragments on purpose: this file must not
itself contain a credential-shaped literal.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import PurePosixPath, Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SELF_PATH = "tests/test_no_secrets.py"

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_SQLITE_HEADER = b"SQLite format 3\x00"

# --------------------------------------------------------------------------
# Literal assembly. Never write a credential-shaped literal verbatim.
# --------------------------------------------------------------------------


def _lit(*parts: str) -> str:
    return "".join(parts)


_PEM_HEADER = _lit("-" * 5, "BEGIN ", "PRIVATE", " KEY", "-" * 5)
_PEM_FOOTER = _lit("-" * 5, "END ", "PRIVATE", " KEY", "-" * 5)
_AWS_PREFIX = _lit("AK", "IA")
_SK_PREFIX = _lit("s", "k", "-")
_GH_PREFIX = _lit("gh", "p", "_")
_SLACK_TOKEN_PREFIX = _lit("xo", "xb", "-")
_JWT_HEAD = _lit("ey", "J")

_WEBHOOK_HOSTS = (
    _lit("hooks", ".", "slack", ".", "com"),
    _lit("open", ".", "feishu", ".", "cn", "/open-apis/bot"),
    _lit("qy", "api", ".", "weixin", ".", "qq", ".", "com", "/cgi-bin/webhook"),
    _lit("api", ".", "telegram", ".", "org", "/bot"),
    _lit("discord", ".", "com", "/api", "/webhooks"),
)
_FEISHU_ID_PREFIXES = (
    _lit("cl", "i", "_"),
    _lit("o", "u", "_"),
    _lit("o", "c", "_"),
    _lit("o", "n", "_"),
)
_TENCENT_DOC_HOST = _lit("docs", ".", "qq", ".", "com", "/")
_TENCENT_DOC_ALT_HOST = _lit("doc", ".", "weixin", ".", "qq", ".", "com", "/")

_PLACEHOLDER_USERS = frozenset(
    {
        "<user>",
        "<username>",
        "<name>",
        "user",
        "users",
        "username",
        "you",
        "yourname",
        "your-name",
        "me",
        "name",
        "public",
        "shared",
        "default",
        "example",
        "demo",
        "sample",
        "test",
        "app",
        "runner",
        "node",
        "sandbox",
        "container",
        "vscode",
        "www",
        "www-data",
        "%userprofile%",
        "$user",
        "${user}",
        "~",
    }
)

_PLACEHOLDER_VALUE_PREFIXES = (
    "changeme",
    "change-me",
    "example",
    "sample",
    "dummy",
    "fake",
    "placeholder",
    "redacted",
    "todo",
    "<",
    "${",
    "%s",
    "***",
    "xxx",
    "your_",
    "your-",
    "none",
    "null",
)

_ALLOWED_EMAIL_DOMAINS = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "example.invalid",
        "invalid",
        "test.com",
        "test.invalid",
        "localhost",
        "users.noreply.github.com",
    }
)


# --------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    rule_id: str
    category: str
    pattern: re.Pattern[str]
    skip: object = None


@dataclass(frozen=True)
class Violation:
    category: str
    rule_id: str
    rel_path: str
    line: int
    digest: str

    def __str__(self) -> str:
        where = f"{self.rel_path}:{self.line}" if self.line else self.rel_path
        return f"[{self.category}/{self.rule_id}] {where} match-sha256:{self.digest}"

    __repr__ = __str__


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogateescape")).hexdigest()[:12]


def _skip_placeholder_user(match: re.Match[str], _text: str) -> bool:
    return match.group(1).strip().lower() in _PLACEHOLDER_USERS


def _skip_known_user_dir(match: re.Match[str], _text: str) -> bool:
    tail = match.group(0).lower()
    return _lit("users", "\\") in tail or _lit("users", "/") in tail


def _skip_placeholder_secret(match: re.Match[str], _text: str) -> bool:
    return match.group("v").strip().lower().startswith(_PLACEHOLDER_VALUE_PREFIXES)


_NON_SECRET_SINK_TOKENS = frozenset(
    {"wecom_webhook", "wecom_app", "feishu_im", "feishu", "wecom"}
)


def _skip_call_or_subscript(match: re.Match[str], text: str) -> bool:
    if match.group("v").strip().lower() in _NON_SECRET_SINK_TOKENS:
        return True
    return _skip_placeholder_secret(match, text)


def _skip_allowed_email(match: re.Match[str], _text: str) -> bool:
    local = match.group(1).lower()
    domain = match.group(2).lower()
    if domain in _ALLOWED_EMAIL_DOMAINS:
        return True
    return local in {"git", "root"} and domain in {"github.com", "gitlab.com"}


# Secret-shaped key names, shared by quoted and unquoted assignment rules so the
# list exists once.
_SECRET_NAME_ALT = (
    r"(?:api[_-]?key|apikey|secret[_-]?key|client[_-]?secret|access[_-]?token"
    r"|auth[_-]?token|refresh[_-]?token|token|password|passwd|pwd|cookie"
    r"|session[_-]?id)"
)

# A leading \b would miss a provider-prefixed name such as TENCENT_SHEET_ID or
# SLACK_CHANNEL_ID: the preceding underscore is a word character, so there is no
# boundary there. These lookarounds still refuse a name embedded in a longer
# alphanumeric word, while allowing it after an underscore.
_NAME_LEAD = r"(?<![A-Za-z0-9])"
_NAME_TAIL = r"(?![A-Za-z0-9])"

_RULES: tuple[Rule, ...] = (
    Rule(
        "win_user_dir",
        "personal_path",
        re.compile(r"(?i)\b[a-z]:[\\/]+users[\\/]+([^\\/\s\"'<>|]+)"),
        _skip_placeholder_user,
    ),
    Rule(
        "posix_user_dir",
        "personal_path",
        re.compile(r"(?i)(?<![\w.-])(?:/home|/users)/([^/\s\"'`]+)"),
        _skip_placeholder_user,
    ),
    Rule(
        "absolute_drive_path",
        "personal_path",
        re.compile(r"(?<![A-Za-z0-9])[A-Z]:[\\/][^\s\"'<>|]+"),
        _skip_known_user_dir,
    ),
    Rule(
        "pem_private_block",
        "key_or_token",
        re.compile(re.escape(_PEM_HEADER)),
    ),
    Rule(
        "cloud_key_id",
        "key_or_token",
        re.compile(re.escape(_AWS_PREFIX) + r"[0-9A-Z]{16}(?![A-Za-z0-9])"),
    ),
    Rule(
        "vendor_token",
        "key_or_token",
        re.compile(
            r"(?<![A-Za-z0-9])("
            + re.escape(_SK_PREFIX)
            + r"[A-Za-z0-9_-]{20,}|"
            + re.escape(_GH_PREFIX)
            + r"[A-Za-z0-9]{20,}|"
            + re.escape(_SLACK_TOKEN_PREFIX)
            + r"[A-Za-z0-9-]{12,})"
        ),
    ),
    Rule(
        "jwt_blob",
        "key_or_token",
        re.compile(re.escape(_JWT_HEAD) + r"[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    ),
    Rule(
        "cookie_request_header",
        "key_or_token",
        re.compile(_NAME_LEAD + r"cookie\s*:\s*[^\r\n]{8,}", re.IGNORECASE),
    ),
    Rule(
        "authorization_header",
        "key_or_token",
        re.compile(_NAME_LEAD + r"authorization\s*:\s*(?:bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE),
    ),
    Rule(
        "assigned_secret",
        "key_or_token",
        re.compile(
            _NAME_LEAD
            + _SECRET_NAME_ALT
            + _NAME_TAIL
            + r"['\"]?\s*[:=]\s*(?P<q>['\"])(?P<v>[^'\"\s]{12,})(?P=q)",
            re.IGNORECASE,
        ),
        _skip_placeholder_secret,
    ),
    Rule(
        "unquoted_env_assignment",
        "key_or_token",
        re.compile(
            _NAME_LEAD
            + _SECRET_NAME_ALT
            + _NAME_TAIL
            + r"\s*[:=]\s*(?P<v>[A-Za-z0-9+/_.-]{12,})(?![A-Za-z0-9+/_.-])",
            re.IGNORECASE,
        ),
        _skip_placeholder_secret,
    ),
    Rule(
        "known_webhook_host",
        "webhook",
        re.compile(r"(?i)(?:" + "|".join(re.escape(h) for h in _WEBHOOK_HOSTS) + r")"),
    ),
    Rule(
        "webhook_key_query",
        "webhook",
        re.compile(r"(?i)[?&]key=[A-Za-z0-9_-]{16,}"),
    ),
    Rule(
        "feishu_object_id",
        "im_or_sheet_id",
        re.compile(
            r"(?<![A-Za-z0-9_])(?:"
            + "|".join(re.escape(p) for p in _FEISHU_ID_PREFIXES)
            + r")[A-Za-z0-9]{12,}(?![A-Za-z0-9])"
        ),
    ),
    Rule(
        "sink_env_secret_assignment",
        "key_or_token",
        re.compile(
            _NAME_LEAD
            + r"(?:DEEPSALE_)?(?:FEISHU_APP_SECRET|WECOM_SECRET|WECOM_WEBHOOK|FEISHU_WEBHOOK)"
            + _NAME_TAIL
            + r"['\"]?\s*[:=]\s*(?P<q>['\"]?)(?P<v>[^\s'\"#]{8,})(?P=q)",
        ),
        _skip_placeholder_secret,
    ),
    Rule(
        "sink_env_secret_call_or_subscript",
        "key_or_token",
        re.compile(
            r"['\"](?:DEEPSALE_)?(?:FEISHU_APP_SECRET|WECOM_SECRET|WECOM_WEBHOOK|FEISHU_WEBHOOK)['\"]"
            r"\s*(?:,\s*|\]\s*[:=]\s*)['\"](?P<v>[^'\"\s]{8,})['\"](?!\s*:)",
            re.IGNORECASE,
        ),
        _skip_call_or_subscript,
    ),
    Rule(
        "wecom_corp_id",
        "im_or_sheet_id",
        re.compile(r"(?<![A-Za-z0-9])ww[0-9a-f]{16,18}(?![A-Za-z0-9])"),
    ),
    Rule(
        "tencent_doc_url",
        "im_or_sheet_id",
        re.compile(
            r"(?i)"
            + re.escape(_TENCENT_DOC_HOST)
            + r"(?:sheet|smartsheet|doc)/[A-Za-z0-9]{10,}"
        ),
    ),
    Rule(
        "tencent_doc_alt_url",
        "im_or_sheet_id",
        re.compile(
            r"(?i)"
            + re.escape(_TENCENT_DOC_ALT_HOST)
            + r"[A-Za-z0-9/_-]{10,}"
        ),
    ),
    Rule(
        "spreadsheet_id_assignment",
        "im_or_sheet_id",
        re.compile(
            _NAME_LEAD
            + r"(?:(?:spread|smart)?sheet(?:[_-]?id)?|table[_-]?id"
            r"|book[_-]?id|doc[_-]?id|docid)"
            + _NAME_TAIL
            + r"['\"]?\s*[:=]\s*['\"]?(?P<v>[A-Za-z0-9_-]{10,})",
            re.IGNORECASE,
        ),
    ),
    Rule(
        "slack_id_assignment",
        "im_or_sheet_id",
        re.compile(
            _NAME_LEAD
            + r"(?:slack|channel|workspace|team|user|bot|app)[_-]?id"
            + _NAME_TAIL
            + r"['\"]?\s*[:=]\s*['\"]?(?P<v>[UWBCT][A-Z0-9]{6,})",
            re.IGNORECASE,
        ),
    ),
    Rule(
        "credential_in_url",
        "private_repo",
        re.compile(r"(?i)\bhttps?://[^\s/:@]+:[^\s/@]{6,}@"),
    ),
    Rule(
        "ssh_remote_url",
        "private_repo",
        re.compile(r"(?i)\b(?:git\+ssh|ssh)://[^\s/]+@"),
    ),
    Rule(
        "private_git_remote",
        "private_repo",
        re.compile(r"(?i)\bgit@[^\s:]+:[^\s]*(?:private|internal|corp)[^\s]*"),
    ),
    Rule(
        "email_address",
        "personal_data",
        re.compile(
            r"(?<![\w.+-])([A-Za-z0-9._%+-]+)"
            r"@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?![\w.-])"
        ),
        _skip_allowed_email,
    ),
    Rule(
        "mobile_number",
        "personal_data",
        re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    ),
    Rule(
        "national_id",
        "personal_data",
        re.compile(r"(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])"),
    ),
)

# Path-only rules. A database extension or a private config file name is a
# finding purely from the path, so it is refused even when the bytes look clean.
_PATH_RULES: tuple[Rule, ...] = (
    Rule(
        "sqlite_artifact_path",
        "artifact",
        re.compile(r"(?i)\.(?:db|sqlite|sqlite3)(?:-(?:wal|shm))?$"),
    ),
    Rule(
        "private_config_path",
        "artifact",
        re.compile(
            r"(?i)(?:^|/)(?:secrets\.env|\.env|global\.yaml|workspace\.yaml"
            r"|\.local-context\.md|id_rsa|id_ed25519|config\.local\.yaml)$"
            r"|\.(?:pem|key|p12|pfx)$"
        ),
    ),
)

_ALL_RULES = _RULES + _PATH_RULES


# --------------------------------------------------------------------------
# Path masking and scanning
# --------------------------------------------------------------------------


def _path_spans(rel_path: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for rule in _ALL_RULES:
        for match in rule.pattern.finditer(rel_path):
            skip = rule.skip
            if skip is not None and skip(match, rel_path):
                continue
            spans.append((match.start(), match.end()))
    return spans


def _mask_path(rel_path: str) -> str:
    """Mask every sensitive span in a path, so reports cannot echo it.

    Spans from different rules overlap (a user directory sits inside a full
    drive path), so they are merged first; otherwise a second replacement would
    be applied at stale offsets.
    """
    spans = sorted(_path_spans(rel_path))
    if not spans:
        return rel_path
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    masked = rel_path
    for start, end in reversed(merged):
        masked = masked[:start] + "<redacted>" + masked[end:]
    return masked


def scan_path(rel_path: str) -> list[Violation]:
    """Check a path string. Every finding reports the masked path only."""
    masked = _mask_path(rel_path)
    found: list[Violation] = []
    for rule in _ALL_RULES:
        for match in rule.pattern.finditer(rel_path):
            skip = rule.skip
            if skip is not None and skip(match, rel_path):
                continue
            found.append(
                Violation(rule.category, rule.rule_id, masked, 0, _digest(match.group(0)))
            )
    return found


def scan_text(rel_path: str, text: str) -> list[Violation]:
    """Check file content. Findings never carry the matched text."""
    masked = _mask_path(rel_path)
    found: list[Violation] = []
    for rule in _RULES:
        for match in rule.pattern.finditer(text):
            skip = rule.skip
            if skip is not None and skip(match, text):
                continue
            line = text.count("\n", 0, match.start()) + 1
            found.append(
                Violation(rule.category, rule.rule_id, masked, line, _digest(match.group(0)))
            )
    return found


def _scan_bytes(rel_path: str, data: bytes) -> tuple[list[Violation], bool]:
    """Scan raw bytes. Returns findings and whether the payload was text."""
    if data.startswith(_SQLITE_HEADER):
        # A database is refused outright: NUL bytes must never downgrade it to a
        # skipped binary, and its contents are not pattern-matched as text.
        return (
            [Violation("artifact", "sqlite_header", _mask_path(rel_path), 0, _digest(rel_path))],
            False,
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    found = scan_text(rel_path, text)
    # Mixed-language UTF-16 may contain very few zero bytes. Check both
    # byte orders without losing ordinary text containing an embedded NUL.
    if b"\0" in data:
        for encoding in ("utf-16-le", "utf-16-be"):
            found.extend(scan_text(rel_path, data.decode(encoding, "replace")))
    return found, True


# --------------------------------------------------------------------------
# Git access
# --------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def _git_error(what: str, proc: subprocess.CompletedProcess[bytes]) -> str:
    """Describe a Git failure without echoing stderr, which may hold a path."""
    digest = _digest(proc.stderr.decode("utf-8", "replace"))
    return f"{what} failed (exit {proc.returncode}, stderr-sha256:{digest})"


def iter_candidate_files(root: Path = REPO_ROOT) -> list[str]:
    """Tracked files plus untracked files that Git does not ignore."""
    proc = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if proc.returncode != 0:
        raise AssertionError(_git_error("git ls-files", proc))
    raw = proc.stdout.decode("utf-8", "surrogateescape")
    return sorted({part for part in raw.split("\0") if part})


def iter_index_files(root: Path = REPO_ROOT) -> list[str]:
    """Paths present in the Git index, including staged-only content."""
    proc = _git(root, "ls-files", "-z", "--cached")
    if proc.returncode != 0:
        raise AssertionError(_git_error("git ls-files --cached", proc))
    raw = proc.stdout.decode("utf-8", "surrogateescape")
    return sorted({part for part in raw.split("\0") if part})


def _index_bytes(root: Path, rel_path: str) -> bytes:
    proc = _git(root, "show", ":" + rel_path)
    if proc.returncode != 0:
        raise AssertionError(_git_error("git show :path", proc))
    return proc.stdout


# --------------------------------------------------------------------------
# Filesystem safety, checked before anything is read
# --------------------------------------------------------------------------


def _link_kind(root: Path, rel_path: str) -> str | None:
    """Return a link kind when this path or any parent is a link or junction."""
    parts = PurePosixPath(rel_path).parts
    if any(part in ("..", "") for part in parts):
        return "dotdot"
    current = root
    for part in parts:
        current = current / part
        try:
            info = os.lstat(current)
        except OSError:
            return None
        if stat.S_ISLNK(info.st_mode):
            return "symlink"
        if getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT:
            return "reparse"
    return None


def _escapes(root: Path, rel_path: str) -> bool:
    try:
        resolved = Path(os.path.realpath(root / rel_path))
    except OSError:
        return True
    try:
        resolved.relative_to(Path(os.path.realpath(root)))
    except ValueError:
        return True
    return False


def scan_root(root: Path = REPO_ROOT) -> tuple[list[Violation], dict[str, object]]:
    violations: list[Violation] = []
    report: dict[str, object] = {
        "scanned": 0,
        "binary_skipped": [],
        "index_verified": 0,
        "index_rescanned": 0,
        "index_errors": [],
        "link_skipped": [],
        "external_links": [],
        "unreadable": [],
    }
    tracked = set(iter_index_files(root))
    for rel_path in iter_candidate_files(root):
        violations.extend(scan_path(rel_path))

        link = _link_kind(root, rel_path)
        if link is not None:
            if link == "dotdot" or _escapes(root, rel_path):
                report["external_links"].append(_mask_path(rel_path))  # type: ignore[union-attr]
                violations.append(
                    Violation("unsafe_path", "external_link", _mask_path(rel_path), 0, _digest(link))
                )
            else:
                report["link_skipped"].append(_mask_path(rel_path))  # type: ignore[union-attr]
            continue

        data: bytes | None = None
        try:
            data = (root / rel_path).read_bytes()
        except FileNotFoundError:
            # A tracked deletion still needs its index blob checked.
            if rel_path not in tracked:
                report["unreadable"].append(_mask_path(rel_path))
        except OSError:
            report["unreadable"].append(_mask_path(rel_path))

        if data is not None:
            found, is_text = _scan_bytes(rel_path, data)
            violations.extend(found)
            if is_text:
                report["scanned"] = int(report["scanned"]) + 1  # type: ignore[arg-type]
            else:
                report["binary_skipped"].append(_mask_path(rel_path))  # type: ignore[union-attr]

        if rel_path in tracked:
            try:
                staged = _index_bytes(root, rel_path)
            except AssertionError:
                report["index_errors"].append(_mask_path(rel_path))  # type: ignore[union-attr]
                continue
            report["index_verified"] = int(report["index_verified"]) + 1  # type: ignore[arg-type]
            if staged != data:
                found, _ = _scan_bytes(rel_path + " [staged]", staged)
                violations.extend(found)
                report["index_rescanned"] = int(report["index_rescanned"]) + 1  # type: ignore[arg-type]

    return violations, report


def _ignore_decision(rel_path: str) -> tuple[bool, str]:
    """Return (ignored, deciding pattern). Negations count as not ignored."""
    proc = _git(REPO_ROOT, "check-ignore", "-v", "--no-index", "--", rel_path)
    if proc.returncode == 1:
        return False, ""
    if proc.returncode != 0:
        raise AssertionError(_git_error("git check-ignore", proc))
    line = proc.stdout.decode("utf-8", "replace").splitlines()[0]
    pattern = line.split("\t", 1)[0].split(":", 2)[2]
    return (not pattern.startswith("!")), pattern


# --------------------------------------------------------------------------
# Fictional markers. Assembled at run time so no marker exists in the repo.
# --------------------------------------------------------------------------


def _markers() -> list[tuple[str, str, str]]:
    user = _lit("syn", "thetic", "owner")
    quote = '"'
    return [
        (
            "personal_path",
            "windows_user_dir",
            _lit("C", ":", "\\", "Users", "\\", user, "\\", "notes.txt"),
        ),
        (
            "personal_path",
            "posix_home_dir",
            _lit("/", "home", "/", user, "/", "notes.txt"),
        ),
        (
            "key_or_token",
            "assigned_api_key",
            _lit("api_", "key") + "=" + quote + _lit("Z" * 24) + quote,
        ),
        (
            "key_or_token",
            "json_api_key",
            quote + _lit("api_", "key") + quote + ":" + quote + _lit("Y" * 24) + quote,
        ),
        (
            "key_or_token",
            "cookie_header",
            _lit("Coo", "kie") + ": " + _lit("sess", "=", "a1b2c3d4e5f6g7h8"),
        ),
        (
            "key_or_token",
            "authorization_header",
            _lit("Author", "ization") + ": " + _lit("Bear", "er", " ") + _lit("A" * 24),
        ),
        (
            "key_or_token",
            "unquoted_env_assignment",
            _lit("API_", "KEY") + "=" + _lit("Q" * 24),
        ),
        (
            "key_or_token",
            "private_key_block",
            _PEM_HEADER + "\n" + _lit("MIIB", "Q" * 16) + "\n" + _PEM_FOOTER,
        ),
        (
            "webhook",
            "chat_webhook",
            _lit("https", "://", _WEBHOOK_HOSTS[0], "/services/", "T1/B1/", "X" * 24),
        ),
        (
            "im_or_sheet_id",
            "spreadsheet_url",
            _lit("https", "://", _TENCENT_DOC_HOST, "sheet/", "A" * 20),
        ),
        (
            "im_or_sheet_id",
            "spreadsheet_id_assignment",
            _lit("sheet_", "id") + "=" + _lit("S" * 20),
        ),
        (
            "im_or_sheet_id",
            "provider_prefixed_sheet_env",
            _lit("TEN", "CENT_", "SHEET_", "ID")
            + "="
            + _lit("Ab3d", "E5gH", "7kL9", "mN2p", "Q4rS"),
        ),
        (
            "im_or_sheet_id",
            "smartsheet_env",
            _lit("TENCENT_", "SMARTSHEET_", "ID=") + "Z" * 16,
        ),
        (
            "key_or_token",
            "unquoted_yaml",
            _lit("api_", "key", ": ") + "Z" * 16,
        ),
        (
            "im_or_sheet_id",
            "provider_prefixed_slack_env",
            _lit("SL", "ACK_", "CHANNEL_", "ID") + "=" + _lit("C0", "1234", "ABCDE"),
        ),
        (
            "im_or_sheet_id",
            "slack_id_assignment",
            _lit("channel_", "id") + "=" + _lit("C0", "123", "ABCDE"),
        ),
        (
            "im_or_sheet_id",
            "feishu_chat_id",
            _lit("oc", "_", "0123456789abcdef"),
        ),
        (
            "im_or_sheet_id",
            "feishu_app_cli_id",
            _lit("cl", "i_", "a1B2c3D4e5F6g7H8"),
        ),
        (
            "im_or_sheet_id",
            "feishu_user_ou_id",
            _lit("o", "u_", "0123456789abcdef0123456789abcdef"),
        ),
        (
            "im_or_sheet_id",
            "feishu_union_on_id",
            _lit("o", "n_", "AbCdEf012345"),
        ),
        (
            "key_or_token",
            "deep_sale_feishu_app_secret_env",
            _lit("DEEPSALE_", "FEISHU_", "APP_", "SECRET", "=", "SyntheticSecretValue1234"),
        ),
        (
            "key_or_token",
            "deep_sale_wecom_secret_env",
            _lit("DEEPSALE_", "WECOM_", "SECRET", "=", "SyntheticWeComValue1234"),
        ),
        (
            "key_or_token",
            "deep_sale_wecom_webhook_env",
            _lit("DEEPSALE_", "WECOM_", "WEBHOOK", "=", "https", "://example.invalid/hook/abc"),
        ),
        (
            "key_or_token",
            "deep_sale_feishu_secret_setdefault_call",
            _lit(
                "os.environ.setdefault(",
                '"',
                "DEEPSALE_",
                "FEISHU_",
                "APP_",
                "SECRET",
                '"',
                ", ",
                '"',
                "SyntheticCallValue1234",
                '"',
                ")",
            ),
        ),
        (
            "key_or_token",
            "deep_sale_wecom_secret_subscript_assignment",
            _lit(
                'env["',
                "DEEPSALE_",
                "WECOM_",
                "SECRET",
                '"] = "',
                "SyntheticSubscriptValue1234",
                '"',
            ),
        ),
        (
            "key_or_token",
            "deep_sale_wecom_webhook_subscript_assignment",
            _lit(
                'env["',
                "DEEPSALE_",
                "WECOM_",
                "WEBHOOK",
                '"] = "',
                "https://example.invalid/hook/sub",
                '"',
            ),
        ),
        (
            "key_or_token",
            "lowercase_feishu_app_secret_call",
            _lit(
                "os.environ.setdefault(",
                '"',
                "feishu_",
                "app_",
                "secret",
                '"',
                ", ",
                '"',
                "SyntheticLowerFeishu1234",
                '"',
                ")",
            ),
        ),
        (
            "key_or_token",
            "lowercase_wecom_secret_subscript",
            _lit(
                'env["',
                "wecom_",
                "secret",
                '"] = "',
                "SyntheticLowerWecom1234",
                '"',
            ),
        ),
        (
            "webhook",
            "wecom_robot_webhook",
            _lit("https", "://", _WEBHOOK_HOSTS[2], "/send?key=", "A" * 24),
        ),
        (
            "private_repo",
            "credential_bearing_remote",
            _lit("https", "://", "bot", ":", "abcdef123456", "@", "git", ".", "internal", ".", "example", "/repo.git"),
        ),
        (
            "personal_data",
            "email",
            _lit("policy", ".", "owner") + "@" + _lit("contoso", ".", "example"),
        ),
        (
            "personal_data",
            "mobile",
            _lit("199", "0000", "0000"),
        ),
        (
            "personal_data",
            "national_id",
            _lit("1101", "01", "19900101", "0012"),
        ),
    ]


# --------------------------------------------------------------------------
# Gate
# --------------------------------------------------------------------------

_REQUIRED_ANCHORS = (
    ".gitignore",
    "AGENTS.md",
    "README.md",
    "EXECUTION_PLAN.md",
    "PHASE1_TASKS.md",
    "phase1_design.md",
    "PROJECT_STATE.md",
    SELF_PATH,
    "tests/test_sample_contract.py",
    "tests/test_migration_matrix.py",
    "tests/fixtures/inbox.json",
    "tests/fixtures/model_replies.json",
    "tests/expected/expectations.json",
    "tests/MIGRATION_MATRIX.md",
)

# Short IM id prefixes are deliberately absent: a two-letter prefix such as the
# Feishu chat prefix also occurs inside ordinary words, so asserting its absence
# would prove nothing. Every full identifier is still assembled at run time.
_SELF_FORBIDDEN_LITERALS = (
    _PEM_HEADER,
    _AWS_PREFIX,
    _SK_PREFIX,
    _GH_PREFIX,
    _SLACK_TOKEN_PREFIX,
    *_WEBHOOK_HOSTS,
    _TENCENT_DOC_HOST,
    _TENCENT_DOC_ALT_HOST,
)


@pytest.fixture(scope="module")
def repository_scan():
    return scan_root()


def test_repository_has_no_privacy_findings(repository_scan) -> None:
    violations, report = repository_scan
    assert not violations, "\n".join(str(v) for v in violations)
    assert not report["external_links"], report["external_links"]
    assert not report["unreadable"], report["unreadable"]
    assert not report["link_skipped"], report["link_skipped"]
    assert not report["index_errors"], report["index_errors"]


def test_index_content_is_covered(repository_scan) -> None:
    _, report = repository_scan
    # Every tracked path had its index blob read, so a staged leak cannot hide
    # behind a clean working copy.
    assert int(report["index_verified"]) == len(iter_index_files())


def test_candidate_set_covers_tests_and_docs() -> None:
    files = iter_candidate_files()
    assert not (set(_REQUIRED_ANCHORS) - set(files))


def test_candidate_set_never_reads_ignored_directories() -> None:
    ignored_prefixes = (
        ".git/",
        ".tmp/",
        ".venv/",
        "node_modules/",
        ".pytest_cache/",
        "tests/__pycache__/",
    )
    leaked = [f for f in iter_candidate_files() if f.startswith(ignored_prefixes)]
    assert not leaked, [_mask_path(f) for f in leaked]


def test_gitignore_exception_is_surgical() -> None:
    ignored, pattern = _ignore_decision(SELF_PATH)
    assert not ignored, pattern
    assert pattern == "!tests/test_no_secrets.py", pattern

    still_ignored = (
        ".env",
        "secrets.env",
        "service.key",
        "core/data/app.db",
        "run.log",
        ".tmp/scratch.py",
        ".venv/Scripts/python.exe",
        "node_modules/pkg/index.js",
        "tests/__pycache__/module.pyc",
        "exports/report.csv",
    )
    for rel_path in still_ignored:
        ignored, pattern = _ignore_decision(rel_path)
        assert ignored, (rel_path, pattern)

    not_ignored = (
        ".env.example",
        "AGENTS.md",
        "tests/fixtures/inbox.json",
        "tests/fixtures/model_replies.json",
        "tests/expected/expectations.json",
        "tests/MIGRATION_MATRIX.md",
    )
    for rel_path in not_ignored:
        ignored, pattern = _ignore_decision(rel_path)
        assert not ignored, (rel_path, pattern)


@pytest.mark.parametrize(
    ("category", "marker_id", "marker"),
    _markers(),
    ids=[f"{category}-{marker_id}" for category, marker_id, _ in _markers()],
)
def test_detector_flags_fictional_marker(category: str, marker_id: str, marker: str) -> None:
    found = scan_text("virtual/probe.txt", "prefix " + marker + " suffix")
    categories = {finding.category for finding in found}
    assert category in categories, (category, marker_id, [str(f) for f in found])


def test_path_findings_are_masked() -> None:
    single = _lit("C", ":", "\\", "Users", "\\", "syntheticowner", "\\", "notes.txt")
    found = scan_path(single)
    assert any(finding.category == "personal_path" for finding in found)
    assert all(single not in str(finding) for finding in found)

    # Two sensitive spans, including overlapping rules, must both be masked.
    double = (
        _lit("C", ":", "\\", "Users", "\\", "syntheticowner", "\\")
        + _lit("oc", "_", "0123456789abcdef")
        + ".txt"
    )
    found = scan_path(double)
    assert found
    rendered = "\n".join(str(finding) for finding in found)
    assert "syntheticowner" not in rendered
    assert _lit("oc", "_", "0123456789abcdef") not in rendered
    assert all("<redacted>" in finding.rel_path for finding in found)


def test_utf16_credential_is_not_hidden_by_nul_bytes() -> None:
    marker = _lit("Author", "ization") + ": " + _lit("Bear", "er", " ") + _lit("B" * 24)
    for payload in (
        ("汉" * 64 + marker).encode("utf-16-le"),
        ("汉" * 64 + marker).encode("utf-16-be"),
        b"\xff\xfe" + marker.encode("utf-16-le"),
        marker.encode("utf-16-le"),
        b"\xfe\xff" + marker.encode("utf-16-be"),
    ):
        assert b"\0" in payload or payload.startswith(b"\xff\xfe")
        found, is_text = _scan_bytes("virtual/probe.txt", payload)
        assert is_text is True
        assert any(finding.rule_id == "authorization_header" for finding in found), [
            str(f) for f in found
        ]
        assert marker not in "\n".join(str(finding) for finding in found)


def test_single_nul_does_not_hide_a_trailing_credential() -> None:
    marker = _lit("Author", "ization") + ": " + _lit("Bear", "er", " ") + _lit("D" * 24)
    payload = b"plain preamble text long enough to stay text-like. \x00" + marker.encode("utf-8")
    assert payload.count(b"\0") == 1
    found, is_text = _scan_bytes("virtual/probe.txt", payload)
    assert is_text is True
    assert any(finding.rule_id == "authorization_header" for finding in found), [
        str(f) for f in found
    ]
    assert marker not in "\n".join(str(finding) for finding in found)


def test_sqlite_artifact_is_refused_not_skipped() -> None:
    found = scan_path("tests/sample.db")
    assert any(finding.rule_id == "sqlite_artifact_path" for finding in found)

    header_only, is_text = _scan_bytes("tests/sample.txt", _SQLITE_HEADER + b"\0" * 64)
    assert is_text is False
    assert any(finding.rule_id == "sqlite_header" for finding in header_only)


def test_tracked_private_config_is_refused_by_path() -> None:
    for rel_path in ("secrets.env", "config/global.yaml", "keys/service.pem", "id_rsa"):
        found = scan_path(rel_path)
        assert any(finding.rule_id == "private_config_path" for finding in found), rel_path


def test_findings_never_repeat_the_matched_value() -> None:
    markers = _markers()
    text = "\n".join(marker for _, _, marker in markers)
    findings = scan_text("virtual/probe.txt", text)
    assert findings, "the probe text should trip the detector"
    rendered = "\n".join(str(finding) for finding in findings)
    for _, marker_id, marker in markers:
        assert marker not in rendered, marker_id
    assert all(re.fullmatch(r"[0-9a-f]{12}", finding.digest) for finding in findings)


def test_clean_sample_passes() -> None:
    clean = "\n".join(
        (
            "# Clean documentation sample",
            "The default workspace lives under the home directory.",
            "Read the key from the environment instead of storing it.",
            "Health endpoint: https://example.invalid/api/health",
            "Build the report into the repository exports directory.",
        )
    )
    assert scan_text("docs/clean.md", clean) == []


def test_detector_source_has_no_credential_literal() -> None:
    source = (REPO_ROOT / SELF_PATH).read_text(encoding="utf-8")
    for literal in _SELF_FORBIDDEN_LITERALS:
        assert literal not in source, literal
