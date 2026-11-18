"""Small, synchronous git/subprocess helpers (call them via asyncio.to_thread).

Dev Team code changes always happen in a separate git worktree on an
agent/fix-* branch. Your own working copy and main branch are never touched.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

AGENT_GIT_NAME = "AIBridge Dev Agent"
AGENT_GIT_EMAIL = "dev-agent@aibridge.local"


def run(cmd: Sequence[str], cwd: str, timeout: int = 120, env: Optional[Dict[str, str]] = None) -> Tuple[int, str]:
    merged_env = {**os.environ, **(env or {})}
    try:
        proc = subprocess.run(
            list(cmd), cwd=cwd, capture_output=True, text=True, timeout=timeout,
            env=merged_env, encoding="utf-8", errors="replace",
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return 124, out + f"\n[timed out after {timeout}s]"
    except FileNotFoundError as exc:
        return 127, str(exc)


def git(args: Sequence[str], cwd: str, timeout: int = 60) -> Tuple[int, str]:
    return run(["git", *args], cwd=cwd, timeout=timeout)


def git_root(path: str) -> Optional[str]:
    code, out = git(["rev-parse", "--show-toplevel"], cwd=path)
    return str(Path(out.strip()).resolve()) if code == 0 and out.strip() else None


def head_info(root: str) -> Dict[str, Any]:
    code, out = git(["log", "-1", "--format=%h|%s|%cr|%ci"], cwd=root)
    info: Dict[str, Any] = {}
    if code == 0 and out.strip():
        parts = out.strip().split("|", 3)
        if len(parts) == 4:
            info.update(commit=parts[0], message=parts[1], age=parts[2], date=parts[3])
    code, out = git(["status", "--porcelain"], cwd=root)
    info["dirty_files"] = len([l for l in out.splitlines() if l.strip()]) if code == 0 else None
    code, out = git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=root)
    info["branch"] = out.strip() if code == 0 else None
    return info


# ------------------------------------------------------------- worktrees
def create_worktree(root: str, branch: str, path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    if Path(path).exists():
        remove_worktree(root, path, branch, delete_branch=True)
    code, out = git(["worktree", "add", "-b", branch, path, "HEAD"], cwd=root)
    if code != 0:
        raise RuntimeError(f"git worktree add failed: {out.strip()[:400]}")


def remove_worktree(root: str, path: str, branch: Optional[str] = None, delete_branch: bool = False) -> None:
    git(["worktree", "remove", "--force", path], cwd=root)
    if Path(path).exists():
        shutil.rmtree(path, ignore_errors=True)
    git(["worktree", "prune"], cwd=root)
    if delete_branch and branch:
        git(["branch", "-D", branch], cwd=root)


def worktree_diff(path: str, files: Sequence[str]) -> str:
    """Diff of exactly the files the agent edited (never build artefacts or copied .env)."""
    if not files:
        return ""
    code, out = git(["diff", "--no-color", "--", *files], cwd=path)
    return out if code == 0 else ""


def reset_worktree(path: str) -> None:
    git(["checkout", "--", "."], cwd=path)
    git(["clean", "-fd"], cwd=path)


def commit_files(path: str, files: Sequence[str], message: str) -> str:
    """Stage and commit only `files`; untracked local files (.env, caches) are never included."""
    if not files:
        raise RuntimeError("nothing to commit")
    code, out = git(["add", "--", *files], cwd=path)
    if code != 0:
        raise RuntimeError(f"git add failed: {out.strip()[:400]}")
    code, out = git(
        ["-c", f"user.name={AGENT_GIT_NAME}", "-c", f"user.email={AGENT_GIT_EMAIL}", "commit", "-m", message],
        cwd=path,
    )
    if code != 0:
        raise RuntimeError(f"git commit failed: {out.strip()[:400]}")
    code, out = git(["rev-parse", "--short", "HEAD"], cwd=path)
    return out.strip()


def safe_branch_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._/-]+", "-", text).strip("-/.")[:60]


# ------------------------------------------------------------------ pytest
def is_pytest(cmd: Sequence[str]) -> bool:
    return any("pytest" in part for part in cmd)


def parse_junit(path: str) -> Dict[str, Any]:
    summary = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "time": 0.0, "failed": []}
    if not Path(path).exists():
        return summary
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    for suite in suites:
        for key in ("tests", "failures", "errors", "skipped"):
            summary[key] += int(suite.get(key, 0) or 0)
        summary["time"] += float(suite.get("time", 0) or 0)
        for case in suite.iter("testcase"):
            problem = case.find("failure")
            kind = "failure"
            if problem is None:
                problem = case.find("error")
                kind = "error"
            if problem is None:
                continue
            file_attr = (case.get("file") or "").replace("\\", "/")
            classname = case.get("classname") or ""
            name = case.get("name") or ""
            nodeid = name
            if file_attr:
                module = file_attr[:-3].replace("/", ".") if file_attr.endswith(".py") else file_attr
                rest = classname[len(module):].strip(".") if classname.startswith(module) else ""
                nodeid = f"{file_attr}::{rest}::{name}" if rest else f"{file_attr}::{name}"
            elif classname:
                nodeid = f"{classname}::{name}"
            summary["failed"].append({
                "nodeid": nodeid,
                "file": file_attr or None,
                "line": case.get("line"),
                "kind": kind,
                "message": (problem.get("message") or "")[:500],
                "trace": (problem.text or "")[-6000:],
            })
    return summary


_TRACE_PATHS = [
    re.compile(r'File "([^"]+\.py)", line (\d+)'),
    re.compile(r"^([^\s:]+\.py):(\d+)", re.MULTILINE),
]
_SKIP_DIRS = ("site-packages", "dist-packages", "/venv/", "/.venv/", "/env/", "/node_modules/", "/lib/python")


def files_from_trace(trace: str, base_dir: str, root: str) -> List[Tuple[str, int]]:
    """Repo-relative (path, line) pairs mentioned in a traceback, innermost last."""
    found: List[Tuple[str, int]] = []
    root_path = Path(root).resolve()
    for pattern in _TRACE_PATHS:
        for match in pattern.finditer(trace):
            raw, line = match.group(1), int(match.group(2))
            if any(skip in raw.replace("\\", "/") for skip in _SKIP_DIRS):
                continue
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = Path(base_dir) / candidate
            try:
                resolved = candidate.resolve()
                rel = resolved.relative_to(root_path).as_posix()
            except (ValueError, OSError):
                continue
            if resolved.is_file() and (rel, line) not in found:
                found.append((rel, line))
    return found


def read_window(path: Path, line: Optional[int], max_chars: int = 15000, radius: int = 120) -> Tuple[str, bool]:
    """Return (text, is_whole_file). Large files are cut to a window around `line`."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if len(text) <= max_chars or not line:
        return text[: max_chars * 2], len(text) <= max_chars * 2
    lines = text.splitlines(keepends=True)
    start = max(0, line - radius)
    end = min(len(lines), line + radius)
    return "".join(lines[start:end]), False
