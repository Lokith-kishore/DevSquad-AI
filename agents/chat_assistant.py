"""
DevSquad AI - Project Chat Assistant & Test/Run Helpers
Supports slash commands and natural-language requests to modify project files,
re-run tests, auto-fix errors, and run/verify the generated application.
"""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import logging
from pathlib import Path
from typing import Callable

from config import Config
from database import models
from tools.code_executor import run_python
from tools.file_manager import edit_file, list_project_files, read_file

logger = logging.getLogger(__name__)

CHAT_SYSTEM_PROMPT = """You are DevSquad Assistant, an expert AI software engineer embedded in a project workspace.
The user wants to inspect errors, modify project files, run tests, or run the application.

You MUST respond with ONLY a valid JSON object:
{
  "reply": "Clear Markdown explanation of what you found or changed",
  "action": "none|rerun_tests|run_debug|run_app",
  "run_file": "optional relative .py path if action is run_app",
  "edits": [
    {
      "file": "relative/path/to/file.py",
      "description": "concise summary of the change",
      "content": "COMPLETE updated file content"
    }
  ]
}

RULES:
- When editing a file, ALWAYS provide the COMPLETE updated file content in `content` (never diffs or `...` placeholders)
- Preserve all existing routes, features, and logic unless the user explicitly asks to remove them
- Flask 3.0+ rules: NEVER use `@app.before_first_request` or `@bp.teardown_appcontext`; use `app.test_client()` in pytest (never `httpx.Client(app=...)`)
- Set `"action": "rerun_tests"` whenever you make code/test edits or the user asks to test/verify changes
- Set `"action": "run_app"` when the user asks to run or execute the app/script
- Set `"action": "run_debug"` when the user asks to automatically diagnose and fix test failures
- If the user is only asking a question or checking errors, leave `"edits": []` and `"action": "none"`
"""


def _is_within_project(project_id: str, rel_path: str) -> bool:
    if not project_id or "/" in project_id or "\\" in project_id or project_id in (".", ".."):
        return False
    workspace = Config.WORKSPACE_DIR.resolve()
    proj_dir = (workspace / project_id).resolve()
    target = (proj_dir / rel_path).resolve()
    return proj_dir.is_relative_to(workspace) and target.is_relative_to(proj_dir)


def _sync_artifact(project_id: str, agent_name: str, rel_path: str, content: str):
    full_rel = f"{project_id}/{rel_path}"
    if rel_path.startswith("tests/"):
        models.save_artifact(project_id, agent_name, "test_file", rel_path, content, full_rel)
    else:
        ext = Path(rel_path).suffix.lstrip(".") or "txt"
        models.save_artifact(project_id, agent_name, f"code_{ext}", rel_path, content, full_rel)


def rerun_project_tests(
    project_id: str,
    regenerate: bool = False,
    event_callback: Callable[[dict], None] = None,
) -> dict:
    """
    Re-run pytest for a project.
    Uses existing tests on disk by default (fast, zero LLM tokens).
    Generates tests via TestingAgent if `regenerate=True` or no test files exist.
    """
    from agents.testing_agent import TestingAgent

    project = models.get_project(project_id)
    if not project:
        return {"ok": False, "error": "Project not found"}

    proj_dir = Config.WORKSPACE_DIR / project_id
    test_dir = proj_dir / "tests"
    existing_tests = list(test_dir.glob("test_*.py")) if test_dir.exists() else []

    if regenerate or not existing_tests:
        if not Config.GROQ_API_KEY:
            return {"ok": False, "error": "GROQ_API_KEY not configured to generate tests."}
        agent = TestingAgent()
        if event_callback:
            agent.set_event_callback(event_callback)
        # Force cycle=1 generation when regenerate=True by clearing existing test_app if requested
        if regenerate and (test_dir / "test_app.py").exists():
            # Temporarily pass cycle=1 behavior by calling internal generation path:
            # easiest safe way: remove test_app.py before running TestingAgent
            (test_dir / "test_app.py").unlink(missing_ok=True)
        resp = agent.run(project_id, {})
        if not resp.success:
            return {"ok": False, "error": resp.error or "TestingAgent failed"}
        tr = resp.artifacts.get("test_result", {})
        all_passed = bool(resp.artifacts.get("all_passed", False))
        _update_status_after_test(project_id, all_passed)
        return {
            "ok": True,
            "regenerated": True,
            "all_passed": all_passed,
            "test_result": tr,
        }

    # Fast direct re-run of existing pytest files without consuming LLM tokens
    helper = TestingAgent.__new__(TestingAgent)
    helper._on_event = event_callback
    helper.log(project_id, "Re-running existing test suite…")
    result = helper._run_tests(project_id, proj_dir)

    latest = models.get_latest_test_result(project_id)
    cycle = (latest["cycle"] + 1) if latest else (project.get("debug_cycles", 0) + 1)
    total = result.get("total", 0)
    passed = result.get("passed", 0)
    failed = result.get("failed", 0)
    errors = result.get("errors", 0)
    output_text = result.get("output", result.get("error", ""))
    report_html = helper._html_report(result)

    models.save_test_result(project_id, cycle, total, passed, failed, errors, output_text, report_html)
    models.save_artifact(project_id, "testing_agent", "test_report", "test_report.html", report_html)

    all_passed = (passed > 0) and (failed == 0) and (errors == 0)
    _update_status_after_test(project_id, all_passed)
    helper.log(project_id, f"Re-run tests: {passed} passed, {failed} failed, {errors} errors.")

    return {
        "ok": True,
        "regenerated": False,
        "all_passed": all_passed,
        "test_result": {
            "cycle": cycle,
            "total": total,
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "output": output_text,
        },
    }


def _update_status_after_test(project_id: str, all_passed: bool):
    project = models.get_project(project_id)
    if not project:
        return
    if project["status"] == "awaiting_approval":
        return
    if all_passed:
        models.update_project_status(project_id, "completed", "completed")
    elif project["status"] in ("completed", "escalated", "failed"):
        models.update_project_status(project_id, "escalated", "escalated")


def autofix_and_retest(
    project_id: str,
    event_callback: Callable[[dict], None] = None,
) -> dict:
    """Run DebuggingAgent once on the latest failure, then re-run pytest."""
    from agents.debugging_agent import DebuggingAgent

    project = models.get_project(project_id)
    if not project:
        return {"ok": False, "error": "Project not found"}

    latest = models.get_latest_test_result(project_id)
    if not latest:
        rerun = rerun_project_tests(project_id, regenerate=False, event_callback=event_callback)
        if not rerun.get("ok"):
            return rerun
        latest = models.get_latest_test_result(project_id)

    if latest and latest.get("passed", 0) > 0 and latest.get("failed", 0) == 0 and latest.get("errors", 0) == 0:
        return {
            "ok": True,
            "already_passing": True,
            "all_passed": True,
            "fixes_applied": [],
            "test_result": latest,
        }

    if not Config.GROQ_API_KEY:
        return {"ok": False, "error": "GROQ_API_KEY not configured for auto-fix."}

    # Allow manual auto-fix even if initial automatic debug_cycles hit MAX_DEBUG_CYCLES
    # by resetting debug_cycles below MAX_DEBUG_CYCLES when triggered manually.
    if project.get("debug_cycles", 0) >= Config.MAX_DEBUG_CYCLES:
        from database.db import get_connection
        conn = get_connection()
        conn.execute(
            "UPDATE projects SET debug_cycles=? WHERE id=?",
            (max(0, Config.MAX_DEBUG_CYCLES - 1), project_id),
        )
        conn.commit()

    debugger = DebuggingAgent()
    if event_callback:
        debugger.set_event_callback(event_callback)
    dbg_resp = debugger.run(project_id, {})
    if not dbg_resp.success:
        return {
            "ok": False,
            "error": dbg_resp.error or "Debugging agent could not fix the error.",
            "debug_artifacts": dbg_resp.artifacts,
        }

    retest = rerun_project_tests(project_id, regenerate=False, event_callback=event_callback)
    return {
        "ok": True,
        "already_passing": False,
        "fixes_applied": dbg_resp.artifacts.get("fixes_applied", []),
        "debug_report": dbg_resp.artifacts.get("debug_report", {}),
        "all_passed": retest.get("all_passed", False),
        "test_result": retest.get("test_result", {}),
    }


def check_project_errors(project_id: str) -> dict:
    """Scan workspace files for syntax errors and inspect latest test & log errors."""
    proj_dir = Config.WORKSPACE_DIR / project_id
    syntax_errors = []

    if proj_dir.exists():
        for py_file in sorted(proj_dir.rglob("*.py")):
            if "__pycache__" in py_file.parts or ".pytest_cache" in py_file.parts:
                continue
            rel = str(py_file.relative_to(proj_dir)).replace("\\", "/")
            try:
                src = py_file.read_text(encoding="utf-8", errors="replace")
                ast.parse(src, filename=rel)
            except SyntaxError as exc:
                syntax_errors.append({
                    "file": rel,
                    "line": exc.lineno,
                    "message": exc.msg,
                })

    latest_test = models.get_latest_test_result(project_id)
    logs = models.get_agent_logs(project_id, limit=50)
    recent_errors = [
        {"agent": l["agent_name"], "level": l["level"], "message": l["message"]}
        for l in logs
        if l["level"] in ("error", "warning")
    ][-8:]

    lines = ["### 🔍 Project Error Check\n"]
    if syntax_errors:
        lines.append("**Syntax Errors:**")
        for se in syntax_errors:
            lines.append(f"- `{se['file']}` line {se['line']}: `{se['message']}`")
        lines.append("")
    else:
        lines.append("- **Syntax check:** No Python syntax errors found.")

    if latest_test:
        total = latest_test.get("total", 0)
        passed = latest_test.get("passed", 0)
        failed = latest_test.get("failed", 0)
        errors = latest_test.get("errors", 0)
        rate = round(passed / total * 100) if total else 0
        lines.append(
            f"- **Latest Test Run (cycle {latest_test.get('cycle', 1)}):** "
            f"`{passed}/{total}` passed ({rate}%), `{failed}` failed, `{errors}` errors."
        )
        if (failed > 0 or errors > 0 or passed == 0) and latest_test.get("output"):
            tail = latest_test["output"].strip()[-1200:]
            lines.append(f"\n**Latest Test Output:**\n```\n{tail}\n```")
    else:
        lines.append("- **Tests:** No test runs recorded yet. Use `/retest` to run tests.")

    if recent_errors:
        lines.append("\n**Recent Error / Warning Logs:**")
        for er in recent_errors[-5:]:
            lines.append(f"- `[{er['agent']}]` ({er['level']}): {er['message']}")

    return {
        "syntax_errors": syntax_errors,
        "test_result": latest_test,
        "recent_errors": recent_errors,
        "summary": "\n".join(lines),
    }


def run_project_smoke(project_id: str, target_file: str = None) -> dict:
    """
    Safely execute or smoke-test the project in a sandboxed subprocess.
    For Flask apps, imports `app` and hits GET routes with test_client()
    instead of blocking on `app.run()`.
    """
    proj_dir = (Config.WORKSPACE_DIR / project_id).resolve()
    if not proj_dir.exists():
        return {"success": False, "error": "Project workspace has no files yet."}

    entry = (target_file or "").strip().lstrip("/")
    if not entry:
        if (proj_dir / "app.py").exists():
            entry = "app.py"
        elif (proj_dir / "main.py").exists():
            entry = "main.py"
        else:
            py_files = [
                p for p in sorted(proj_dir.glob("*.py"))
                if p.name != "conftest.py"
            ]
            if not py_files:
                return {"success": False, "error": "No Python entry file found to run."}
            entry = py_files[0].name

    if not _is_within_project(project_id, entry):
        return {"success": False, "error": "Invalid file path."}

    entry_path = proj_dir / entry
    if not entry_path.exists():
        return {"success": False, "error": f"File '{entry}' not found."}

    try:
        src = entry_path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    is_flask_server = ("Flask(" in src or "create_app" in src) and "app.run" in src
    if entry == "app.py" and ("Flask(" in src or "create_app" in src):
        is_flask_server = True

    if not is_flask_server:
        res = run_python(project_id, entry)
        res["mode"] = "script"
        return res

    # Non-blocking Flask smoke check inside sandboxed subprocess
    module_name = entry_path.stem
    probe_code = (
        "import json\n"
        f"import {module_name} as mod\n"
        "app = getattr(mod, 'app', None)\n"
        "if app is None and hasattr(mod, 'create_app'):\n"
        "    app = mod.create_app()\n"
        "if app is None:\n"
        "    raise RuntimeError('No Flask `app` or `create_app()` found')\n"
        "results = []\n"
        "client = app.test_client()\n"
        "get_rules = [r.rule for r in app.url_map.iter_rules() if 'GET' in r.methods and '<' not in r.rule and not r.rule.startswith('/static')]\n"
        "for rule in get_rules[:5]:\n"
        "    resp = client.get(rule)\n"
        "    results.append({'route': rule, 'status': resp.status_code})\n"
        "print(json.dumps({'ok': True, 'routes': results}))\n"
    )
    safe_env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": tempfile.gettempdir(),
        "TMP": tempfile.gettempdir(),
        "HOME": str(proj_dir),
        "PYTHONPATH": str(proj_dir),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    try:
        r = subprocess.run(
            [sys.executable, "-c", probe_code],
            capture_output=True, text=True, timeout=15,
            cwd=str(proj_dir), env=safe_env,
        )
        return {
            "success": r.returncode == 0,
            "mode": "flask_smoke",
            "filename": entry,
            "stdout": r.stdout.strip(),
            "stderr": r.stderr.strip(),
            "exit_code": r.returncode,
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "mode": "flask_smoke", "filename": entry,
                "stdout": "", "stderr": "App smoke check timed out.", "exit_code": -1}


class ProjectChatAssistant:
    """Interactive chatbot for modifying, running, testing, and debugging a project."""

    HELP_TEXT = (
        "### 💬 DevSquad Assistant Commands\n"
        "- `/errors` — Check syntax errors, latest test failures, and error logs\n"
        "- `/retest` — Re-run the existing pytest suite (fast, no LLM tokens)\n"
        "- `/regenerate-tests` — Regenerate `tests/test_app.py` from current code and run\n"
        "- `/fix` — Run the Debugging Agent to fix current failures and re-run tests\n"
        "- `/run` or `/run <file.py>` — Run/smoke-test the app or script and show errors\n"
        "- `/files` — List all files in this project\n"
        "- `/read <path>` — View a file's contents\n\n"
        "You can also type **natural language requests**, e.g.:\n"
        "- *\"Add a GET /stats endpoint that returns total task count and re-test\"*\n"
        "- *\"Fix the AttributeError in app.py and run again\"*"
    )

    def handle_message(
        self,
        project_id: str,
        user_message: str,
        event_callback: Callable[[dict], None] = None,
    ) -> dict:
        project = models.get_project(project_id)
        if not project:
            return {"ok": False, "error": "Project not found"}

        msg = (user_message or "").strip()
        if not msg:
            return {"ok": False, "error": "Message cannot be empty"}

        models.add_chat_message(project_id, "user", msg)

        lower = msg.lower().strip()
        reply = ""
        metadata: dict = {}

        try:
            # ── 1. Fast built-in commands ─────────────────────────────────────
            if lower in ("/help", "help", "?"):
                reply = self.HELP_TEXT
                metadata = {"command": "help"}

            elif lower in ("/files", "list files", "show files"):
                files = list_project_files(project_id)
                if not files:
                    reply = "No files in this project workspace yet."
                else:
                    file_lines = "\n".join(f"- `{f['path']}` ({f['size']} bytes)" for f in files)
                    reply = f"### 📁 Project Files ({len(files)})\n{file_lines}"
                metadata = {"command": "files"}

            elif lower.startswith("/read "):
                target = msg[6:].strip()
                if not _is_within_project(project_id, target):
                    reply = f"❌ Invalid path: `{target}`"
                else:
                    res = read_file(f"{project_id}/{target}")
                    if res.get("success"):
                        reply = f"### 📄 `{target}`\n```\n{res['content'][:3500]}\n```"
                    else:
                        reply = f"❌ {res.get('error', 'Could not read file.')}"
                metadata = {"command": "read"}

            elif lower in ("/errors", "/check", "check errors", "show errors", "errors", "what are the errors"):
                err_info = check_project_errors(project_id)
                reply = err_info["summary"]
                metadata = {"command": "errors", "test_result": err_info.get("test_result")}

            elif lower in ("/retest", "/test", "/tests", "rerun tests", "re-run tests", "run tests", "rerun testing"):
                res = rerun_project_tests(project_id, regenerate=False, event_callback=event_callback)
                reply = self._format_test_reply("Re-run Tests", res)
                metadata = {"command": "retest", "test_result": res.get("test_result"), "all_passed": res.get("all_passed")}

            elif lower in ("/regenerate-tests", "/regen", "regenerate tests"):
                res = rerun_project_tests(project_id, regenerate=True, event_callback=event_callback)
                reply = self._format_test_reply("Regenerate & Run Tests", res)
                metadata = {"command": "regenerate_tests", "test_result": res.get("test_result"), "all_passed": res.get("all_passed")}

            elif lower in ("/fix", "/debug", "fix errors", "auto fix", "autofix"):
                res = autofix_and_retest(project_id, event_callback=event_callback)
                reply = self._format_autofix_reply(res)
                metadata = {
                    "command": "fix",
                    "fixes_applied": res.get("fixes_applied", []),
                    "test_result": res.get("test_result"),
                    "all_passed": res.get("all_passed"),
                }

            elif lower == "/run" or lower.startswith("/run ") or lower in ("run app", "run project", "run it", "start app"):
                target = msg[5:].strip() if lower.startswith("/run ") else None
                res = run_project_smoke(project_id, target)
                reply = self._format_run_reply(res)
                metadata = {"command": "run", "run_result": res}

            # ── 2. Natural-language AI assistant ──────────────────────────────
            else:
                ai_res = self._handle_with_llm(project_id, project, msg, event_callback)
                reply = ai_res["reply"]
                metadata = ai_res["metadata"]

        except Exception as exc:
            logger.exception("Chat assistant error")
            reply = f"❌ Error: {exc}"
            metadata = {"error": str(exc)}

        models.add_chat_message(project_id, "assistant", reply, metadata)
        return {"ok": True, "reply": reply, "metadata": metadata}

    def _handle_with_llm(
        self,
        project_id: str,
        project: dict,
        user_message: str,
        event_callback: Callable[[dict], None] = None,
    ) -> dict:
        if not Config.GROQ_API_KEY:
            return {
                "reply": "⚠️ `GROQ_API_KEY` is not configured. You can still use built-in commands like `/errors`, `/retest`, `/run`, and `/files`.",
                "metadata": {"error": "GROQ_API_KEY missing"},
            }

        from agents.llm_client import GeminiClient

        proj_dir = Config.WORKSPACE_DIR / project_id
        files_ctx = self._collect_workspace_context(proj_dir)
        latest_test = models.get_latest_test_result(project_id)
        test_ctx = "No test results yet."
        if latest_test:
            test_ctx = (
                f"Cycle {latest_test.get('cycle', 1)}: "
                f"{latest_test.get('passed', 0)}/{latest_test.get('total', 0)} passed, "
                f"{latest_test.get('failed', 0)} failed, {latest_test.get('errors', 0)} errors.\n"
                f"Output:\n{(latest_test.get('output') or '')[-2500:]}"
            )

        user_prompt = (
            f"Project: {project['name']} ({project['language']})\n"
            f"Description: {project['description']}\n\n"
            f"Latest Test Result:\n{test_ctx}\n\n"
            f"Current Workspace Files:\n{files_ctx}\n\n"
            f"User Request:\n{user_message}\n"
        )

        llm = GeminiClient()
        raw = llm.chat(CHAT_SYSTEM_PROMPT, user_prompt, temperature=0.15, max_tokens=8192)
        parsed = llm.parse_json(raw)

        if parsed.get("parse_error"):
            return {"reply": raw.strip(), "metadata": {"command": "chat"}}

        reply_parts = [parsed.get("reply", "Done.")]
        edited_files = []

        for edit in parsed.get("edits") or []:
            rel_path = (edit.get("file") or "").strip().lstrip("/")
            content = edit.get("content", "")
            if not rel_path or not content:
                continue
            if Path(rel_path).name in (".env", ".env.local") or not _is_within_project(project_id, rel_path):
                reply_parts.append(f"⚠️ Skipped unsafe path `{rel_path}`.")
                continue

            content = re.sub(r"^```[\w]*\n?", "", content.strip())
            content = re.sub(r"\n?```$", "", content.strip())
            res = edit_file(f"{project_id}/{rel_path}", content)
            if res.get("success"):
                _sync_artifact(project_id, "chat_assistant", rel_path, content)
                edited_files.append({"file": rel_path, "description": edit.get("description", "")})
                models.add_agent_log(project_id, "chat_assistant", f"Updated {rel_path}: {edit.get('description', '')}")

        if edited_files:
            reply_parts.append(
                "\n**Modified Files:**\n"
                + "\n".join(f"- `{e['file']}` — {e['description']}" for e in edited_files)
            )

        action = parsed.get("action", "none")
        metadata: dict = {"command": "chat", "edited_files": edited_files, "action": action}

        if edited_files or action == "rerun_tests":
            retest = rerun_project_tests(project_id, regenerate=False, event_callback=event_callback)
            reply_parts.append("\n" + self._format_test_reply("Test Run", retest))
            metadata["test_result"] = retest.get("test_result")
            metadata["all_passed"] = retest.get("all_passed")
        elif action == "run_debug":
            fix_res = autofix_and_retest(project_id, event_callback=event_callback)
            reply_parts.append("\n" + self._format_autofix_reply(fix_res))
            metadata["test_result"] = fix_res.get("test_result")
            metadata["all_passed"] = fix_res.get("all_passed")
        elif action == "run_app":
            run_res = run_project_smoke(project_id, parsed.get("run_file"))
            reply_parts.append("\n" + self._format_run_reply(run_res))
            metadata["run_result"] = run_res

        return {"reply": "\n".join(reply_parts), "metadata": metadata}

    def _collect_workspace_context(self, proj_dir: Path) -> str:
        if not proj_dir.exists():
            return "(empty workspace)"
        parts = []
        total = 0
        budget = 12000
        files = sorted(
            p for p in proj_dir.rglob("*")
            if p.is_file()
            and "__pycache__" not in p.parts
            and ".pytest_cache" not in p.parts
            and p.suffix in (".py", ".html", ".js", ".css", ".txt", ".json")
        )
        priority = {"app.py": 0, "routes.py": 1, "models.py": 2, "database.py": 3}
        files.sort(key=lambda p: (priority.get(p.name, 9), str(p)))

        for fpath in files:
            rel = str(fpath.relative_to(proj_dir)).replace("\\", "/")
            try:
                content = fpath.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            snippet = content[:3000]
            if total + len(snippet) > budget and parts:
                break
            total += len(snippet)
            parts.append(f"### {rel}\n{snippet}")
        return "\n\n".join(parts) if parts else "(no source files)"

    def _format_test_reply(self, title: str, res: dict) -> str:
        if not res.get("ok"):
            return f"❌ **{title} failed:** {res.get('error', 'Unknown error')}"
        tr = res.get("test_result") or {}
        total = tr.get("total", 0)
        passed = tr.get("passed", 0)
        failed = tr.get("failed", 0)
        errors = tr.get("errors", 0)
        rate = round(passed / total * 100) if total else 0
        icon = "✅" if res.get("all_passed") else "⚠️"
        msg = f"{icon} **{title}:** `{passed}/{total}` passed ({rate}%), `{failed}` failed, `{errors}` errors."
        if not res.get("all_passed") and tr.get("output"):
            msg += f"\n```\n{tr['output'].strip()[-1200:]}\n```"
        return msg

    def _format_autofix_reply(self, res: dict) -> str:
        if not res.get("ok"):
            return f"❌ **Auto-Fix failed:** {res.get('error', 'Unknown error')}"
        if res.get("already_passing"):
            return "✅ All tests are already passing! No fixes needed."
        fixes = res.get("fixes_applied") or []
        fix_lines = "\n".join(f"- `{f['file']}`: {f['description']}" for f in fixes) or "- (no file edits applied)"
        return (
            f"### 🛠️ Auto-Fix & Retest\n"
            f"**Fixes Applied:**\n{fix_lines}\n\n"
            + self._format_test_reply("Post-Fix Test Run", res)
        )

    def _format_run_reply(self, res: dict) -> str:
        if res.get("success"):
            if res.get("mode") == "flask_smoke":
                return (
                    f"✅ **App Smoke Run (`{res.get('filename')}`):** Imported cleanly and tested GET routes:\n"
                    f"```json\n{res.get('stdout', '')}\n```"
                )
            return (
                f"✅ **Executed `{res.get('filename')}` (exit 0):**\n"
                f"```\n{(res.get('stdout') or '(no output)')[:1500]}\n```"
            )
        err = res.get("stderr") or res.get("error") or res.get("stdout") or "Execution failed"
        return f"❌ **Run failed (`{res.get('filename', 'app')}`):**\n```\n{err[:1800]}\n```"
