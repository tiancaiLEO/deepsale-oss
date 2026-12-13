"""Offline privacy gate for the public DeepSale-OSS repository.

What this gate covers
---------------------
* Every Git-tracked file, plus every untracked-but-not-ignored file, so a
  candidate file is checked before anyone stages it.
* Both the relative path string and the file content.
* Personal drive paths and user directories, credential material, webhook
  endpoints, IM / spreadsheet identifiers, private-repository references and
  obvious personal data (email, mobile number, national ID shape).

Deliberate boundaries
---------------------
* Git decides what is ignored. ``.venv/``, ``.tmp/``, ``data/``, databases and
  logs are never read, while ``tests/`` and ``*.md`` documentation ARE scanned.
  There is no blanket exclusion for tests or docs.
* Symbolic links are never followed. A link resolving outside the repository
  is a finding.
* Binary files are reported, not pattern-matched. That limitation is surfaced
  in the returned report instead of being silently ignored.
* Matched values are never echoed. A content finding carries the rule id, path,
  line and a short SHA-256 of the match; a path finding masks the matched span,
  so a violation report cannot itself leak what it found.
* Detection is shape based. An arbitrary real name, or a secret with no
  recognisable shape, still needs human review.

Detector literals are assembled from fragments on purpose: this file must not
itself contain a credential-shaped literal. ``test_detector_source_has_no_
credential_literal`` enforces that.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SELF_PATH = "tests/test_no_secrets.py"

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


def _skip_allowed_email(match: re.Match[str], _text: str) -> bool:
    local = match.group(1).lower()
    domain = match.group(2).lower()
    if domain in _ALLOWED_EMAIL_DOMAINS:
        return True
    return local in {"git", "root"} and domain in {"github.com", "gitlab.com"}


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
        "assigned_secret",
        "key_or_token",
        re.compile(
            r"(?i)\b(?:api[_-]?key|apikey|secret[_-]?key|client[_-]?secret"
            r"|access[_-]?token|auth[_-]?token|refresh[_-]?token|token"
            r"|password|passwd|pwd|cookie|session[_-]?id)\b"
            r"\s*[:=]\s*(?P<q>['\"])(?P<v>[^'\"\s]{12,})(?P=q)"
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
            + r")[A-Za-z0-9]{12,}"
        ),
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


# --------------------------------------------------------------------------
# Scanning
# --------------------------------------------------------------------------


def _findings(
    rules: tuple[Rule, ...], rel_path: str, subject: str, line: int, path_mode: bool = False
) -> list[Violation]:
    found: list[Violation] = []
    for rule in rules:
        for match in rule.pattern.finditer(subject):
            skip = rule.skip
            if skip is not None and skip(match, subject):
                continue
            if path_mode:
                # The subject is the path, so the matched span is the leak.
                # Mask it and keep only the surrounding context plus a digest.
                where = subject[: match.start()] + "<redacted>" + subject[match.end() :]
                found.append(
                    Violation(rule.category, rule.rule_id, where, 0, _digest(match.group(0)))
                )
                continue
            row = line if line else subject.count("\n", 0, match.start()) + 1
            found.append(
                Violation(rule.category, rule.rule_id, rel_path, row, _digest(match.group(0)))
            )
    return found


def scan_path(rel_path: str) -> list[Violation]:
    """Check the path string itself. The matched span is masked in the report."""
    return _findings(_RULES, rel_path, rel_path, 0, path_mode=True)


def scan_text(rel_path: str, text: str) -> list[Violation]:
    """Check file content. Findings never carry the matched text."""
    return _findings(_RULES, rel_path, text, 0)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def iter_candidate_files(root: Path = REPO_ROOT) -> list[str]:
    """Tracked files plus untracked files that Git does not ignore."""
    proc = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if proc.returncode != 0:
        raise AssertionError(
            "git ls-files failed, so the privacy gate cannot decide what to scan: "
            + proc.stderr.decode("utf-8", "replace")[:200]
        )
    raw = proc.stdout.decode("utf-8", "surrogateescape")
    return sorted({part for part in raw.split("\0") if part})


def _within(root: Path, target: Path) -> bool:
    try:
        target.relative_to(root)
    except ValueError:
        return False
    return True


def scan_root(root: Path = REPO_ROOT) -> tuple[list[Violation], dict[str, object]]:
    violations: list[Violation] = []
    report: dict[str, object] = {
        "scanned": 0,
        "binary_skipped": [],
        "internal_symlinks": [],
        "external_links": [],
        "unreadable": [],
    }
    for rel_path in iter_candidate_files(root):
        violations.extend(scan_path(rel_path))
        target = root / rel_path
        if target.is_symlink():
            resolved = Path(os.path.realpath(target))
            if _within(root.resolve(), resolved):
                report["internal_symlinks"].append(rel_path)  # type: ignore[union-attr]
            else:
                report["external_links"].append(rel_path)  # type: ignore[union-attr]
                violations.append(
                    Violation("unsafe_path", "external_symlink", rel_path, 0, _digest(rel_path))
                )
            continue
        try:
            data = target.read_bytes()
        except OSError:
            report["unreadable"].append(rel_path)  # type: ignore[union-attr]
            continue
        if b"\0" in data:
            report["binary_skipped"].append(rel_path)  # type: ignore[union-attr]
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        violations.extend(scan_text(rel_path, text))
        report["scanned"] = int(report["scanned"]) + 1  # type: ignore[arg-type]
    return violations, report


def _ignore_decision(rel_path: str) -> tuple[bool, str]:
    """Return (ignored, deciding pattern). Negations count as not ignored."""
    proc = _git(REPO_ROOT, "check-ignore", "-v", "--no-index", "--", rel_path)
    if proc.returncode == 1:
        return False, ""
    if proc.returncode != 0:
        raise AssertionError(
            "git check-ignore failed for "
            + rel_path
            + ": "
            + proc.stderr.decode("utf-8", "replace")[:200]
        )
    line = proc.stdout.decode("utf-8", "replace").splitlines()[0]
    pattern = line.split("\t", 1)[0].split(":", 2)[2]
    return (not pattern.startswith("!")), pattern


# --------------------------------------------------------------------------
# Fictional markers. Assembled at run time so no marker exists in the repo.
# --------------------------------------------------------------------------


def _markers() -> list[tuple[str, str, str]]:
    user = _lit("syn", "thetic", "owner")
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
            _lit("api_", "key") + "=" + '"' + _lit("Z" * 24) + '"',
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
            "feishu_chat_id",
            _lit("oc", "_", "0123456789abcdef"),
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

_MIN_SCANNED_FILES = 10
_REQUIRED_ANCHORS = (
    "AGENTS.md",
    "README.md",
    "EXECUTION_PLAN.md",
    "PHASE1_TASKS.md",
    "phase1_design.md",
    "PROJECT_STATE.md",
    SELF_PATH,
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


def test_repository_has_no_privacy_findings() -> None:
    violations, report = scan_root()
    assert not violations, "\n".join(str(v) for v in violations)
    assert not report["external_links"], report["external_links"]
    assert not report["unreadable"], report["unreadable"]
    assert int(report["scanned"]) >= _MIN_SCANNED_FILES, report


def test_candidate_set_covers_tests_and_docs() -> None:
    files = iter_candidate_files()
    for anchor in _REQUIRED_ANCHORS:
        assert anchor in files, anchor
    assert sum(1 for f in files if f.startswith("tests/")) >= 5
    assert sum(1 for f in files if f.endswith(".md")) >= 6


def test_candidate_set_never_reads_ignored_directories() -> None:
    ignored_prefixes = (
        ".git/",
        ".tmp/",
        ".venv/",
        "node_modules/",
        ".pytest_cache/",
        "tests/__pycache__/",
    )
    files = iter_candidate_files()
    leaked = [f for f in files if f.startswith(ignored_prefixes)]
    assert not leaked, leaked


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


def test_detector_scans_paths_too() -> None:
    fake_path = _lit("C", ":", "\\", "Users", "\\", "syntheticowner", "\\", "notes.txt")
    found = scan_path(fake_path)
    assert any(finding.category == "personal_path" for finding in found)
    assert all(fake_path not in str(finding) for finding in found)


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
