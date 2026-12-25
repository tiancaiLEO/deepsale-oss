"""Machine red line: zero per-industry hardcoding in ``core/deepsale``.

Detector literals are assembled from fragments on purpose so this test file stays
clean and the scan proves the production core has no pack-specific branches,
identifiers, string literals or industry-exclusive vocabulary.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "core" / "deepsale"


def _lit(*parts: str) -> str:
    return "".join(parts)


_PACK_NAMES = tuple(
    _lit(*parts)
    for parts in (
        ("de", "sign"),
        ("tra", "vel"),
        ("ai", "video"),
        ("den", "tal"),
    )
)
_PACK_NAME_SET = frozenset(_PACK_NAMES)
_PACK_RULE_IDENTIFIERS = tuple(
    _lit(*parts)
    for parts in (
        ("de", "sign", "_rules"),
        ("tra", "vel", "_rules"),
        ("ai", "video", "_rules"),
        ("den", "tal", "_rules"),
        ("de", "sign", "-v0"),
        ("tra", "vel", "-v0"),
        ("ai", "video", "-v0"),
        ("den", "tal", "-v0"),
    )
)
_PACK_IDENT_RE = re.compile(
    r"(?i)^(?:" + "|".join(re.escape(name) for name in _PACK_NAMES) + r")"
    r"(?:_|-)?(?:rules?|pack|v0|profile|specific|only)$"
)
_PACK_BRANCH_RE = re.compile(
    r"(?i)(?:==|!=|\.startswith\(|\.endswith\(|\.split\(|startswith\(|endswith\()"
    r"\s*[fru]?['\"](" + "|".join(re.escape(name) for name in _PACK_NAMES) + r")(?:['\"]|[-_:])"
)
_PACK_COMPOSITE_RE = re.compile(
    "|".join(re.escape(term) for term in _PACK_RULE_IDENTIFIERS), re.IGNORECASE
)
_PACK_DELIMITED_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:"
    + "|".join(re.escape(name) for name in _PACK_NAMES)
    + r")[_:-][A-Za-z0-9_-]+"
)
_PACK_IMPORT_RE = re.compile(
    r"(?i)(?:^|[._])(?:"
    + "|".join(re.escape(name) for name in _PACK_NAMES)
    + r")[_:-][A-Za-z0-9_]+"
)
_INDUSTRY_TERMS = tuple(
    _lit(*parts)
    for parts in (
        ("包", "车"),
        ("地", "陪"),
        ("定", "制", "游"),
        ("跟", "团", "游"),
        ("包", "装", "设", "计"),
        ("品", "牌", "V", "I"),
        ("电", "商", "美", "工"),
        ("插", "画", "师"),
        ("实", "拍"),
        ("数", "字", "人"),
        ("漫", "剧"),
        ("换", "装"),
        ("商", "品", "图"),
        ("详", "情", "页"),
        ("白", "底", "图"),
        ("上", "身", "图"),
        ("商", "配"),
        ("种", "植", "牙"),
        ("正", "畸"),
        ("隐", "形", "矫", "正"),
        ("烤", "瓷", "牙"),
        ("口", "腔", "医", "院"),
        ("隐", "适", "美"),
        ("车", "衣"),
        ("贴", "膜"),
    )
)


def _identifier_violations(name: str) -> list[str]:
    found = []
    if name.casefold() in _PACK_NAME_SET:
        found.append("pack_identifier:%s" % name)
    elif _PACK_IDENT_RE.match(name):
        found.append("pack_identifier:%s" % name)
    if _PACK_COMPOSITE_RE.search(name) or _PACK_IMPORT_RE.search(name):
        found.append("pack_identifier:%s" % name)
    return found


def scan_source(rel_path: str, source: str) -> list[str]:
    violations: list[str] = []
    for term in _INDUSTRY_TERMS:
        if term in source:
            violations.append("%s:industry_term:%s" % (rel_path, term))
    for match in _PACK_COMPOSITE_RE.finditer(source):
        violations.append("%s:pack_rule_literal:%s" % (rel_path, match.group(0)))
    for match in _PACK_BRANCH_RE.finditer(source):
        violations.append("%s:pack_branch:%s" % (rel_path, match.group(1)))
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        return violations + ["%s:syntax_error:%s" % (rel_path, error.msg)]
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    def has_compare_ancestor(node: ast.AST) -> bool:
        current = parents.get(node)
        while current is not None:
            if isinstance(current, ast.Compare):
                return True
            current = parents.get(current)
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            if value.casefold() in _PACK_NAME_SET:
                violations.append("%s:pack_literal:%s" % (rel_path, value))
            for match in _PACK_COMPOSITE_RE.finditer(value):
                violations.append("%s:pack_rule_literal:%s" % (rel_path, match.group(0)))
            delimited = _PACK_DELIMITED_RE.search(value)
            if delimited:
                parent = parents.get(node)
                is_dict_key = isinstance(parent, ast.Dict) and any(
                    key is node for key in parent.keys
                )
                if is_dict_key or has_compare_ancestor(node):
                    violations.append(
                        "%s:pack_delimited_literal:%s" % (rel_path, delimited.group(0))
                    )
        elif isinstance(node, ast.Compare):
            for part in ast.walk(node):
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    for match in _PACK_DELIMITED_RE.finditer(part.value):
                        violations.append(
                            "%s:pack_compare_literal:%s" % (rel_path, match.group(0))
                        )
        elif isinstance(node, ast.Dict):
            for key in node.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    for match in _PACK_DELIMITED_RE.finditer(key.value):
                        violations.append(
                            "%s:pack_dict_key_literal:%s" % (rel_path, match.group(0))
                        )
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            import_names = []
            if isinstance(node, ast.Import):
                import_names.extend(alias.name for alias in node.names)
            else:
                if node.module:
                    import_names.append(node.module)
                for alias in node.names:
                    import_names.append(alias.name)
                    if alias.asname:
                        import_names.append(alias.asname)
            for name in import_names:
                if not name:
                    continue
                if _PACK_IMPORT_RE.search(name) or _PACK_COMPOSITE_RE.search(name):
                    violations.append("%s:pack_import:%s" % (rel_path, name))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            violations.extend("%s:%s" % (rel_path, item) for item in _identifier_violations(node.name))
        elif isinstance(node, ast.Name):
            violations.extend("%s:%s" % (rel_path, item) for item in _identifier_violations(node.id))
        elif isinstance(node, ast.Attribute):
            violations.extend("%s:%s" % (rel_path, item) for item in _identifier_violations(node.attr))
            if _PACK_IMPORT_RE.search(node.attr):
                violations.append("%s:pack_identifier:%s" % (rel_path, node.attr))
        elif isinstance(node, ast.arg):
            violations.extend("%s:%s" % (rel_path, item) for item in _identifier_violations(node.arg))
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                comment = token.string
                for term in _INDUSTRY_TERMS:
                    if term in comment:
                        violations.append("%s:comment_industry_term:%s" % (rel_path, term))
                for match in _PACK_COMPOSITE_RE.finditer(comment):
                    violations.append("%s:comment_pack_rule:%s" % (rel_path, match.group(0)))
                for match in _PACK_BRANCH_RE.finditer(comment):
                    violations.append("%s:comment_pack_branch:%s" % (rel_path, match.group(1)))
    except (tokenize.TokenError, IndentationError):
        pass
    return sorted(set(violations))


def scan_core(core_dir: Path = CORE_DIR) -> list[str]:
    violations: list[str] = []
    for path in sorted(core_dir.rglob("*.py")):
        if not path.is_file() or path.is_symlink():
            continue
        rel_path = path.relative_to(REPO_ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        violations.extend(scan_source(rel_path, source))
    return violations


def test_core_has_zero_pack_hardcoding() -> None:
    violations = scan_core()
    assert violations == [], "\n".join(violations)


def test_scanner_covers_all_core_python_files() -> None:
    files = list(CORE_DIR.rglob("*.py"))
    assert files
    assert any(path.name == "prompt_builder.py" for path in files)


def test_scanner_catches_injected_pack_branch(tmp_path) -> None:
    injected = "def route(pack):\n    if pack.name == \"" + _lit("ai", "video") + "\":\n        return 1\n"
    probe = tmp_path / "synthetic.py"
    probe.write_text(injected, encoding="utf-8")
    findings = scan_source(probe.name, probe.read_text(encoding="utf-8"))
    assert findings


def test_scanner_catches_injected_pack_rule_identifier() -> None:
    injected = "RULE = \"" + _lit("tra", "vel", "_rules") + "\"\n"
    findings = scan_source("synthetic.py", injected)
    assert findings


def test_scanner_catches_injected_industry_term(tmp_path) -> None:
    injected = "DEFAULT = \"" + _lit("包", "车") + "\"\n"
    probe = tmp_path / "synthetic_term.py"
    probe.write_text(injected, encoding="utf-8")
    findings = scan_source(probe.name, probe.read_text(encoding="utf-8"))
    assert findings


def test_scanner_allows_generic_design_word_in_comments() -> None:
    clean = '# architecture de' + 'sign note\ndef helper(value):\n    return value\n'
    assert scan_source("clean.py", clean) == []


@pytest.mark.parametrize(
    "injected",
    (
        _lit("va", "lue") + " = \"" + _lit("ai", "video", "_v1") + "\" == p.name\n",
        "p.name in {\"" + _lit("de", "sign", "_v2") + "\", \"" + _lit("tra", "vel", "_v2") + "\"}\n",
        "CONFIG = {\"" + _lit("den", "tal", "_clinic") + "\": 1}\n",
        "from deepsale.packs import " + _lit("ai", "video", "_helper") + "\n",
        "\"" + _lit("den", "tal", "_v1") + "\" in p.name\n",
    ),
)
def test_scanner_catches_delimited_pack_literals_and_imports(tmp_path, injected) -> None:
    probe = tmp_path / "synthetic_literal.py"
    probe.write_text(injected, encoding="utf-8")
    findings = scan_source(probe.name, probe.read_text(encoding="utf-8"))
    assert findings
