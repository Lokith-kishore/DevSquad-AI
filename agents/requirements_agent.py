"""
DevSquad AI - Requirements Analysis Agent
Analyzes user input and generates structured SRS document.
"""
import json
from agents.base_agent import BaseAgent, AgentResponse
from database import models

SYSTEM_PROMPT = """You are a senior software requirements analyst.
Your task is to analyze the user's project idea and produce a complete Software Requirements Specification (SRS).

You MUST respond with ONLY a valid JSON object, no other text. The JSON must have this exact structure:

{
  "project_title": "string",
  "project_overview": "string",
  "functional_requirements": [
    {"id": "FR-001", "title": "string", "description": "string", "priority": "high|medium|low"}
  ],
  "non_functional_requirements": [
    {"id": "NFR-001", "category": "performance|security|scalability|usability|reliability", "description": "string"}
  ],
  "user_stories": [
    {"id": "US-001", "as_a": "string", "i_want": "string", "so_that": "string", "acceptance_criteria": ["string"]}
  ],
  "system_constraints": ["string"],
  "assumptions": ["string"],
  "out_of_scope": ["string"],
  "suggested_tech_stack": {
    "frontend": "string",
    "backend": "string",
    "database": "string",
    "other": ["string"]
  }
}"""


class RequirementsAgent(BaseAgent):
    name = "requirements_agent"

    def run(self, project_id: str, context: dict) -> AgentResponse:
        project = models.get_project(project_id)
        if not project:
            return AgentResponse(self.name, -1, "failed",
                                 error="Project not found")

        self.log(project_id, "Starting requirements analysis…")
        task_id = self._start_task(project_id, "requirements_analysis", {
            "project_description": project["description"]
        })

        user_prompt = f"""
Project Name: {project['name']}
Preferred Language: {project['language']}
Project Description:
{project['description']}

Please analyze this and produce the full SRS JSON as instructed.
"""

        try:
            self.log(project_id, "Sending requirements to Groq for analysis…")
            self.emit("agent_status", {
                "project_id": project_id,
                "status": "running",
                "message": "Analyzing requirements with Groq…"
            })

            raw = self.llm.chat(SYSTEM_PROMPT, user_prompt, temperature=0.2)
            requirements = self.llm.parse_json(raw)

            if requirements.get("parse_error"):
                # Try to recover — wrap raw text
                requirements = {
                    "project_title": project["name"],
                    "project_overview": project["description"],
                    "raw_analysis": raw,
                    "functional_requirements": [],
                    "non_functional_requirements": [],
                    "user_stories": [],
                    "system_constraints": [],
                    "assumptions": [],
                    "out_of_scope": [],
                    "suggested_tech_stack": {"backend": project["language"],
                                             "frontend": "HTML/CSS/JS",
                                             "database": "SQLite", "other": []}
                }

            # Generate SRS Markdown document
            srs_md = self._generate_srs_markdown(requirements)

            # Persist artifacts
            models.save_artifact(
                project_id, self.name, "requirements",
                "requirements.json", json.dumps(requirements, indent=2)
            )
            models.save_artifact(
                project_id, self.name, "srs",
                "SRS.md", srs_md
            )

            self._finish_task(task_id, {
                "requirements": requirements,
                "srs_generated": True
            })

            self.log(project_id,
                     f"Requirements analysis complete. "
                     f"{len(requirements.get('functional_requirements', []))} "
                     f"functional requirements identified.")

            return AgentResponse(
                agent_name=self.name,
                task_id=task_id,
                status="completed",
                input_refs={"project_description": project["description"]},
                output_refs={"requirements_json": "requirements.json",
                             "srs_md": "SRS.md"},
                artifacts={"requirements": requirements, "srs": srs_md},
                next_action="await_user_approval"
            )

        except Exception as exc:
            self._fail_task(task_id, str(exc))
            self.log(project_id, f"Requirements analysis failed: {exc}", "error")
            return AgentResponse(self.name, task_id, "failed", error=str(exc))

    def _generate_srs_markdown(self, req: dict) -> str:
        lines = [
            f"# Software Requirements Specification",
            f"## {req.get('project_title', 'Project')}",
            "",
            "---",
            "",
            "## 1. Project Overview",
            "",
            req.get("project_overview", ""),
            "",
            "## 2. Functional Requirements",
            "",
        ]
        for fr in req.get("functional_requirements", []):
            lines.append(f"### {fr.get('id', '')} — {fr.get('title', '')}")
            lines.append(f"**Priority:** {fr.get('priority', 'medium')}")
            lines.append("")
            lines.append(fr.get("description", ""))
            lines.append("")

        lines += [
            "## 3. Non-Functional Requirements",
            "",
        ]
        for nfr in req.get("non_functional_requirements", []):
            lines.append(f"- **[{nfr.get('category', '').upper()}]** {nfr.get('description', '')}")
        lines.append("")

        lines += [
            "## 4. User Stories",
            "",
        ]
        for us in req.get("user_stories", []):
            lines.append(f"### {us.get('id', '')}")
            lines.append(f"**As a** {us.get('as_a', '')}  ")
            lines.append(f"**I want** {us.get('i_want', '')}  ")
            lines.append(f"**So that** {us.get('so_that', '')}")
            lines.append("")
            lines.append("**Acceptance Criteria:**")
            for ac in us.get("acceptance_criteria", []):
                lines.append(f"- {ac}")
            lines.append("")

        lines += [
            "## 5. System Constraints",
            "",
        ]
        for c in req.get("system_constraints", []):
            lines.append(f"- {c}")
        lines.append("")

        lines += [
            "## 6. Suggested Technology Stack",
            "",
        ]
        ts = req.get("suggested_tech_stack", {})
        if ts:
            lines.append(f"- **Frontend:** {ts.get('frontend', 'N/A')}")
            lines.append(f"- **Backend:** {ts.get('backend', 'N/A')}")
            lines.append(f"- **Database:** {ts.get('database', 'N/A')}")
            for other in ts.get("other", []):
                lines.append(f"- {other}")

        return "\n".join(lines)
