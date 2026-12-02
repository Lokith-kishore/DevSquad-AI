"""
DevSquad AI - Base Agent
All specialized agents inherit from this class.
"""
import logging
import uuid
from typing import Callable
from database import models

logger = logging.getLogger(__name__)


class AgentResponse:
    """Structured response every agent returns."""
    def __init__(
        self,
        agent_name: str,
        task_id: int,
        status: str,
        input_refs: dict = None,
        output_refs: dict = None,
        artifacts: dict = None,
        error: str = None,
        next_action: str = None,
    ):
        self.agent_name = agent_name
        self.task_id = task_id
        self.status = status          # "completed" | "failed" | "needs_approval"
        self.input_refs = input_refs or {}
        self.output_refs = output_refs or {}
        self.artifacts = artifacts or {}
        self.error = error
        self.next_action = next_action

    def to_dict(self) -> dict:
        return {
            "agent_name": self.agent_name,
            "task_id": self.task_id,
            "status": self.status,
            "input_refs": self.input_refs,
            "output_refs": self.output_refs,
            "artifacts": self.artifacts,
            "error": self.error,
            "next_action": self.next_action,
        }

    @property
    def success(self) -> bool:
        return self.status == "completed"


class BaseAgent:
    """
    Abstract base for all DevSquad agents.
    Subclasses override run() and optionally _build_prompt().
    """
    name: str = "base_agent"

    def __init__(self):
        # Lazy import so AgentResponse can be imported without triggering Gemini init
        from agents.llm_client import GeminiClient
        self.llm = GeminiClient()
        self._on_event: Callable[[dict], None] | None = None

    def set_event_callback(self, callback: Callable[[dict], None]):
        self._on_event = callback

    def emit(self, event_type: str, data: dict):
        """Push a live status event to the SSE stream."""
        if self._on_event:
            self._on_event({"type": event_type, "agent": self.name, **data})

    def log(self, project_id: str, message: str, level: str = "info"):
        """Persist log message and emit it as an event."""
        models.add_agent_log(project_id, self.name, message, level)
        self.emit("agent_log", {
            "project_id": project_id,
            "message": message,
            "level": level,
        })
        logger.info("[%s] %s", self.name, message)

    def run(self, project_id: str, context: dict) -> AgentResponse:
        """Override in subclasses."""
        raise NotImplementedError

    def _start_task(self, project_id: str, task_type: str,
                    input_data: dict = None) -> int:
        return models.create_agent_task(
            project_id, self.name, task_type, input_data
        )

    def _finish_task(self, task_id: int, output: dict):
        models.complete_agent_task(task_id, output)

    def _fail_task(self, task_id: int, error: str):
        models.fail_agent_task(task_id, error)
