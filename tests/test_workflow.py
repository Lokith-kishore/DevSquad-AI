"""
DevSquad AI — Workflow Engine & Agent base tests.
"""
import pytest
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from config import Config, BASE_DIR
Config.DATABASE_PATH = BASE_DIR / "database" / "test_workflow.db"

from database.db import init_db
from database import models
from orchestrator.workflow_engine import WorkflowEngine, WorkflowState
from agents.base_agent import BaseAgent, AgentResponse


@pytest.fixture(autouse=True)
def db():
    init_db()
    yield


# ── WorkflowState constants ────────────────────────────────

def test_workflow_states_defined():
    assert WorkflowState.REQUIREMENTS == "requirements"
    assert WorkflowState.DESIGN == "design"
    assert WorkflowState.DEVELOPMENT == "development"
    assert WorkflowState.TESTING == "testing"
    assert WorkflowState.DEBUGGING == "debugging"
    assert WorkflowState.DOCUMENTATION == "documentation"
    assert WorkflowState.COMPLETED == "completed"
    assert WorkflowState.FAILED == "failed"


# ── WorkflowEngine instantiation ──────────────────────────

def test_engine_creates():
    events = []
    engine = WorkflowEngine(event_callback=lambda e: events.append(e))
    assert engine is not None


def test_engine_cancel_nonexistent():
    """Cancelling a project that isn't running should not raise."""
    engine = WorkflowEngine()
    engine.cancel("nonexistent-project-id")  # should not raise


# ── AgentResponse ─────────────────────────────────────────

def test_agent_response_success():
    r = AgentResponse("requirements_agent", 1, "completed",
                      artifacts={"srs": "content"},
                      next_action="await_user_approval")
    assert r.success is True
    d = r.to_dict()
    assert d["agent_name"] == "requirements_agent"
    assert d["status"] == "completed"
    assert d["artifacts"]["srs"] == "content"
    assert d["next_action"] == "await_user_approval"


def test_agent_response_failure():
    r = AgentResponse("design_agent", 2, "failed", error="Timeout")
    assert r.success is False
    assert r.error == "Timeout"


def test_agent_response_needs_approval():
    r = AgentResponse("debugging_agent", 3, "needs_approval",
                      error="Max cycles", next_action="escalate_to_user")
    assert r.success is False
    assert r.next_action == "escalate_to_user"


# ── BaseAgent helpers ──────────────────────────────────────

def test_base_agent_log_persisted():
    pid = models.create_project("WF Log Test", "d", "python")

    class MockAgent(BaseAgent):
        name = "test_mock_agent"
        def run(self, project_id, context):
            self.log(project_id, "Test log entry", "info")
            return AgentResponse(self.name, -1, "completed")

    agent = MockAgent.__new__(MockAgent)
    # Need to manually init without calling __init__ which needs GeminiClient
    agent._on_event = None
    agent.log(pid, "Direct log entry")

    logs = models.get_agent_logs(pid, "test_mock_agent")
    assert len(logs) == 1
    assert logs[0]["message"] == "Direct log entry"

    models.delete_project(pid)


def test_base_agent_task_helpers():
    pid = models.create_project("WF Task Test", "d", "python")

    class MockAgent(BaseAgent):
        name = "mock_task_agent"
        def run(self, pid, ctx):
            return AgentResponse(self.name, -1, "completed")

    agent = MockAgent.__new__(MockAgent)
    agent._on_event = None

    tid = agent._start_task(pid, "test_task", {"data": 1})
    assert tid > 0

    agent._finish_task(tid, {"result": "done"})
    task = models.get_latest_agent_task(pid, "mock_task_agent")
    assert task["status"] == "completed"

    models.delete_project(pid)


def test_base_agent_fail_task():
    pid = models.create_project("WF Fail Test", "d", "python")

    class MockAgent(BaseAgent):
        name = "mock_fail_agent"
        def run(self, pid, ctx):
            return AgentResponse(self.name, -1, "failed")

    agent = MockAgent.__new__(MockAgent)
    agent._on_event = None

    tid = agent._start_task(pid, "fail_task")
    agent._fail_task(tid, "Something went wrong")
    task = models.get_latest_agent_task(pid, "mock_fail_agent")
    assert task["status"] == "failed"
    assert "Something" in task["error_message"]

    models.delete_project(pid)


# ── Workflow state transitions ─────────────────────────────

def test_project_state_transitions():
    pid = models.create_project("WF State Test", "d", "python")
    p = models.get_project(pid)
    assert p["workflow_state"] == "init"

    models.update_project_status(pid, "running", "requirements")
    p2 = models.get_project(pid)
    assert p2["workflow_state"] == "requirements"

    models.update_project_status(pid, "awaiting_approval", "awaiting_requirements_approval")
    p3 = models.get_project(pid)
    assert p3["workflow_state"] == "awaiting_requirements_approval"

    models.update_project_status(pid, "completed", "completed")
    p4 = models.get_project(pid)
    assert p4["status"] == "completed"

    models.delete_project(pid)


def test_checkpoint_approval_unblocks_workflow():
    pid = models.create_project("WF CP Test", "d", "python")
    models.update_project_status(pid, "awaiting_approval",
                                 "awaiting_requirements_approval")

    cp_id = models.create_checkpoint(pid, "requirements_approval")
    assert models.get_pending_checkpoint(pid) is not None

    models.approve_checkpoint(cp_id, "approved")
    assert models.get_pending_checkpoint(pid) is None

    cps = models.get_checkpoints(pid)
    assert any(c["status"] == "approved" for c in cps)

    models.delete_project(pid)


def test_checkpoint_rejection():
    pid = models.create_project("WF Reject Test", "d", "python")
    cp_id = models.create_checkpoint(pid, "design_approval")

    models.reject_checkpoint(cp_id, "Design needs rework")
    cps = models.get_checkpoints(pid)
    assert any(c["status"] == "rejected" for c in cps)

    models.delete_project(pid)


def test_testing_agent_zero_tests_not_passed():
    """Zero collected tests or nonzero returncode must never be treated as passing."""
    from agents.testing_agent import TestingAgent

    agent = TestingAgent.__new__(TestingAgent)
    parsed = agent._parse("collected 0 items / 1 error", 2)
    assert parsed["errors"] == 1
    assert parsed["total"] == 1

    parsed_no_tests = agent._parse("no tests ran in 0.01s", 5)
    assert parsed_no_tests["errors"] == 1
    assert parsed_no_tests["passed"] == 0


def test_testing_and_debugging_loop_fixes_and_retests(monkeypatch):
    """TestingAgent generates tests once, DebuggingAgent reads disk & fixes app.py, TestingAgent re-runs and passes."""
    from agents.testing_agent import TestingAgent
    from agents.debugging_agent import DebuggingAgent
    from tools.file_manager import create_file, delete_project_files

    pid = models.create_project("WF Debug Loop Test", "Flask test", "python")
    try:
        # Broken app.py using removed Flask 2 @app.before_first_request
        create_file(
            f"{pid}/app.py",
            "from flask import Flask, jsonify\n"
            "app = Flask(__name__)\n"
            "@app.before_first_request\n"
            "def init(): pass\n"
            "@app.route('/health')\n"
            "def health(): return jsonify({'status': 'ok'})\n",
        )

        class DummyLLM:
            def __init__(self, reply_fn):
                self.reply_fn = reply_fn

            def chat(self, system_prompt, user_prompt, **kwargs):
                return self.reply_fn(system_prompt, user_prompt)

            def parse_json(self, text):
                import json
                return json.loads(text)

        test_calls = []

        def test_llm_reply(sys_p, usr_p):
            test_calls.append(usr_p)
            return (
                "import sys, os\n"
                "sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))\n"
                "from app import app\n\n"
                "def test_health():\n"
                "    c = app.test_client()\n"
                "    r = c.get('/health')\n"
                "    assert r.status_code == 200\n"
                "    assert r.get_json()['status'] == 'ok'\n"
            )

        t_agent = TestingAgent.__new__(TestingAgent)
        t_agent._on_event = None
        t_agent.llm = DummyLLM(test_llm_reply)

        # Cycle 1: fails due to @app.before_first_request
        r1 = t_agent.run(pid, {})
        assert r1.success is True
        assert r1.artifacts["all_passed"] is False
        assert len(test_calls) == 1
        assert "@app.before_first_request" in test_calls[0]

        # DebuggingAgent fixes app.py on disk
        import json
        d_agent = DebuggingAgent.__new__(DebuggingAgent)
        d_agent._on_event = None
        d_agent.llm = DummyLLM(lambda s, u: json.dumps({
            "root_cause_summary": "Removed @app.before_first_request unsupported in Flask 3",
            "errors_identified": [{"file": "app.py", "error_type": "AttributeError", "line_number": 3, "description": "removed", "fix_description": "remove decorator"}],
            "fixes": [{
                "file": "app.py",
                "description": "Removed @app.before_first_request while preserving /health",
                "corrected_content": (
                    "from flask import Flask, jsonify\n"
                    "app = Flask(__name__)\n"
                    "@app.route('/health')\n"
                    "def health(): return jsonify({'status': 'ok'})\n"
                ),
            }],
            "confidence": "high",
            "escalate_to_user": False,
            "escalation_reason": ""
        }))

        dr = d_agent.run(pid, {})
        assert dr.success is True
        assert len(dr.artifacts["fixes_applied"]) == 1

        # Cycle 2: TestingAgent re-runs WITHOUT regenerating test_app.py and passes
        r2 = t_agent.run(pid, {})
        assert r2.success is True
        assert r2.artifacts["all_passed"] is True
        assert len(test_calls) == 1  # did NOT overwrite test_app.py on cycle 2
        assert r2.artifacts["test_result"]["passed"] == 1
    finally:
        delete_project_files(pid)
        models.delete_project(pid)


def test_workflow_escalates_when_tests_remain_failing(monkeypatch):
    """WorkflowEngine must mark project escalated (not completed) if tests never pass."""
    import threading
    from agents.base_agent import AgentResponse

    pid = models.create_project("WF Escalate Test", "desc", "python")
    try:
        engine = WorkflowEngine()
        monkeypatch.setattr(Config, "MAX_DEBUG_CYCLES", 1)

        def fake_run_phase(self, project_id, phase, context=None):
            if phase == WorkflowState.TESTING:
                return {"success": True, "state": phase, "result": {"artifacts": {"all_passed": False}}, "next_action": "debug"}
            if phase == WorkflowState.DEBUGGING:
                return {"success": True, "state": phase, "result": {"next_action": "rerun_tests"}, "next_action": "rerun_tests"}
            return {"success": True, "state": phase, "result": {}, "next_action": "next"}

        monkeypatch.setattr(WorkflowEngine, "run_phase", fake_run_phase)
        engine._run_post_design(pid, threading.Event())

        proj = models.get_project(pid)
        assert proj["status"] == "escalated"
        assert proj["workflow_state"] == WorkflowState.ESCALATED
    finally:
        models.delete_project(pid)

