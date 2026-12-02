"""
DevSquad AI - Debugging Agent
Analyzes failed tests, identifies root causes, and generates fixes.
Implements the debug-fix-retest feedback loop (max 3 cycles).
"""
import json
import re
from pathlib import Path
from agents.base_agent import BaseAgent, AgentResponse
from database import models
from tools.file_manager import read_file, edit_file
from config import Config

SYSTEM_PROMPT = """You are a senior software debugger and code repair specialist.
You receive failed pytest output and the current source/test files from the workspace.
Your job is to identify the exact root cause and produce surgical, complete corrected files.

You MUST respond with ONLY a valid JSON object:

{
  "root_cause_summary": "brief summary of what went wrong",
  "errors_identified": [
    {
      "file": "relative/path/to/file.py",
      "error_type": "SyntaxError|NameError|ImportError|AttributeError|LogicError|etc",
      "line_number": 42,
      "description": "what the error is",
      "fix_description": "how to fix it"
    }
  ],
  "fixes": [
    {
      "file": "relative/path/to/file.py",
      "description": "what was changed and why",
      "corrected_content": "COMPLETE corrected file content here"
    }
  ],
  "confidence": "high|medium|low",
  "escalate_to_user": false,
  "escalation_reason": ""
}

CRITICAL RULES:
- Provide COMPLETE file content in corrected_content (no diffs, no placeholders, no truncation)
- PRESERVE all existing application routes, models, database helpers, and business logic — NEVER replace the app with a minimal "Hello, World!" stub
- Flask 3.0+ compatibility:
  * NEVER use @app.before_first_request (removed in Flask 2.3/3.0). Call init_db() directly at module startup or inside create_app()
  * NEVER use @bp.teardown_appcontext on a Blueprint (does not exist; use app.teardown_appcontext or bp.record_once)
  * Ensure app.py exposes module-level `app` (and `create_app` if tests import it)
- Pytest compatibility:
  * NEVER use `httpx.Client(app=app)` — use Flask's `app.test_client()`
  * If a test file (`tests/test_app.py`, etc.) has wrong imports, broken client usage, or outdated expectations, include the fixed test file in `fixes`
- If the error is genuinely unresolvable automatically, set escalate_to_user to true
"""


class DebuggingAgent(BaseAgent):
    name = "debugging_agent"

    def run(self, project_id: str, context: dict) -> AgentResponse:
        self.log(project_id, "Starting debugging analysis…")

        project = models.get_project(project_id)
        cycle = project.get("debug_cycles", 0) + 1

        if cycle > Config.MAX_DEBUG_CYCLES:
            self.log(project_id,
                     f"Maximum debug cycles ({Config.MAX_DEBUG_CYCLES}) reached. "
                     "Escalating to user.", "warning")
            return AgentResponse(
                agent_name=self.name,
                task_id=-1,
                status="needs_approval",
                error=f"Maximum {Config.MAX_DEBUG_CYCLES} debug cycles exhausted. "
                      "Manual intervention required.",
                next_action="escalate_to_user"
            )

        # Get the latest test result
        test_result = models.get_latest_test_result(project_id)
        if not test_result:
            return AgentResponse(self.name, -1, "failed",
                                 error="No test results to debug.")

        task_id = self._start_task(project_id, "debugging", {
            "cycle": cycle,
            "failed_tests": test_result.get("failed", 0),
            "errors": test_result.get("errors", 0),
        })

        test_output = test_result.get("output", "") or ""
        # Collect actual current source + test files from disk
        source_artifacts = self._collect_source_artifacts(project_id, test_output)

        # Keep the end of pytest output where tracebacks and failure summaries live
        output_excerpt = test_output[-4500:] if len(test_output) > 4500 else test_output

        user_prompt = f"""
Project: {project['name']}
Debug Cycle: {cycle}/{Config.MAX_DEBUG_CYCLES}

Failed Test Output:
{output_excerpt}

Current Workspace Files (source & tests):
{source_artifacts}

Analyze the failures and provide complete corrected file contents in JSON.
"""

        try:
            self.log(project_id, f"Analyzing errors (cycle {cycle})…")
            self.emit("agent_status", {
                "project_id": project_id,
                "status": "running",
                "message": f"Debugging cycle {cycle}…"
            })

            raw = self.llm.chat(SYSTEM_PROMPT, user_prompt, temperature=0.1, max_tokens=8192)
            debug_plan = self.llm.parse_json(raw)

            if debug_plan.get("parse_error"):
                self._fail_task(task_id, "Failed to parse debug plan")
                return AgentResponse(self.name, task_id, "failed",
                                     error="Could not parse debugging response")

            # Check if agent wants to escalate
            if debug_plan.get("escalate_to_user"):
                reason = debug_plan.get("escalation_reason", "Unknown reason")
                self.log(project_id, f"Agent escalating: {reason}", "warning")
                self._fail_task(task_id, reason)
                return AgentResponse(
                    agent_name=self.name,
                    task_id=task_id,
                    status="needs_approval",
                    error=reason,
                    artifacts={"debug_plan": debug_plan},
                    next_action="escalate_to_user"
                )

            # Apply fixes
            fixes_applied = []

            for fix in debug_plan.get("fixes", []):
                file_path = (fix.get("file") or "").strip().lstrip("/")
                corrected_content = fix.get("corrected_content", "")
                if not file_path or not corrected_content:
                    continue

                # Strip accidental markdown fences inside corrected_content
                corrected_content = re.sub(r'^```[\w]*\n?', '', corrected_content.strip())
                corrected_content = re.sub(r'\n?```$', '', corrected_content.strip())

                full_rel_path = f"{project_id}/{file_path}"
                result = edit_file(full_rel_path, corrected_content)

                if result.get("success"):
                    fixes_applied.append({
                        "file": file_path,
                        "description": fix.get("description", "")
                    })
                    # Keep both original artifact type and debugged_code synced
                    if file_path.startswith("tests/"):
                        models.save_artifact(
                            project_id, self.name, "test_file",
                            file_path, corrected_content, full_rel_path
                        )
                    else:
                        ext = Path(file_path).suffix.lstrip(".") or "txt"
                        models.save_artifact(
                            project_id, self.name, f"code_{ext}",
                            file_path, corrected_content, full_rel_path
                        )
                    models.save_artifact(
                        project_id, self.name, "debugged_code",
                        file_path, corrected_content, full_rel_path
                    )
                    self.log(project_id, f"Applied fix to: {file_path}")
                else:
                    self.log(project_id,
                             f"Failed to apply fix to {file_path}: {result.get('error')}",
                             "warning")

            # Save debug report
            debug_report = {
                "cycle": cycle,
                "root_cause": debug_plan.get("root_cause_summary", ""),
                "errors_identified": debug_plan.get("errors_identified", []),
                "fixes_applied": fixes_applied,
                "confidence": debug_plan.get("confidence", "medium"),
            }

            models.save_artifact(
                project_id, self.name, "debug_report",
                f"debugging_report_cycle_{cycle}.json",
                json.dumps(debug_report, indent=2)
            )

            models.save_debug_entry(
                project_id, cycle,
                debug_plan.get("root_cause_summary", ""),
                json.dumps(fixes_applied),
                len(fixes_applied) > 0
            )

            models.increment_debug_cycle(project_id)

            self._finish_task(task_id, debug_report)

            self.log(project_id,
                     f"Debug cycle {cycle} complete. Applied {len(fixes_applied)} fix(es). "
                     f"Root cause: {debug_plan.get('root_cause_summary', '')[:120]}")

            return AgentResponse(
                agent_name=self.name,
                task_id=task_id,
                status="completed",
                artifacts={
                    "debug_report": debug_report,
                    "fixes_applied": fixes_applied,
                    "cycle": cycle,
                    "debug_fixes": "\n".join([
                        f"- Fixed {f['file']}: {f['description']}"
                        for f in fixes_applied
                    ])
                },
                next_action="rerun_tests"
            )

        except Exception as exc:
            self._fail_task(task_id, str(exc))
            self.log(project_id, f"Debugging failed: {exc}", "error")
            return AgentResponse(self.name, task_id, "failed", error=str(exc))

    def _collect_source_artifacts(self, project_id: str, test_output: str = "") -> str:
        """Collect current Python & test files from disk (prioritizing files in traceback)."""
        proj_dir = Config.WORKSPACE_DIR / project_id
        lines = []
        total_chars = 0
        budget = 14000

        if proj_dir.exists():
            py_files = [
                p for p in proj_dir.rglob("*.py")
                if "__pycache__" not in p.parts
                and ".pytest_cache" not in p.parts
            ]
            def _sort_key(p: Path):
                rel = str(p.relative_to(proj_dir)).replace("\\", "/")
                mentioned = 0 if (p.name in test_output or rel in test_output) else 1
                is_test = 1 if rel.startswith("tests/") else 0
                return (mentioned, is_test, rel)

            for fpath in sorted(py_files, key=_sort_key):
                rel = str(fpath.relative_to(proj_dir)).replace("\\", "/")
                try:
                    content = fpath.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                snippet = content[:3500]
                if total_chars + len(snippet) > budget and lines:
                    break
                total_chars += len(snippet)
                lines.append(f"\n### {rel}\n{snippet}")

        if lines:
            return "\n".join(lines)

        # Fallback to DB artifacts if workspace directory is empty
        all_artifacts = models.get_all_artifacts(project_id)
        for a in all_artifacts:
            if a["artifact_type"].startswith("code_") or a["artifact_type"] in ("debugged_code", "test_file"):
                content = a["content"]
                snippet = content[:2500]
                if total_chars + len(snippet) > budget and lines:
                    break
                total_chars += len(snippet)
                lines.append(f"\n### {a['artifact_name']}\n{snippet}")
        return "\n".join(lines) if lines else "No source files found."
