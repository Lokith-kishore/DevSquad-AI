"""
DevSquad AI - Project Manager Agent
Central coordinator. Creates execution plans, tracks progress,
manages approval gates, and decides workflow transitions.
"""
import json
import logging
from agents.base_agent import BaseAgent, AgentResponse
from database import models
from config import Config

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a senior software project manager and SDLC coordinator.
Given a project description, produce a detailed execution plan for a team of AI agents.

You MUST respond with ONLY a valid JSON object:

{
  "project_assessment": "Brief assessment of the project complexity and scope",
  "estimated_complexity": "simple|moderate|complex",
  "execution_phases": [
    {
      "phase": "requirements|design|development|testing|debugging|documentation",
      "agent": "requirements_agent|design_agent|developer_agent|testing_agent|debugging_agent|documentation_agent",
      "objective": "What this phase should achieve",
      "dependencies": ["phase names this depends on"],
      "estimated_duration": "e.g. 2-3 minutes",
      "key_deliverables": ["deliverable 1", "deliverable 2"]
    }
  ],
  "risk_factors": ["potential issue 1", "potential issue 2"],
  "approval_gates": ["requirements_approval", "design_approval"],
  "success_criteria": ["criterion 1", "criterion 2"],
  "special_instructions": "Any special guidance for the agents"
}"""


class ProjectManagerAgent(BaseAgent):
    """
    The Project Manager agent creates execution plans and manages
    agent coordination. It is called at workflow start and whenever
    a decision point is reached.
    """
    name = "project_manager"

    def run(self, project_id: str, context: dict) -> AgentResponse:
        """Create an execution plan for the project."""
        project = models.get_project(project_id)
        if not project:
            return AgentResponse(self.name, -1, "failed",
                                 error="Project not found")

        self.log(project_id, f"Creating execution plan for '{project['name']}'…")

        task_id = self._start_task(project_id, "execution_planning", {
            "project_name": project["name"]
        })

        user_prompt = f"""
Project Name: {project['name']}
Language: {project['language']}
Description: {project['description']}

Create a comprehensive execution plan for the DevSquad AI agent team.
"""

        try:
            self.emit("agent_status", {
                "project_id": project_id,
                "status": "running",
                "message": "Planning SDLC execution…"
            })

            raw = self.llm.chat(SYSTEM_PROMPT, user_prompt, temperature=0.2)
            plan = self.llm.parse_json(raw)

            if plan.get("parse_error"):
                plan = self._default_plan(project)

            # Save plan as artifact
            models.save_artifact(
                project_id, self.name, "execution_plan",
                "execution_plan.json",
                json.dumps(plan, indent=2)
            )

            self._finish_task(task_id, {"plan": plan})
            self.log(
                project_id,
                f"Execution plan created. Complexity: {plan.get('estimated_complexity', 'moderate')}. "
                f"{len(plan.get('execution_phases', []))} phases planned."
            )

            return AgentResponse(
                agent_name=self.name,
                task_id=task_id,
                status="completed",
                artifacts={"plan": plan},
                next_action="start_requirements"
            )

        except Exception as exc:
            self._fail_task(task_id, str(exc))
            self.log(project_id, f"Planning failed: {exc}", "error")
            return AgentResponse(self.name, task_id, "failed", error=str(exc))

    def _default_plan(self, project: dict) -> dict:
        return {
            "project_assessment": f"Building {project['name']} using {project['language']}.",
            "estimated_complexity": "moderate",
            "execution_phases": [
                {"phase": "requirements", "agent": "requirements_agent",
                 "objective": "Analyze and document requirements",
                 "dependencies": [], "estimated_duration": "1-2 min",
                 "key_deliverables": ["SRS.md", "requirements.json"]},
                {"phase": "design", "agent": "design_agent",
                 "objective": "Design system architecture",
                 "dependencies": ["requirements"], "estimated_duration": "1-2 min",
                 "key_deliverables": ["design.json", "diagrams"]},
                {"phase": "development", "agent": "developer_agent",
                 "objective": "Generate application code",
                 "dependencies": ["design"], "estimated_duration": "2-5 min",
                 "key_deliverables": ["source code"]},
                {"phase": "testing", "agent": "testing_agent",
                 "objective": "Generate and run tests",
                 "dependencies": ["development"], "estimated_duration": "1-2 min",
                 "key_deliverables": ["test_report.html"]},
                {"phase": "documentation", "agent": "documentation_agent",
                 "objective": "Generate full documentation",
                 "dependencies": ["testing"], "estimated_duration": "1 min",
                 "key_deliverables": ["README.md"]}
            ],
            "risk_factors": ["LLM response variability", "Generated code may need debugging"],
            "approval_gates": ["requirements_approval", "design_approval"],
            "success_criteria": ["All tests pass", "Documentation complete"],
            "special_instructions": ""
        }

    def summarize_progress(self, project_id: str) -> dict:
        """Return a live summary of project execution state."""
        project = models.get_project(project_id)
        tasks = models.get_agent_tasks(project_id)
        test_result = models.get_latest_test_result(project_id)
        checkpoints = models.get_checkpoints(project_id)

        completed_agents = [t["agent_name"] for t in tasks
                            if t["status"] == "completed"]
        failed_agents = [t["agent_name"] for t in tasks
                         if t["status"] == "failed"]

        return {
            "project_id": project_id,
            "project_name": project["name"] if project else "",
            "workflow_state": project["workflow_state"] if project else "",
            "status": project["status"] if project else "",
            "debug_cycles": project["debug_cycles"] if project else 0,
            "agents_completed": completed_agents,
            "agents_failed": failed_agents,
            "test_summary": {
                "passed": test_result["passed"] if test_result else 0,
                "failed": test_result["failed"] if test_result else 0,
                "total": test_result["total"] if test_result else 0,
            } if test_result else None,
            "checkpoints": [
                {"name": c["checkpoint_name"], "status": c["status"]}
                for c in checkpoints
            ],
        }
