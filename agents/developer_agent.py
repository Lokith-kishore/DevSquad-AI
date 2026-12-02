"""
DevSquad AI - Developer Agent
Generates application source code file by file.
Uses a two-step approach:
  1. Ask for a file list (small JSON response).
  2. Ask for each file's content one at a time.
This prevents the LLM from producing a single massive JSON that it can't reliably format.
"""
import json
import re
from pathlib import Path
from agents.base_agent import BaseAgent, AgentResponse
from database import models
from tools.file_manager import create_file
from config import Config

# Step 1: get the list of files to create
PLAN_SYSTEM = """You are a senior software developer. Given a project description, respond with ONLY a JSON object listing the application files to create in dependency order (database/models first, then routes/app, then templates/static):

{
  "files": [
    {"path": "database.py", "description": "SQLite connection and init_db() schema"},
    {"path": "models.py", "description": "Database CRUD helpers"},
    {"path": "app.py", "description": "Flask main application exposing `app`"},
    {"path": "templates/index.html", "description": "Main HTML page"}
  ],
  "dependencies": ["flask"],
  "run_command": "python app.py",
  "test_command": "pytest tests/"
}

Rules:
- paths are relative (no leading /)
- Order files so database/models come BEFORE app.py, and templates/static come last
- Do NOT include files under tests/ (the Testing Agent generates the test suite)
- Keep it to 4-7 cohesive files maximum
- Respond with ONLY the JSON, no explanation
"""

# Step 2: get content for a single file
FILE_SYSTEM = """You are a senior software developer writing production Python 3.12 / Flask 3.0+ code.

Respond with ONLY the raw file content — no JSON wrapper, no markdown fences, no explanation.
Just the actual code or text that belongs in the file.

Rules:
- Write complete, working code (no TODOs, no placeholders)
- Use SQLite with Python's built-in sqlite3 (no external DB needed)
- Use Flask 3.0+ compatible APIs ONLY:
  * NEVER use @app.before_first_request (removed in Flask 2.3/3.0)
  * NEVER use @bp.teardown_appcontext (Blueprint has no such decorator; use app.teardown_appcontext or bp.record_once)
  * Initialize the database with an init_db() function called at startup (and on import or inside create_app())
  * In app.py, always expose a module-level `app` Flask instance (`app = Flask(__name__)` or `app = create_app()`)
- Match exact function names, class names, table/column names, and route paths from the already-created files shown to you
- Include proper error handling and JSON responses for API endpoints
- Do NOT include API keys or secrets
"""


class DeveloperAgent(BaseAgent):
    name = "developer_agent"

    def run(self, project_id: str, context: dict) -> AgentResponse:
        self.log(project_id, "Starting code generation…")

        req_artifact    = models.get_artifact(project_id, "requirements.json")
        design_artifact = models.get_artifact(project_id, "design.json")
        project         = models.get_project(project_id)

        if not req_artifact or not design_artifact:
            return AgentResponse(self.name, -1, "failed",
                                 error="Requirements or design not found.")

        requirements = json.loads(req_artifact["content"])
        design       = json.loads(design_artifact["content"])
        debug_ctx    = context.get("debug_fixes", "")

        task_id = self._start_task(project_id, "code_generation", {
            "requirements_ref": "requirements.json",
            "design_ref":       "design.json",
            "debug_context":    bool(debug_ctx),
        })

        try:
            self.emit("agent_status", {
                "project_id": project_id,
                "status":  "running",
                "message": "Planning code structure…"
            })

            # ── Step 1: get file plan ─────────────────────────────
            plan_prompt = self._build_plan_prompt(project, requirements, design, debug_ctx)
            self.log(project_id, "Requesting file structure plan…")
            raw_plan = self.llm.chat(PLAN_SYSTEM, plan_prompt, temperature=0.1, max_tokens=1024)
            file_plan = self._extract_json(raw_plan)

            if not file_plan or not file_plan.get("files"):
                # Fallback: create a minimal Flask app structure
                file_plan = self._fallback_plan(project)

            files_to_create = [
                f for f in file_plan.get("files", [])
                if f.get("path", "").strip().lstrip("/")
                and not f.get("path", "").strip().lstrip("/").startswith("tests/")
            ]
            self.log(project_id, f"Plan: {len(files_to_create)} files to generate.")

            # ── Step 2: generate each file individually ───────────
            proj_dir = Config.WORKSPACE_DIR / project_id
            proj_dir.mkdir(parents=True, exist_ok=True)

            created_files    = []
            created_contents = {}
            failed_files     = []

            for i, file_def in enumerate(files_to_create):
                rel_path    = file_def.get("path", "").strip().lstrip("/")
                description = file_def.get("description", rel_path)
                if not rel_path:
                    continue

                self.emit("agent_status", {
                    "project_id": project_id,
                    "status":  "running",
                    "message": f"Generating {rel_path} ({i+1}/{len(files_to_create)})…"
                })
                self.log(project_id, f"Generating {rel_path}…")

                content = self._generate_file(
                    project, requirements, design,
                    rel_path, description,
                    created_files, created_contents
                )

                if not content:
                    failed_files.append(rel_path)
                    self.log(project_id, f"Skipped {rel_path} (empty response)", "warning")
                    continue

                result = create_file(f"{project_id}/{rel_path}", content)
                if result.get("success"):
                    created_files.append(rel_path)
                    created_contents[rel_path] = content
                    ext = Path(rel_path).suffix.lstrip(".") or "txt"
                    models.save_artifact(
                        project_id, self.name, f"code_{ext}",
                        rel_path, content, f"{project_id}/{rel_path}"
                    )
                else:
                    failed_files.append(rel_path)
                    self.log(project_id,
                             f"Failed to write {rel_path}: {result.get('error')}",
                             "warning")

            # Save dependencies / requirements.txt
            deps = file_plan.get("dependencies", ["flask"])
            if "pytest" not in deps:
                deps = list(deps) + ["pytest"]
            if deps:
                req_content = "\n".join(deps)
                create_file(f"{project_id}/requirements.txt", req_content)
                models.save_artifact(project_id, self.name, "requirements_txt",
                                     "requirements.txt", req_content)
                created_files.append("requirements.txt")

            self._finish_task(task_id, {
                "files_created":   created_files,
                "files_failed":    failed_files,
                "run_command":     file_plan.get("run_command", "python app.py"),
                "test_command":    file_plan.get("test_command", "pytest tests/"),
            })

            self.log(project_id,
                     f"Code generation complete. {len(created_files)} files created, "
                     f"{len(failed_files)} failed.")

            return AgentResponse(
                agent_name=self.name,
                task_id=task_id,
                status="completed",
                input_refs={"requirements": "requirements.json",
                            "design":       "design.json"},
                output_refs={"project_dir": str(proj_dir)},
                artifacts={
                    "files_created":    created_files,
                    "run_command":      file_plan.get("run_command", "python app.py"),
                    "test_command":     file_plan.get("test_command", "pytest tests/"),
                    "setup_instructions": file_plan.get("setup_instructions",
                                          ["pip install -r requirements.txt"]),
                },
                next_action="run_tests"
            )

        except Exception as exc:
            import traceback
            self.log(project_id, f"Code generation failed: {exc}", "error")
            self._fail_task(task_id, str(exc))
            return AgentResponse(self.name, task_id, "failed", error=str(exc))

    # ── Helpers ───────────────────────────────────────────────

    def _build_plan_prompt(self, project, requirements, design, debug_ctx):
        req_summary = [r.get("title", "") for r in
                       requirements.get("functional_requirements", [])[:6]]
        modules     = [m.get("name", "") for m in design.get("modules", [])[:6]]
        stack       = design.get("technology_stack", {})

        prompt = f"""Project: {project['name']}
Language: {project['language']}
Key features: {', '.join(req_summary)}
Modules: {', '.join(modules)}
Stack: backend={stack.get('backend','Flask')}, db={stack.get('database','SQLite')}, frontend={stack.get('frontend','HTML/CSS/JS')}"""

        if debug_ctx:
            prompt += f"\n\nDebug fixes required:\n{debug_ctx}"
        return prompt

    def _generate_file(self, project, requirements, design,
                       rel_path, description, already_created, created_contents=None):
        """Ask the LLM to write a single file and return its content."""
        req_summary = [r.get("title", "") for r in
                       requirements.get("functional_requirements", [])[:5]]
        api_eps     = [f"{e.get('method','')} {e.get('path','')}"
                       for e in design.get("api_endpoints", [])[:8]]
        db_tables   = [t.get("name","") for t in
                       design.get("database_schema",{}).get("tables",[])[:6]]

        existing_context = ""
        if created_contents:
            parts = []
            budget = 5500
            for path, code in created_contents.items():
                if not path.endswith(".py"):
                    continue
                snippet = code[:1800]
                if len(snippet) + sum(len(p) for p in parts) > budget:
                    break
                parts.append(f"### {path}\n{snippet}")
            if parts:
                existing_context = "\nAlready-created Python modules (match these exact imports, functions, and routes):\n" + "\n\n".join(parts)

        user_prompt = f"""Project: {project['name']}
File to write: {rel_path}
Purpose: {description}

Project context:
- Features: {', '.join(req_summary)}
- API endpoints: {', '.join(api_eps) or 'standard CRUD'}
- DB tables: {', '.join(db_tables) or 'as needed'}
- Files already created: {', '.join(already_created) or 'none yet'}
- Language/framework: {project['language']} + Flask 3.0+ + SQLite
{existing_context}

Write the complete content for {rel_path}.
Return ONLY the raw file content — no JSON, no markdown fences, no explanation.
"""
        try:
            content = self.llm.chat(FILE_SYSTEM, user_prompt, temperature=0.1, max_tokens=4096)
            content = re.sub(r"<think>[\s\S]*?</think>", "", content)
            # Strip any accidental markdown fences
            content = re.sub(r'^```[\w]*\n?', '', content.strip())
            content = re.sub(r'\n?```$', '', content.strip())
            return content.strip()
        except Exception as e:
            self.log(project["id"], f"File generation error for {rel_path}: {e}", "warning")
            return None

    def _extract_json(self, text: str) -> dict:
        """Robustly extract JSON from LLM response."""
        text = re.sub(r"<think>[\s\S]*?</think>", "", text)
        # Strip fences
        text = re.sub(r'```(?:json)?\s*', '', text)
        text = text.replace('```', '').strip()
        # Direct parse
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        # Find first {...}
        m = re.search(r'\{[\s\S]*\}', text)
        if m:
            try:
                return json.loads(m.group())
            except json.JSONDecodeError:
                pass
        return {}

    def _fallback_plan(self, project: dict) -> dict:
        """Minimal file plan when the LLM doesn't return valid JSON."""
        return {
            "files": [
                {"path": "database.py",           "description": "SQLite database setup and queries"},
                {"path": "app.py",                "description": "Flask main application with routes"},
                {"path": "templates/index.html",  "description": "Main HTML frontend"},
                {"path": "static/style.css",      "description": "Basic CSS styles"},
            ],
            "dependencies": ["flask", "pytest"],
            "run_command":  "python app.py",
            "test_command": "pytest tests/",
            "setup_instructions": ["pip install -r requirements.txt", "python app.py"]
        }
