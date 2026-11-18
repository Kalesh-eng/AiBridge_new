"""Guardrails: read-only SQL for the Data Team, patch rules for the Dev Team."""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Dict, List, Tuple

# ------------------------------------------------------------------- SQL
_FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|TRUNCATE|ALTER|CREATE|GRANT|REVOKE|COPY|MERGE|CALL|"
    r"EXEC|EXECUTE|VACUUM|ATTACH|DETACH|PRAGMA|INTO)\b",
    re.IGNORECASE,
)
_DANGEROUS_FUNCS = re.compile(
    r"\b(pg_sleep|pg_read_file|pg_read_binary_file|pg_ls_dir|pg_terminate_backend|"
    r"pg_cancel_backend|lo_import|lo_export|dblink\w*|xp_cmdshell|load_file|sleep|benchmark)\s*\(",
    re.IGNORECASE,
)


def _strip_literals_and_comments(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"'(?:''|[^'])*'", "''", sql)
    sql = re.sub(r'"(?:""|[^"])*"', '""', sql)
    return sql


def clean_sql(sql: str) -> str:
    sql = sql.strip()
    fence = re.match(r"^```(?:sql)?\s*(.*?)\s*```$", sql, re.DOTALL | re.IGNORECASE)
    if fence:
        sql = fence.group(1).strip()
    return sql.rstrip().rstrip(";").strip()


def check_select_sql(sql: str) -> Tuple[bool, str]:
    """Only a single read-only SELECT/WITH statement is allowed."""
    if not sql or not sql.strip():
        return False, "empty SQL"
    bare = _strip_literals_and_comments(clean_sql(sql)).strip()
    if ";" in bare:
        return False, "multiple statements are not allowed"
    if not re.match(r"^(SELECT|WITH)\b", bare, re.IGNORECASE):
        return False, "only SELECT / WITH queries are allowed"
    match = _FORBIDDEN.search(bare)
    if match:
        return False, f"forbidden keyword: {match.group(1).upper()}"
    match = _DANGEROUS_FUNCS.search(bare)
    if match:
        return False, f"forbidden function: {match.group(1)}"
    return True, "ok"


def ensure_limit(sql: str, limit: int) -> str:
    sql = clean_sql(sql)
    bare = _strip_literals_and_comments(sql)
    if re.search(r"\bLIMIT\s+\d+\s*$", bare, re.IGNORECASE) or re.search(
        r"\bFETCH\s+(FIRST|NEXT)\b", bare, re.IGNORECASE
    ):
        return sql
    return f"SELECT * FROM (\n{sql}\n) AS _agent_q LIMIT {int(limit)}"


# ----------------------------------------------------------------- patches
_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"(?i)(api[_-]?key|secret|password|token)\s*[=:]\s*['\"][^'\"]{12,}['\"]"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
_DESTRUCTIVE_SQL = re.compile(r"\b(DROP\s+(TABLE|SCHEMA|DATABASE)|TRUNCATE|DELETE\s+FROM)\b", re.IGNORECASE)
_BLOCKED_PATHS = re.compile(r"(^|/)(\.env[^/]*|\.git/|.*\.pem$|.*\.key$|alembic/versions/)", re.IGNORECASE)


def is_test_path(path: str) -> bool:
    name = PurePosixPath(path).name
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or "/tests/" in f"/{path}"
        or name == "conftest.py"
    )


def parse_diff_files(diff: str) -> List[str]:
    files = []
    for line in diff.splitlines():
        if line.startswith("+++ ") or line.startswith("--- "):
            path = line[4:].strip()
            if path == "/dev/null":
                continue
            if path.startswith(("a/", "b/")):
                path = path[2:]
            if path not in files:
                files.append(path)
    return files


def check_patch(diff: str, max_lines: int = 300, allow_test_edits: bool = False) -> List[Dict[str, str]]:
    """Return findings; any finding with level 'block' means the patch must not be applied."""
    findings: List[Dict[str, str]] = []

    def add(level: str, rule: str, detail: str) -> None:
        findings.append({"level": level, "rule": rule, "detail": detail})

    if not diff.strip():
        add("block", "empty", "patch has no changes")
        return findings

    files = parse_diff_files(diff)
    for path in files:
        if path.startswith("/") or ".." in PurePosixPath(path).parts:
            add("block", "path", f"{path} is outside the repository")
        if _BLOCKED_PATHS.search(path):
            add("block", "protected_file", f"{path} is protected (secrets, git internals or migrations)")
        if is_test_path(path) and not allow_test_edits:
            add("block", "test_edit", f"{path} is a test file; fix the code, not the test")

    added = [l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
    removed = [l[1:] for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")]

    if len(added) + len(removed) > max_lines:
        add("block", "size", f"{len(added) + len(removed)} changed lines (limit {max_lines})")
    if "GIT binary patch" in diff or "Binary files" in diff:
        add("block", "binary", "binary changes are not allowed")

    for line in added:
        for pattern in _SECRET_PATTERNS:
            if pattern.search(line):
                add("block", "secret", "patch appears to add a credential")
                break
        if _DESTRUCTIVE_SQL.search(line):
            add("block", "destructive_sql", f"adds destructive SQL: {line.strip()[:120]}")
        if re.search(r"""['"]warehouse\.""", line):
            add("warn", "hardcoded_schema", "hardcodes the 'warehouse.' schema; trace it from the connector")
        if re.search(r"\bexcept\s*:\s*pass\b|except\s+Exception\s*:\s*pass\b", line):
            add("warn", "swallowed_error", "silently swallows exceptions")
        if re.search(r"\beval\(|\bexec\(|os\.system\(|subprocess\..*shell\s*=\s*True", line):
            add("block", "unsafe_exec", f"adds dynamic code execution: {line.strip()[:120]}")

    removed_asserts = sum(1 for l in removed if re.match(r"\s*assert\b", l))
    added_asserts = sum(1 for l in added if re.match(r"\s*assert\b", l))
    if removed_asserts > added_asserts:
        add("block", "weakened_tests", f"removes {removed_asserts - added_asserts} assertion(s)")

    return findings
