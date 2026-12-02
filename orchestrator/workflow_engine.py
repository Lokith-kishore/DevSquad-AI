"""
DevSquad AI - Workflow Engine
State-managed orchestration of all 7 agents through the full SDLC.
"""
import logging
import threading
from typing import Callable
from database import models
from config import Config

logger = logging.getLogger(__name__)

# Workflow states
class WorkflowState:
    INIT = "init"
    REQUIREMENTS = "requirements"
    AWAITING_REQ_APPROVAL = "awaiting_requirements_approval"
    DESIGN = "design"
    AWAITING_DESIGN_APPROVAL = "awaiting_design_approval"
    DEVELOPMENT = "development"
    TESTING = "testing"
    DEBUGGING = "debugging"
    DOCUMENTATION = "documentation"
    COMPLETED = "completed"
    FAILED = "failed"
    ESCALATED = "escalated"


class WorkflowEngine:
    """
    Central orchestrator that drives agents through the SDLC workflow.
    Manages state transitions, approval gates, and the debug-test loop.
    """

    def __init__(self, event_callback: Callable[[dict], None] = None):
        self._on_event = event_callback
        self._cancel_flags: dict[str, threading.Event] = {}

    def set_event_callback(self, callback: Callable[[dict], None]):
        self._on_event = callback

    def emit(self, event_type: str, data: dict):
        if self._on_event:
            self._on_event({"type": event_type, **data})

    def cancel(self, project_id: str):
        if project_id in self._cancel_flags:
            self._cancel_flags[project_id].set()

    def _is_cancelled(self, project_id: str) -> bool:
        return self._cancel_flags.get(project_id, threading.Event()).is_set()

    def run_phase(self, project_id: str, phase: str, context: dict = None) -> dict:
        """
        Execute a single workflow phase.
        Returns: {"success": bool, "state": str, "result": AgentResponse.to_dict()}
        """
        context = context or {}

        # Import agents lazily to avoid circular imports
        from agents.requirements_agent import RequirementsAgent
        from agents.design_agent import DesignAgent
        from agents.developer_agent import DeveloperAgent
        from agents.testing_agent import TestingAgent
        from agents.debugging_agent import DebuggingAgent
        from agents.documentation_agent import DocumentationAgent

        agent_map = {
            WorkflowState.REQUIREMENTS: RequirementsAgent,
            WorkflowState.DESIGN: DesignAgent,
            WorkflowState.DEVELOPMENT: DeveloperAgent,
            WorkflowState.TESTING: TestingAgent,
            WorkflowState.DEBUGGING: DebuggingAgent,
            WorkflowState.DOCUMENTATION: DocumentationAgent,
        }

        agent_cls = agent_map.get(phase)
        if not agent_cls:
            return {"success": False, "state": WorkflowState.FAILED,
                    "error": f"Unknown phase: {phase}"}

        # Create and configure agent
        agent = agent_cls()
        agent.set_event_callback(self._on_event)

        # Update project state
        models.update_project_status(project_id, "running", phase)
        self.emit("workflow_state", {
            "project_id": project_id,
            "state": phase,
            "message": f"Starting {phase.replace('_', ' ')}…"
        })

        # Run the agent
        response = agent.run(project_id, context)

        self.emit("agent_complete", {
            "project_id": project_id,
            "agent": response.agent_name,
            "status": response.status,
            "next_action": response.next_action,
        })

        return {
            "success": response.success,
            "state": phase,
            "result": response.to_dict(),
            "next_action": response.next_action,
        }

    def start_project(self, project_id: str) -> dict:
        """
        Full SDLC orchestration in a background thread.
        Returns immediately — progress flows via event callback.
        """
        cancel_event = threading.Event()
        self._cancel_flags[project_id] = cancel_event

        def _orchestrate():
            try:
                self._run_orchestration(project_id, cancel_event)
            except Exception as exc:
                logger.exception("Orchestration error for project %s", project_id)
                models.update_project_status(project_id, "failed",
                                             WorkflowState.FAILED)
                self.emit("workflow_error", {
                    "project_id": project_id,
                    "error": str(exc)
                })
            finally:
                self._cancel_flags.pop(project_id, None)

        thread = threading.Thread(target=_orchestrate, daemon=True)
        thread.start()

        return {"success": True, "project_id": project_id,
                "message": "Workflow started in background."}

    def _run_orchestration(self, project_id: str,
                           cancel_event: threading.Event):
        """Full SDLC pipeline with approval gates and debug loop."""
        project = models.get_project(project_id)
        if not project:
            raise ValueError(f"Project {project_id} not found")

        self.emit("workflow_start", {
            "project_id": project_id,
            "project_name": project["name"]
        })

        # ── PHASE 0: Project Manager creates execution plan ───────────────────
        from agents.project_manager import ProjectManagerAgent
        pm = ProjectManagerAgent()
        pm.set_event_callback(self._on_event)
        models.update_project_status(project_id, "running", "planning")
        self.emit("agent_status", {
            "project_id": project_id,
            "agent": "project_manager",
            "status": "running",
            "message": "Creating execution plan…"
        })
        pm.run(project_id, {})
        self.emit("agent_complete", {
            "project_id": project_id,
            "agent": "project_manager",
            "status": "completed",
            "next_action": "start_requirements"
        })

        # ── PHASE 1: Requirements Analysis ───────────────────────────────────
        if cancel_event.is_set():
            return self._cancel_project(project_id)

        self.emit("pm_message", {
            "project_id": project_id,
            "message": "Project Manager: Starting SDLC workflow. Assigning Requirements Agent…"
        })

        result = self.run_phase(project_id, WorkflowState.REQUIREMENTS)

        if not result["success"]:
            return self._fail_project(project_id, "Requirements analysis failed")

        # ── CHECKPOINT: Requirements Approval ────────────────────────────────
        cp_id = models.create_checkpoint(project_id, "requirements_approval")
        models.update_project_status(
            project_id, "awaiting_approval",
            WorkflowState.AWAITING_REQ_APPROVAL
        )
        self.emit("checkpoint", {
            "project_id": project_id,
            "checkpoint_id": cp_id,
            "checkpoint_name": "requirements_approval",
            "message": "Requirements ready for review. Please approve or reject."
        })
        return  # Pause here — resume from /api/projects/<id>/approve

    def resume_after_requirements(self, project_id: str):
        """Called when user approves requirements."""
        cancel_event = threading.Event()
        self._cancel_flags[project_id] = cancel_event

        def _continue():
            try:
                self._run_post_requirements(project_id, cancel_event)
            except Exception as exc:
                logger.exception("Post-requirements error")
                models.update_project_status(project_id, "failed",
                                             WorkflowState.FAILED)
                self.emit("workflow_error", {
                    "project_id": project_id, "error": str(exc)
                })
            finally:
                self._cancel_flags.pop(project_id, None)

        threading.Thread(target=_continue, daemon=True).start()

    def _run_post_requirements(self, project_id: str,
                               cancel_event: threading.Event):
        """Continue workflow after requirements are approved."""
        self.emit("pm_message", {
            "project_id": project_id,
            "message": "Requirements approved. Assigning Design Agent…"
        })

        # ── PHASE 2: Software Design ──────────────────────────────────────────
        if cancel_event.is_set():
            return self._cancel_project(project_id)

        result = self.run_phase(project_id, WorkflowState.DESIGN)

        if not result["success"]:
            return self._fail_project(project_id, "Design phase failed")

        # ── CHECKPOINT: Design Approval ───────────────────────────────────────
        cp_id = models.create_checkpoint(project_id, "design_approval")
        models.update_project_status(
            project_id, "awaiting_approval",
            WorkflowState.AWAITING_DESIGN_APPROVAL
        )
        self.emit("checkpoint", {
            "project_id": project_id,
            "checkpoint_id": cp_id,
            "checkpoint_name": "design_approval",
            "message": "Architecture design ready for review. Please approve or reject."
        })

    def resume_after_design(self, project_id: str):
        """Called when user approves design."""
        cancel_event = threading.Event()
        self._cancel_flags[project_id] = cancel_event

        def _continue():
            try:
                self._run_post_design(project_id, cancel_event)
            except Exception as exc:
                logger.exception("Post-design error")
                models.update_project_status(project_id, "failed",
                                             WorkflowState.FAILED)
                self.emit("workflow_error", {
                    "project_id": project_id, "error": str(exc)
                })
            finally:
                self._cancel_flags.pop(project_id, None)

        threading.Thread(target=_continue, daemon=True).start()

    def _run_post_design(self, project_id: str, cancel_event: threading.Event):
        """Full development + testing + debug + docs pipeline."""
        self.emit("pm_message", {
            "project_id": project_id,
            "message": "Design approved. Assigning Developer Agent…"
        })

        # ── PHASE 3: Development ──────────────────────────────────────────────
        if cancel_event.is_set():
            return self._cancel_project(project_id)

        dev_result = self.run_phase(project_id, WorkflowState.DEVELOPMENT)

        if not dev_result["success"]:
            return self._fail_project(project_id, "Development phase failed")

        # ── PHASE 4+: Test → Debug → Retest loop ─────────────────────────────
        self.emit("pm_message", {
            "project_id": project_id,
            "message": "Code generated. Assigning Testing Agent…"
        })

        tests_passed = False
        for debug_cycle in range(Config.MAX_DEBUG_CYCLES + 1):
            if cancel_event.is_set():
                return self._cancel_project(project_id)

            test_result = self.run_phase(project_id, WorkflowState.TESTING)

            if not test_result["success"]:
                return self._fail_project(project_id, "Testing phase crashed")

            artifacts = test_result["result"].get("artifacts", {})
            all_passed = artifacts.get("all_passed", False)

            if all_passed:
                tests_passed = True
                self.emit("pm_message", {
                    "project_id": project_id,
                    "message": "All tests passed! Assigning Documentation Agent…"
                })
                break

            if debug_cycle >= Config.MAX_DEBUG_CYCLES:
                self.emit("pm_message", {
                    "project_id": project_id,
                    "message": f"Maximum debug cycles ({Config.MAX_DEBUG_CYCLES}) reached "
                               "with failing tests. Generating documentation and escalating."
                })
                break

            self.emit("pm_message", {
                "project_id": project_id,
                "message": f"Tests failed. Assigning Debugging Agent (cycle {debug_cycle + 1})…"
            })

            if cancel_event.is_set():
                return self._cancel_project(project_id)

            debug_result = self.run_phase(project_id, WorkflowState.DEBUGGING)

            if debug_result["result"].get("next_action") == "escalate_to_user":
                models.update_project_status(project_id, "escalated",
                                             WorkflowState.ESCALATED)
                self.emit("escalation", {
                    "project_id": project_id,
                    "message": "Debugging agent escalated to user. Manual fix required.",
                    "error": debug_result["result"].get("error", "")
                })
                return

        # ── PHASE 5: Documentation ────────────────────────────────────────────
        if cancel_event.is_set():
            return self._cancel_project(project_id)

        self.emit("pm_message", {
            "project_id": project_id,
            "message": "Generating project documentation…"
        })

        doc_result = self.run_phase(project_id, WorkflowState.DOCUMENTATION)

        # ── COMPLETE / ESCALATE ───────────────────────────────────────────────
        if tests_passed:
            models.update_project_status(project_id, "completed",
                                         WorkflowState.COMPLETED)
            self.emit("workflow_complete", {
                "project_id": project_id,
                "message": "Project Manager: All phases complete. Project delivered successfully!"
            })
        else:
            models.update_project_status(project_id, "escalated",
                                         WorkflowState.ESCALATED)
            self.emit("escalation", {
                "project_id": project_id,
                "message": f"Tests still failing after {Config.MAX_DEBUG_CYCLES} debug cycles. "
                           "Manual fix required.",
                "error": "Automated debugging could not resolve all test failures."
            })

    def _fail_project(self, project_id: str, reason: str):
        models.update_project_status(project_id, "failed", WorkflowState.FAILED)
        self.emit("workflow_error", {
            "project_id": project_id,
            "error": reason
        })

    def _cancel_project(self, project_id: str):
        models.update_project_status(project_id, "cancelled", WorkflowState.FAILED)
        self.emit("workflow_cancelled", {"project_id": project_id})
