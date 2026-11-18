"""Dev Team — works for you (Kalesh), on the AIBridge codebase itself.

    Monitor ─► Test (pytest) ─► Dev (fix in a worktree, verify) ─► QA (rules + review) ─► YOU approve ─► commit to agent/fix-* branch

Hard rules:
  * nothing is ever pushed, merged, or written to your working copy or main
  * Dev may not edit tests (AGENT_DEV_ALLOW_TEST_EDITS=0 by default)
  * every commit needs your approval; Sales never sends anything
"""
from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import gitops, hooks, llm
from ..base import AgentError, BaseAgent, Done, Handoff, NeedApproval
from ..config import settings
from ..safety import check_patch, is_test_path, parse_diff_files
from ..store import store


def _paths():
    repo_dir = str(Path(settings.repo_dir).resolve())
    root = gitops.git_root(repo_dir)
    return repo_dir, root


# ------------------------------------------------------------------ Monitor
class Monitor(BaseAgent):
    skills = "Health, disk, git and backlog checks; daily brief"
    id = "monitor"
    name = "Monitor"
    role = "Ops Monitor"
    team = "dev"
    color = "#50E3C2"
    description = "Watches health, disk, git and the agent backlog; kicks off the daily dev cycle."
    timeout_s = 120

    async def _health(self) -> Dict[str, Any]:
        checks: Dict[str, Any] = {}
        issues: List[Dict[str, str]] = []

        try:
            await asyncio.to_thread(store.ping)
            checks["runtime_db"] = "ok"
        except Exception as exc:
            checks["runtime_db"] = f"down: {exc}"
            issues.append({"level": "critical", "detail": "agent runtime DB unreachable"})

        repo_dir, root = await asyncio.to_thread(_paths)
        usage = shutil.disk_usage(repo_dir)
        disk_pct = round(usage.used / usage.total * 100, 1)
        checks["disk_used_pct"] = disk_pct
        checks["disk_free_gb"] = round(usage.free / 1e9, 1)
        if disk_pct >= 90:
            issues.append({"level": "warn", "detail": f"disk {disk_pct}% full ({checks['disk_free_gb']} GB free)"})

        if root:
            git = await asyncio.to_thread(gitops.head_info, root)
            checks["git"] = git
            if git.get("dirty_files"):
                issues.append({"level": "info", "detail": f"{git['dirty_files']} uncommitted file(s)"})
        else:
            checks["git"] = None

        stats = await asyncio.to_thread(store.stats_since_hours, 24)
        checks["tasks_24h"] = stats
        if stats.get("failed", 0) >= 5:
            issues.append({"level": "warn", "detail": f"{stats['failed']} agent tasks failed in 24h"})
        pending = await asyncio.to_thread(store.list_approvals, "pending", 100)
        checks["pending_approvals"] = len(pending)
        if pending:
            issues.append({"level": "info", "detail": f"{len(pending)} approval(s) waiting for you"})
        checks["llm_usage"] = {k: v for k, v in llm.usage.items() if k != "by_agent"}

        level = "critical" if any(i["level"] == "critical" for i in issues) else (
            "warn" if any(i["level"] == "warn" for i in issues) else "ok")
        return {"overall": level, "checks": checks, "issues": issues}

    async def stage_start(self, ctx):
        kind = ctx.task["kind"]
        if kind == "instruction":
            text = str(ctx.payload.get("instruction") or "").lower()
            kind = "morning_brief" if "brief" in text else ("dev_cycle" if "test" in text else "health_check")
        await ctx.activity("Checking the database, disk, git and agent backlog…")
        health = await self._health()
        await ctx.say(f"Health: {health['overall']} — {len(health['issues'])} issue(s)")

        if kind == "dev_cycle" or ctx.payload.get("run_tests"):
            if health["overall"] == "critical":
                return Done(output=health, summary="critical issues; skipped test run")
            return Done(output=health, summary=f"health {health['overall']}; starting tests",
                        handoffs=[Handoff("test", "run_tests", {"auto_fix": True}, "Daily test run")])

        if kind == "morning_brief":
            brief = await ctx.llm(
                "You write a short morning brief for a solo founder. Plain text, under 120 words, "
                "most important item first. Use only the facts given.",
                json.dumps(health, default=str)[:6000], purpose="morning_brief",
            )
            health["brief"] = brief
            sender = hooks.get_hook("AGENT_WHATSAPP_SENDER")
            if sender and settings.owner_whatsapp:
                await hooks.call(sender, settings.owner_whatsapp, brief)
                health["delivery"] = "sent to owner on WhatsApp"
            return Done(output=health, summary="morning brief ready")

        return Done(output=health, summary=f"health {health['overall']}")


# --------------------------------------------------------------------- Test
class Tester(BaseAgent):
    skills = "Runs the test suite and files failures"
    id = "test"
    name = "Test"
    role = "Test Engineer"
    team = "dev"
    color = "#F8E71C"
    description = "Runs the pytest suite and files every failure for Dev."
    timeout_s = 900

    async def stage_start(self, ctx):
        p = ctx.payload
        if ctx.task["kind"] == "instruction":
            p.setdefault("auto_fix", True)
        repo_dir, _root = await asyncio.to_thread(_paths)
        cmd = list(settings.test_cmd)
        junit = Path(tempfile.mkdtemp(prefix="agentrt_")) / "junit.xml"
        if gitops.is_pytest(cmd):
            cmd += [f"--junitxml={junit}", "-o", "junit_family=xunit1"]
        if p.get("target"):
            cmd.append(str(p["target"]))

        await ctx.activity(f"Running tests{(' for ' + p['target']) if p.get('target') else ''}…")
        code, output = await asyncio.to_thread(gitops.run, cmd, repo_dir, settings.test_timeout_s)
        summary = await asyncio.to_thread(gitops.parse_junit, str(junit))
        shutil.rmtree(junit.parent, ignore_errors=True)

        failed = summary.pop("failed")
        result = {
            **summary,
            "exit_code": code,
            "passed": max(0, summary["tests"] - summary["failures"] - summary["errors"] - summary["skipped"]),
            "failed_tests": [{k: f[k] for k in ("nodeid", "kind", "message")} for f in failed],
            "output_tail": output[-3000:],
        }

        if code == 5:
            return Done(output=result, summary="no tests were collected")
        if code not in (0, 1) and not failed:
            raise AgentError(f"test run broke before reporting (exit {code}): {output[-600:]}")

        msg = f"{result['passed']} passed, {len(failed)} failed"
        await ctx.say(msg)

        handoffs = []
        if failed and p.get("auto_fix", True):
            for failure in failed[: settings.dev_max_fixes]:
                handoffs.append(Handoff("dev", "fix_failure", {"failure": failure},
                                        f"Fix {failure['nodeid']}"))
            if len(failed) > settings.dev_max_fixes:
                await ctx.say(f"Only the first {settings.dev_max_fixes} failures were sent to Dev")
        return Done(output=result, summary=msg, handoffs=handoffs)


# ---------------------------------------------------------------------- Dev
class Dev(BaseAgent):
    skills = "Fixes failing tests on a separate branch, with your approval"
    id = "dev"
    name = "Dev"
    role = "Developer"
    team = "dev"
    color = "#9013FE"
    description = "Fixes failing tests in an isolated worktree and proves the fix before review."
    timeout_s = 1200

    SYSTEM = """You are Dev, a careful senior Python engineer fixing a failing test in the AIBridge codebase.
Fix the CODE so the test passes. Never edit test files. Make the smallest correct change.
Do not hardcode schema/table names; do not swallow exceptions; do not weaken validation.
Reply with JSON only:
{"root_cause": "...", "explanation": "...", "confidence": 0-100,
 "edits": [{"file": "<repo-relative path>", "search": "<exact text copied from the file>", "replace": "<new text>"}]}
Each "search" must be copied exactly (including indentation) and appear exactly once in its file.
If you can't fix it safely, return "edits": [] and explain why."""

    async def stage_start(self, ctx):
        if ctx.task["kind"] == "instruction":
            return Done(summary="Asking Test to run the suite; I'll fix what fails",
                        handoffs=[Handoff("test", "run_tests", {"auto_fix": True}, "Run tests, then Dev fixes failures")])
        failure = ctx.payload.get("failure") or {}
        if not failure:
            raise AgentError("no failure to fix")
        repo_dir, root = await asyncio.to_thread(_paths)
        if not root:
            raise AgentError(f"{repo_dir} is not inside a git repository")

        await ctx.activity(f"Reading the code behind {failure.get('nodeid')}…")
        context = await asyncio.to_thread(self._gather_context, failure, repo_dir, root)
        if not context["files"]:
            raise AgentError("couldn't locate any repository files in the failure trace")

        branch = gitops.safe_branch_name(f"agent/fix-{ctx.task['id'][:8]}")
        worktree = str(Path(settings.worktree_dir) / branch.replace("/", "-"))
        test_rel = Path(repo_dir).relative_to(root).as_posix() if Path(repo_dir) != Path(root) else "."
        wt_test_dir = str(Path(worktree) / test_rel)

        await ctx.activity("Creating an isolated worktree…")
        await asyncio.to_thread(gitops.create_worktree, root, branch, worktree)
        await asyncio.to_thread(self._copy_local_files, repo_dir, root, worktree, test_rel)

        feedback = ""
        plan: Dict[str, Any] = {}
        verification: Dict[str, Any] = {}
        try:
            for attempt in (1, 2):
                await ctx.activity(f"Writing a fix (attempt {attempt})…")
                prompt = self._prompt(failure, context) + feedback
                plan = await ctx.llm(self.SYSTEM, prompt, purpose="fix", expect_json=True, max_tokens=3000)
                if not isinstance(plan, dict) or not plan.get("edits"):
                    reason = (plan or {}).get("explanation") if isinstance(plan, dict) else "no edits"
                    raise AgentError(f"Dev couldn't find a safe fix: {reason}")

                problem = await asyncio.to_thread(self._apply_edits, worktree, plan["edits"])
                if problem:
                    await asyncio.to_thread(gitops.reset_worktree, worktree)
                    feedback = f"\n\nYOUR PREVIOUS EDIT COULD NOT BE APPLIED: {problem}\nCopy search text exactly."
                    continue

                await ctx.activity("Re-running the failing test on the fix…")
                cmd = list(settings.test_cmd) + ([failure["nodeid"]] if failure.get("file") else [])
                code, out = await asyncio.to_thread(gitops.run, cmd, wt_test_dir, settings.test_timeout_s)
                verification = {"passed": code == 0, "exit_code": code, "output_tail": out[-2500:], "attempt": attempt}
                if code == 0:
                    break
                await asyncio.to_thread(gitops.reset_worktree, worktree)
                feedback = f"\n\nYOUR PREVIOUS FIX DID NOT MAKE THE TEST PASS. Test output:\n{out[-2500:]}"

            if not verification.get("passed"):
                raise AgentError("the fix didn't make the test pass after 2 attempts"
                                 + (f": {verification.get('output_tail', '')[-300:]}" if verification else ""))

            edited = sorted({str(e.get("file")).replace("\\", "/").lstrip("/") for e in plan["edits"]})
            diff = await asyncio.to_thread(gitops.worktree_diff, worktree, edited)
        except Exception:
            await asyncio.to_thread(gitops.remove_worktree, root, worktree, branch, True)
            raise

        await ctx.say(f"Fix verified for {failure['nodeid']} — sending to QA")
        return Done(
            output={"branch": branch, "root_cause": plan.get("root_cause"), "verified": True},
            summary="fix verified; sent to QA",
            handoffs=[Handoff("qa", "review_patch", {
                "failure": {k: failure.get(k) for k in ("nodeid", "message")},
                "diff": diff,
                "root_cause": plan.get("root_cause"),
                "explanation": plan.get("explanation"),
                "confidence": plan.get("confidence"),
                "branch": branch,
                "worktree": worktree,
                "files": edited,
                "verification": verification,
            }, f"Review fix for {failure['nodeid']}")],
        )

    # helpers (sync; run in threads)
    def _gather_context(self, failure: Dict[str, Any], repo_dir: str, root: str) -> Dict[str, Any]:
        refs = gitops.files_from_trace(failure.get("trace", ""), repo_dir, root)
        if failure.get("file"):
            test_path = Path(repo_dir, failure["file"]).resolve()
            try:
                rel = test_path.relative_to(Path(root).resolve()).as_posix()
                if (rel, 0) not in refs and test_path.is_file():
                    refs.append((rel, int(failure.get("line") or 0)))
            except ValueError:
                pass
        code_refs = [r for r in refs if not is_test_path(r[0])]
        test_refs = [r for r in refs if is_test_path(r[0])]
        chosen, seen = [], set()
        for rel, line in list(reversed(code_refs))[:3] + test_refs[:1]:
            if rel in seen:
                continue
            seen.add(rel)
            text, whole = gitops.read_window(Path(root, rel), line)
            chosen.append({"path": rel, "line": line, "text": text, "whole": whole,
                           "is_test": is_test_path(rel)})
        return {"files": chosen}

    def _prompt(self, failure: Dict[str, Any], context: Dict[str, Any]) -> str:
        parts = [f"FAILING TEST: {failure.get('nodeid')}\nMESSAGE: {failure.get('message')}\n",
                 f"TRACE:\n{(failure.get('trace') or '')[-4000:]}\n"]
        for f in context["files"]:
            label = "TEST FILE (read-only)" if f["is_test"] else "FILE"
            scope = "full file" if f["whole"] else f"excerpt around line {f['line']}"
            parts.append(f"\n=== {label}: {f['path']} ({scope}) ===\n{f['text']}")
        return "".join(parts)

    def _copy_local_files(self, repo_dir: str, root: str, worktree: str, test_rel: str) -> None:
        """Untracked local files the tests need (e.g. .env) — copied, never committed."""
        for name in settings.worktree_copy:
            for src_dir, dst_dir in ((repo_dir, Path(worktree, test_rel)), (root, Path(worktree))):
                src = Path(src_dir, name)
                dst = Path(dst_dir, name)
                if src.is_file() and not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)

    def _apply_edits(self, worktree: str, edits: List[Dict[str, Any]]) -> Optional[str]:
        base = Path(worktree).resolve()
        for edit in edits:
            rel = str(edit.get("file") or "").replace("\\", "/").lstrip("/")
            target = (base / rel).resolve()
            try:
                target.relative_to(base)
            except ValueError:
                return f"{rel} is outside the repository"
            if is_test_path(rel) and not settings.dev_allow_test_edits:
                return f"{rel} is a test file and may not be edited"
            if not target.is_file():
                return f"{rel} does not exist"
            text = target.read_text(encoding="utf-8")
            search = edit.get("search") or ""
            count = text.count(search) if search else 0
            if count != 1:
                return f"search text found {count} times in {rel} (must be exactly once)"
            target.write_text(text.replace(search, edit.get("replace") or "", 1), encoding="utf-8")
        return None


# ----------------------------------------------------------------------- QA
class QA(BaseAgent):
    skills = "Reviews fixes and your own uncommitted changes"
    id = "qa"
    name = "QA"
    role = "Code Reviewer"
    team = "dev"
    color = "#4A4A4A"
    description = "Applies AIBridge's code rules to every fix, then asks you to approve the commit."
    timeout_s = 300

    SYSTEM = """You are QA, reviewing a patch for the AIBridge ETL/BI platform before a human approves it.
Check: does it fix the root cause (not just the symptom)? Could it break idempotency, null handling,
SQL dialect support or other callers? Any hardcoded schema/table names, swallowed errors, security issues?
Reply with JSON only:
{"verdict": "approve" | "reject", "score": 0-100, "summary": "<two sentences>", "concerns": ["..."]}"""

    async def stage_start(self, ctx):
        p = ctx.payload
        if ctx.task["kind"] == "instruction":
            return await self._review_working_copy(ctx)
        diff = p.get("diff") or ""
        await ctx.activity("Applying code rules…")
        findings = check_patch(diff, settings.max_patch_lines, settings.dev_allow_test_edits)
        blocked = [f for f in findings if f["level"] == "block"]
        if blocked:
            await self._cleanup(p, delete_branch=True)
            await ctx.say(f"Blocked by rules: {blocked[0]['detail']}")
            return Done(output={"verdict": "blocked", "findings": findings}, summary="blocked by code rules")

        await ctx.activity("Reviewing the patch…")
        review = await ctx.llm(
            self.SYSTEM,
            f"FAILING TEST: {p.get('failure', {}).get('nodeid')}\nROOT CAUSE (Dev): {p.get('root_cause')}\n"
            f"EXPLANATION: {p.get('explanation')}\nVERIFIED: {p.get('verification', {}).get('passed')}\n"
            f"RULE WARNINGS: {json.dumps(findings)}\n\nDIFF:\n{diff[:12000]}",
            purpose="code_review", expect_json=True,
        )
        if not isinstance(review, dict):
            review = {"verdict": "reject", "score": 0, "summary": "review unreadable", "concerns": []}
        if str(review.get("verdict")).lower() != "approve":
            await self._cleanup(p, delete_branch=True)
            await ctx.say(f"QA rejected the fix: {review.get('summary')}")
            return Done(output={"verdict": "rejected", "review": review, "findings": findings},
                        summary="rejected by QA")

        return NeedApproval(
            title=f"Commit fix for {p.get('failure', {}).get('nodeid')} to branch {p['branch']}",
            summary=f"{review.get('summary')} (QA score {review.get('score')}, Dev confidence {p.get('confidence')})",
            details={
                "branch": p["branch"],
                "diff": diff,
                "root_cause": p.get("root_cause"),
                "explanation": p.get("explanation"),
                "verification": p.get("verification"),
                "qa_review": review,
                "rule_warnings": findings,
            },
            next_stage="commit",
            reject_stage="discard",
            risk="medium",
            output={"verdict": "awaiting_approval", "review": review, "findings": findings},
        )

    async def _review_working_copy(self, ctx):
        """Review your own uncommitted changes against AIBridge's code rules (report only)."""
        _repo, root = await asyncio.to_thread(_paths)
        if not root:
            raise AgentError("the backend isn't inside a git repository")
        await ctx.activity("Reading your uncommitted changes…")
        code, diff = await asyncio.to_thread(gitops.git, ["diff", "--no-color", "HEAD"], root, 60)
        if code != 0 or not diff.strip():
            return Done(output={"verdict": "nothing_to_review"}, summary="No uncommitted changes to review", final=True)
        findings = check_patch(diff, 100000, True)
        await ctx.activity("Reviewing the changes…")
        review = await ctx.llm(
            self.SYSTEM.replace("before a human approves it", "written by the founder"),
            f"RULE FINDINGS: {json.dumps(findings)}\n\nDIFF:\n{diff[:15000]}", purpose="code_review", expect_json=True)
        if not isinstance(review, dict):
            review = {"verdict": "unknown", "summary": str(review)[:500], "concerns": []}
        blocks = [f for f in findings if f["level"] == "block"]
        return Done(output={"verdict": review.get("verdict"), "review": review, "findings": findings,
                            "files": parse_diff_files(diff)},
                    summary=(f"Reviewed your changes: {review.get('summary', '')[:220]}"
                             + (f" ⚠ {len(blocks)} rule violation(s): {blocks[0]['detail']}" if blocks else "")),
                    final=True)

    async def stage_commit(self, ctx):
        p = ctx.payload
        await ctx.activity(f"Committing to {p['branch']}…")
        message = (f"agent: fix {p.get('failure', {}).get('nodeid')}\n\n{p.get('root_cause') or ''}\n\n"
                   f"Approved by {(p.get('_approval') or {}).get('by') or 'reviewer'} via AIBridge Mission Control")
        commit = await asyncio.to_thread(gitops.commit_files, p["worktree"], p.get("files") or [], message)
        await self._cleanup(p, delete_branch=False)
        out = {"verdict": "committed", "branch": p["branch"], "commit": commit,
               "next_step": f"Review and merge yourself: git diff main...{p['branch']}  then  git merge {p['branch']}"}
        await ctx.say(f"Committed {commit} on {p['branch']} — merge when you're ready")
        return Done(output=out, summary=f"committed {commit} on {p['branch']}")

    async def stage_discard(self, ctx):
        await self._cleanup(ctx.payload, delete_branch=True)
        return Done(output={"verdict": "discarded"}, summary="fix discarded")

    async def _cleanup(self, p: Dict[str, Any], delete_branch: bool) -> None:
        _repo, root = await asyncio.to_thread(_paths)
        if root and p.get("worktree"):
            await asyncio.to_thread(gitops.remove_worktree, root, p["worktree"], p.get("branch"), delete_branch)


# -------------------------------------------------------------------- Sales
class Sales(BaseAgent):
    skills = "Drafts outreach; never sends"
    id = "sales"
    name = "Sales"
    role = "Sales"
    team = "dev"
    color = "#D0021B"
    description = "Drafts outreach for prospects. Drafts only — you send them yourself."
    timeout_s = 180

    SYSTEM = """You are the Sales agent for AIBridge, an AI-powered ETL/BI platform
(automated migration, schema evolution, pipeline monitoring, natural-language analytics,
multilingual voice BI, human-in-the-loop AI agents).
Write honest, specific outreach. No invented customers, metrics or claims. Short and human.
Reply with JSON only:
{"subject": "...", "email": "<under 150 words>", "linkedin_note": "<under 280 characters>", "follow_up_in_days": 5}"""

    async def stage_start(self, ctx):
        p = ctx.payload
        if ctx.task["kind"] == "instruction" and not p.get("company"):
            fields = await ctx.llm(
                "Extract outreach details from the request. Reply with JSON only: "
                '{"company": "...", "contact_name": null, "contact_role": null, "context": "...", "tone": null}',
                str(p.get("instruction")), purpose="parse_request", expect_json=True)
            if isinstance(fields, dict):
                p.update({k: v for k, v in fields.items() if v})
        company = p.get("company")
        if not company:
            raise AgentError("company is required")
        await ctx.activity(f"Drafting outreach for {company}…")
        draft = await ctx.llm(self.SYSTEM, json.dumps({k: p.get(k) for k in (
            "company", "contact_name", "contact_role", "context", "product_focus", "tone")}),
            purpose="outreach", expect_json=True)
        if not isinstance(draft, dict):
            raise AgentError("draft was unreadable")
        return NeedApproval(
            title=f"Approve outreach draft for {company}",
            summary=draft.get("subject", ""),
            details={"company": company, "contact": p.get("contact_name"), **draft},
            next_stage="approved",
            reject_stage=None,
            risk="low",
            output={"draft": draft},
        )

    async def stage_approved(self, ctx):
        result = dict(ctx.task.get("result") or {})
        result["status"] = "approved — copy and send it yourself; Sales never sends automatically"
        return Done(output=result, summary="draft approved")


DEV_TEAM = [Monitor, Tester, Dev, QA, Sales]
