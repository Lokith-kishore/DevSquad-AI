"""
DevSquad AI - Documentation Agent
Generates comprehensive project documentation after all tests pass.
"""
import json
from agents.base_agent import BaseAgent, AgentResponse
from database import models
from tools.file_manager import create_file
from config import Config

SYSTEM_PROMPT = """You are a technical documentation specialist.
Given a completed software project, generate comprehensive documentation.

You MUST respond with ONLY a valid JSON object:

{
  "readme": "Complete README.md content in Markdown",
  "api_documentation": "Complete API docs in Markdown",
  "installation_guide": "Step-by-step installation instructions in Markdown",
  "architecture_summary": "Architecture explanation in Markdown",
  "usage_examples": "Code and usage examples in Markdown",
  "changelog": "CHANGELOG.md content"
}

RULES:
- README must include: Overview, Features, Installation, Usage, API Reference, Architecture, License
- Include code examples and curl commands for APIs
- Document all major modules and their responsibilities
- Include troubleshooting section in README
- Write for a technical audience
"""


class DocumentationAgent(BaseAgent):
    name = "documentation_agent"

    def run(self, project_id: str, context: dict) -> AgentResponse:
        self.log(project_id, "Generating project documentation…")

        project = models.get_project(project_id)
        req_artifact = models.get_artifact(project_id, "requirements.json")
        design_artifact = models.get_artifact(project_id, "design.json")
        test_result = models.get_latest_test_result(project_id)
        all_artifacts = models.get_all_artifacts(project_id)

        task_id = self._start_task(project_id, "documentation", {
            "artifacts_count": len(all_artifacts)
        })

        requirements = json.loads(req_artifact["content"]) if req_artifact else {}
        design = json.loads(design_artifact["content"]) if design_artifact else {}

        # Build file list
        code_files = [a["artifact_name"] for a in all_artifacts
                      if a["artifact_type"].startswith("code_")]

        user_prompt = f"""
Project Name: {project['name']}
Language: {project['language']}
Description: {project['description']}

Requirements Overview:
{json.dumps(requirements.get('functional_requirements', [])[:5], indent=2)}

Architecture:
- Style: {design.get('architecture_style', 'N/A')}
- Stack: {json.dumps(design.get('technology_stack', {}), indent=2)}
- Modules: {json.dumps([m.get('name') for m in design.get('modules', [])], indent=2)}

API Endpoints: {len(design.get('api_endpoints', []))} defined
Generated Files: {', '.join(code_files[:10])}
Test Results: {test_result.get('passed', 0)} passed, {test_result.get('failed', 0)} failed

Generate complete documentation for this project.
"""

        try:
            self.log(project_id, "Generating documentation with Groq…")
            self.emit("agent_status", {
                "project_id": project_id,
                "status": "running",
                "message": "Writing documentation…"
            })

            raw = self.llm.chat(SYSTEM_PROMPT, user_prompt, temperature=0.3)
            docs = self.llm.parse_json(raw)

            if docs.get("parse_error"):
                docs = self._fallback_docs(project, requirements, design,
                                           test_result, code_files)

            proj_dir = Config.WORKSPACE_DIR / project_id

            # Write documentation files
            docs_map = {
                "README.md": docs.get("readme", ""),
                "docs/API.md": docs.get("api_documentation", ""),
                "docs/INSTALLATION.md": docs.get("installation_guide", ""),
                "docs/ARCHITECTURE.md": docs.get("architecture_summary", ""),
                "docs/USAGE.md": docs.get("usage_examples", ""),
                "CHANGELOG.md": docs.get("changelog", ""),
            }

            created_docs = []
            for rel_path, content in docs_map.items():
                if not content:
                    continue
                result = create_file(f"{project_id}/{rel_path}", content)
                if result.get("success"):
                    created_docs.append(rel_path)
                    # Save to artifacts
                    artifact_type = "readme" if "README" in rel_path else "documentation"
                    models.save_artifact(
                        project_id, self.name, artifact_type,
                        rel_path.split("/")[-1], content
                    )
                    self.log(project_id, f"Generated: {rel_path}")

            self._finish_task(task_id, {
                "docs_created": created_docs,
                "readme_generated": bool(docs.get("readme")),
            })

            self.log(project_id,
                     f"Documentation complete. {len(created_docs)} files generated.")

            return AgentResponse(
                agent_name=self.name,
                task_id=task_id,
                status="completed",
                artifacts={
                    "docs_created": created_docs,
                    "readme": docs.get("readme", ""),
                    "api_docs": docs.get("api_documentation", ""),
                },
                next_action="project_complete"
            )

        except Exception as exc:
            self._fail_task(task_id, str(exc))
            self.log(project_id, f"Documentation failed: {exc}", "error")
            return AgentResponse(self.name, task_id, "failed", error=str(exc))

    def _fallback_docs(self, project, requirements, design, test_result,
                       code_files) -> dict:
        name = project["name"]
        lang = project["language"]
        desc = project["description"]
        passed = test_result.get("passed", 0) if test_result else 0
        failed = test_result.get("failed", 0) if test_result else 0

        readme = f"""# {name}

{desc}

## Features

{chr(10).join(f"- {r.get('title', '')}" for r in requirements.get('functional_requirements', [])[:8])}

## Technology Stack

- Backend: {design.get('technology_stack', {}).get('backend', lang)}
- Frontend: {design.get('technology_stack', {}).get('frontend', 'HTML/CSS/JS')}
- Database: {design.get('technology_stack', {}).get('database', 'SQLite')}

## Installation

```bash
pip install -r requirements.txt
python app.py
```

## Project Structure

{chr(10).join(f"- `{f}`" for f in code_files[:10])}

## Testing

Tests: {passed} passed, {failed} failed.

```bash
pytest tests/ -v
```

## License

MIT License
"""
        return {
            "readme": readme,
            "api_documentation": f"# API Documentation\n\n## {name} API\n\nSee source code for endpoint details.",
            "installation_guide": f"# Installation\n\n```bash\npip install -r requirements.txt\npython app.py\n```",
            "architecture_summary": f"# Architecture\n\n{design.get('architecture_style', 'MVC')} architecture.",
            "usage_examples": f"# Usage\n\nRun `python app.py` to start the application.",
            "changelog": f"# Changelog\n\n## v1.0.0\n\n- Initial release of {name}"
        }
