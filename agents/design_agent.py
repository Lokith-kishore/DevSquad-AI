"""
DevSquad AI - Software Design Agent
Consumes approved requirements and generates architecture + DB schema + UML.
"""
import json
from agents.base_agent import BaseAgent, AgentResponse
from database import models

SYSTEM_PROMPT = """You are a senior software architect.
Given the software requirements, produce a complete system design.

You MUST respond with ONLY a valid JSON object:

{
  "architecture_style": "MVC|microservices|layered|event-driven",
  "technology_stack": {
    "frontend": "string",
    "backend": "string",
    "database": "string",
    "auth": "string",
    "deployment": "string"
  },
  "modules": [
    {
      "name": "string",
      "responsibility": "string",
      "files": ["string"],
      "dependencies": ["string"]
    }
  ],
  "database_schema": {
    "tables": [
      {
        "name": "string",
        "columns": [
          {"name": "string", "type": "string", "constraints": "string"}
        ],
        "relationships": ["string"]
      }
    ]
  },
  "api_endpoints": [
    {
      "method": "GET|POST|PUT|DELETE",
      "path": "string",
      "description": "string",
      "request_body": "string",
      "response": "string"
    }
  ],
  "architecture_diagram_mermaid": "graph TD\\n...",
  "database_diagram_mermaid": "erDiagram\\n...",
  "sequence_diagram_mermaid": "sequenceDiagram\\n...",
  "file_structure": ["string"],
  "implementation_notes": ["string"]
}"""


class DesignAgent(BaseAgent):
    name = "design_agent"

    def run(self, project_id: str, context: dict) -> AgentResponse:
        self.log(project_id, "Starting software design phase…")

        # Load requirements from shared context
        req_artifact = models.get_artifact(project_id, "requirements.json")
        if not req_artifact:
            return AgentResponse(self.name, -1, "failed",
                                 error="Requirements not found. Run requirements agent first.")

        requirements = json.loads(req_artifact["content"])
        project = models.get_project(project_id)

        task_id = self._start_task(project_id, "software_design", {
            "requirements_ref": "requirements.json"
        })

        user_prompt = f"""
Project: {project['name']}
Language Preference: {project['language']}

Requirements Summary:
{json.dumps(requirements, indent=2)[:4000]}

Design a complete software architecture for this project.
"""

        try:
            self.log(project_id, "Generating system architecture with Groq…")
            self.emit("agent_status", {
                "project_id": project_id,
                "status": "running",
                "message": "Designing architecture…"
            })

            raw = self.llm.chat(SYSTEM_PROMPT, user_prompt, temperature=0.2)
            design = self.llm.parse_json(raw)

            if design.get("parse_error"):
                design = self._fallback_design(project, requirements)

            for key in (
                "architecture_diagram_mermaid",
                "database_diagram_mermaid",
                "sequence_diagram_mermaid",
            ):
                if isinstance(design.get(key), str):
                    design[key] = (
                        design[key]
                        .replace("\\r\\n", "\n")
                        .replace("\\n", "\n")
                    )

            # Build design markdown
            design_md = self._generate_design_markdown(design)

            # Persist
            models.save_artifact(
                project_id, self.name, "design",
                "design.json", json.dumps(design, indent=2)
            )
            models.save_artifact(
                project_id, self.name, "design_doc",
                "design.md", design_md
            )

            self._finish_task(task_id, {"design": design, "doc_generated": True})
            self.log(project_id,
                     f"Design complete. {len(design.get('modules', []))} modules, "
                     f"{len(design.get('api_endpoints', []))} API endpoints.")

            return AgentResponse(
                agent_name=self.name,
                task_id=task_id,
                status="completed",
                input_refs={"requirements": "requirements.json"},
                output_refs={"design": "design.json", "design_doc": "design.md"},
                artifacts={"design": design, "design_doc": design_md},
                next_action="await_user_approval"
            )

        except Exception as exc:
            self._fail_task(task_id, str(exc))
            self.log(project_id, f"Design failed: {exc}", "error")
            return AgentResponse(self.name, task_id, "failed", error=str(exc))

    def _fallback_design(self, project: dict, requirements: dict) -> dict:
        """Minimal design when Gemini response can't be parsed."""
        return {
            "architecture_style": "MVC",
            "technology_stack": {
                "frontend": "HTML/CSS/JavaScript",
                "backend": project.get("language", "Python") + "/Flask",
                "database": "SQLite",
                "auth": "Session-based",
                "deployment": "Local"
            },
            "modules": [
                {"name": "api", "responsibility": "REST API endpoints",
                 "files": ["app.py"], "dependencies": ["models"]},
                {"name": "models", "responsibility": "Database models",
                 "files": ["models.py"], "dependencies": ["database"]},
                {"name": "frontend", "responsibility": "UI",
                 "files": ["templates/index.html"], "dependencies": ["api"]}
            ],
            "database_schema": {"tables": []},
            "api_endpoints": [],
            "architecture_diagram_mermaid": "graph TD\n    Client --> API\n    API --> DB",
            "database_diagram_mermaid": "erDiagram\n    USER { int id PK\n string name }",
            "sequence_diagram_mermaid": "sequenceDiagram\n    User->>API: Request\n    API->>DB: Query\n    DB->>API: Data\n    API->>User: Response",
            "file_structure": ["app.py", "models.py", "templates/", "static/"],
            "implementation_notes": ["Follow MVC pattern"]
        }

    def _generate_design_markdown(self, design: dict) -> str:
        lines = [
            "# Software Architecture Design",
            "",
            f"## Architecture Style: {design.get('architecture_style', 'N/A')}",
            "",
            "## Technology Stack",
            "",
        ]
        ts = design.get("technology_stack", {})
        for k, v in ts.items():
            lines.append(f"- **{k.title()}:** {v}")
        lines.append("")

        lines += ["## System Modules", ""]
        for m in design.get("modules", []):
            lines.append(f"### {m.get('name', '')}")
            lines.append(f"**Responsibility:** {m.get('responsibility', '')}")
            lines.append(f"**Files:** {', '.join(m.get('files', []))}")
            lines.append(f"**Dependencies:** {', '.join(m.get('dependencies', []))}")
            lines.append("")

        lines += ["## API Endpoints", ""]
        for ep in design.get("api_endpoints", []):
            lines.append(f"### `{ep.get('method', '')} {ep.get('path', '')}`")
            lines.append(ep.get("description", ""))
            lines.append("")

        lines += ["## Architecture Diagram (Mermaid)", ""]
        arch = design.get("architecture_diagram_mermaid", "")
        if arch:
            lines.append("```mermaid")
            lines.append(arch)
            lines.append("```")
        lines.append("")

        lines += ["## Database ER Diagram (Mermaid)", ""]
        er = design.get("database_diagram_mermaid", "")
        if er:
            lines.append("```mermaid")
            lines.append(er)
            lines.append("```")
        lines.append("")

        return "\n".join(lines)
