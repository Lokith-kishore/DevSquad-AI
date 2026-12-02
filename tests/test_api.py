"""
DevSquad AI — Flask API endpoint tests.
"""
import pytest
import json
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from config import Config, BASE_DIR
Config.DATABASE_PATH = BASE_DIR / "database" / "test_api.db"

from app import app

@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


# ── Health ─────────────────────────────────────────────────

def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.get_json()
    assert data["status"] == "ok"
    assert "groq_configured" in data
    assert "max_debug_cycles" in data


# ── Frontend ───────────────────────────────────────────────

def test_index_page(client):
    r = client.get("/")
    assert r.status_code == 200
    assert b"DevSquad" in r.data


# ── Projects API ───────────────────────────────────────────

def test_list_projects_empty(client):
    r = client.get("/api/projects")
    assert r.status_code == 200
    assert isinstance(r.get_json(), list)


def test_create_project_missing_key(client):
    """Should return 503 when GROQ_API_KEY is not set."""
    r = client.post("/api/projects",
        json={"name": "Test", "description": "desc", "language": "python"},
        content_type="application/json")
    # Either 503 (no API key) or 201 (key present)
    assert r.status_code in (201, 503)


def test_create_project_missing_name(client):
    r = client.post("/api/projects",
        json={"name": "", "description": "desc"},
        content_type="application/json")
    assert r.status_code == 400
    assert "name" in r.get_json()["error"].lower()


def test_create_project_missing_description(client):
    r = client.post("/api/projects",
        json={"name": "Test", "description": ""},
        content_type="application/json")
    assert r.status_code == 400
    assert "description" in r.get_json()["error"].lower()


def test_get_nonexistent_project(client):
    r = client.get("/api/projects/nonexistent-id-xyz")
    assert r.status_code == 404


def test_delete_nonexistent_project(client):
    r = client.delete("/api/projects/nonexistent-id-xyz")
    # Should succeed silently (idempotent delete)
    assert r.status_code == 200


def test_project_full_flow(client):
    """Create → get → delete lifecycle (bypassing API key guard by directly inserting)."""
    from database.db import init_db
    from database import models
    from tools.file_manager import create_file
    init_db()

    # Directly create project in DB (bypasses API key check)
    pid = models.create_project("API Flow Test", "Testing the full API flow", "python")
    create_file(f"{pid}/app.py", "print('hello')")
    assert (Config.WORKSPACE_DIR / pid).exists()

    # GET
    r = client.get(f"/api/projects/{pid}")
    assert r.status_code == 200
    proj = r.get_json()
    assert proj["name"] == "API Flow Test"
    assert proj["status"] == "created"

    # GET artifacts (empty)
    r2 = client.get(f"/api/projects/{pid}/artifacts")
    assert r2.status_code == 200
    assert isinstance(r2.get_json(), list)

    # GET logs (empty)
    r3 = client.get(f"/api/projects/{pid}/logs")
    assert r3.status_code == 200

    # GET agent tasks (empty)
    r4 = client.get(f"/api/projects/{pid}/tasks")
    assert r4.status_code == 200
    assert isinstance(r4.get_json(), list)

    # GET files (1 file)
    r5 = client.get(f"/api/projects/{pid}/files")
    assert r5.status_code == 200
    assert len(r5.get_json()) == 1

    # GET checkpoints (empty)
    r6 = client.get(f"/api/projects/{pid}/checkpoints")
    assert r6.status_code == 200

    # DELETE (removes DB record + workspace folder)
    r7 = client.delete(f"/api/projects/{pid}")
    assert r7.status_code == 200
    assert not (Config.WORKSPACE_DIR / pid).exists()

    # Confirm gone
    r8 = client.get(f"/api/projects/{pid}")
    assert r8.status_code == 404


def test_approve_no_checkpoint(client):
    """Approving when no checkpoint exists returns 404."""
    from database import models
    from database.db import init_db
    init_db()
    pid = models.create_project("No CP Test", "d", "python")
    r = client.post(f"/api/projects/{pid}/approve",
                    json={}, content_type="application/json")
    assert r.status_code == 404
    models.delete_project(pid)


def test_start_already_running(client):
    """Cannot start a project that's already running."""
    from database import models
    from database.db import init_db
    init_db()
    pid = models.create_project("Running Test", "d", "python")
    models.update_project_status(pid, "running", "requirements")
    r = client.post(f"/api/projects/{pid}/start", content_type="application/json")
    assert r.status_code == 409
    models.delete_project(pid)


def test_export_no_files(client):
    """Export returns 404 when project has no files."""
    from database import models
    from database.db import init_db
    init_db()
    pid = models.create_project("Export Test", "d", "python")
    r = client.get(f"/api/projects/{pid}/export")
    assert r.status_code == 404
    models.delete_project(pid)


def test_run_phase_invalid(client):
    """run_phase rejects unknown phases."""
    from database import models
    from database.db import init_db
    init_db()
    pid = models.create_project("Phase Test", "d", "python")
    r = client.post(f"/api/projects/{pid}/run_phase",
                    json={"phase": "magic_phase"},
                    content_type="application/json")
    assert r.status_code == 400
    models.delete_project(pid)


def test_summary_endpoint(client):
    """Summary endpoint returns project info."""
    from database import models
    from database.db import init_db
    init_db()
    pid = models.create_project("Summary Test", "d", "python")
    r = client.get(f"/api/projects/{pid}/summary")
    assert r.status_code == 200
    data = r.get_json()
    assert "workflow_state" in data
    assert "status" in data
    models.delete_project(pid)


def test_rerun_tests_and_errors_and_run_and_chat(client):
    """Test /tests/rerun, /errors, /run, and /chat commands on a workspace project."""
    from database import models
    from database.db import init_db
    from tools.file_manager import create_file, delete_project_files

    init_db()
    pid = models.create_project("Chat & Retest App", "Flask test app", "python")
    try:
        create_file(
            f"{pid}/app.py",
            "from flask import Flask, jsonify\n"
            "app = Flask(__name__)\n"
            "@app.route('/health')\n"
            "def health():\n"
            "    return jsonify({'status': 'ok'})\n"
            "if __name__ == '__main__':\n"
            "    app.run()\n",
        )
        create_file(
            f"{pid}/tests/test_app.py",
            "from app import app\n"
            "def test_health():\n"
            "    r = app.test_client().get('/health')\n"
            "    assert r.status_code == 200\n"
            "    assert r.get_json()['status'] == 'ok'\n",
        )

        # 1. Re-run tests
        r_test = client.post(f"/api/projects/{pid}/tests/rerun", json={"regenerate": False})
        assert r_test.status_code == 200
        d_test = r_test.get_json()
        assert d_test["ok"] is True
        assert d_test["all_passed"] is True
        assert d_test["test_result"]["passed"] == 1

        # 2. Check errors (clean)
        r_err = client.get(f"/api/projects/{pid}/errors")
        assert r_err.status_code == 200
        d_err = r_err.get_json()
        assert d_err["syntax_errors"] == []

        # 3. Smoke run Flask app without blocking
        r_run = client.post(f"/api/projects/{pid}/run", json={})
        assert r_run.status_code == 200
        d_run = r_run.get_json()
        assert d_run["success"] is True
        assert d_run["mode"] == "flask_smoke"
        assert "/health" in d_run["stdout"]

        # 4. Chatbot built-in commands (/help, /files, /errors, /retest, /run)
        for cmd_text in ("/help", "/files", "/errors", "/retest", "/run"):
            rc = client.post(f"/api/projects/{pid}/chat", json={"message": cmd_text})
            assert rc.status_code == 200
            assert rc.get_json()["ok"] is True

        # 5. Chat history persisted & clearable
        rh = client.get(f"/api/projects/{pid}/chat")
        assert rh.status_code == 200
        assert len(rh.get_json()) == 10  # 5 user + 5 assistant

        r_del = client.delete(f"/api/projects/{pid}/chat")
        assert r_del.status_code == 200
        assert client.get(f"/api/projects/{pid}/chat").get_json() == []
    finally:
        delete_project_files(pid)
        models.delete_project(pid)


def test_chat_natural_language_edit_and_retest(client, monkeypatch):
    """Natural-language chat request applies file edit and automatically re-runs tests."""
    from database import models
    from database.db import init_db
    from tools.file_manager import create_file, read_file, delete_project_files

    init_db()
    pid = models.create_project("Chat NL Edit", "Flask app", "python")
    try:
        create_file(
            f"{pid}/app.py",
            "from flask import Flask, jsonify\n"
            "app = Flask(__name__)\n"
            "@app.route('/health')\n"
            "def health(): return jsonify({'status': 'bad'})\n",
        )
        create_file(
            f"{pid}/tests/test_app.py",
            "from app import app\n"
            "def test_health():\n"
            "    assert app.test_client().get('/health').get_json()['status'] == 'ok'\n",
        )

        # Mock GeminiClient in agents.llm_client so no external API call is made
        class MockLLM:
            def chat(self, *args, **kwargs):
                return json.dumps({
                    "reply": "Updated `/health` to return `'ok'`.",
                    "action": "rerun_tests",
                    "edits": [{
                        "file": "app.py",
                        "description": "Return status ok from /health",
                        "content": (
                            "from flask import Flask, jsonify\n"
                            "app = Flask(__name__)\n"
                            "@app.route('/health')\n"
                            "def health(): return jsonify({'status': 'ok'})\n"
                        ),
                    }],
                })

            def parse_json(self, text):
                return json.loads(text)

        import agents.llm_client as llm_mod
        monkeypatch.setattr(llm_mod, "GeminiClient", MockLLM)
        monkeypatch.setattr(Config, "GROQ_API_KEY", "test-key")

        r = client.post(
            f"/api/projects/{pid}/chat",
            json={"message": "Fix /health to return ok and re-test"},
        )
        assert r.status_code == 200
        data = r.get_json()
        assert data["ok"] is True
        assert data["metadata"]["all_passed"] is True
        assert len(data["metadata"]["edited_files"]) == 1
        assert "'ok'" in read_file(f"{pid}/app.py")["content"]
    finally:
        delete_project_files(pid)
        models.delete_project(pid)
