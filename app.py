"""
DevSquad AI - Flask Application Entry Point
Multi-Agent Software Development Ecosystem
"""
import json
import logging
import threading
import io
import time
from pathlib import Path
from collections import defaultdict
from dotenv import load_dotenv

load_dotenv(override=True)

from flask import (Flask, request, jsonify, render_template,
                   Response, stream_with_context, send_file)
from flask_cors import CORS

from config import Config
from database.db import init_db
from database import models
from orchestrator.workflow_engine import WorkflowEngine
from tools.file_manager import (read_file, list_files, list_project_files,
                                 export_project_zip, delete_project_files)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config["SECRET_KEY"] = Config.SECRET_KEY
CORS(app)

# ── Persistent event buffer (never drops events) ───────────────────────────
# Maps project_id -> list of events (all ever fired)
_event_log: dict[str, list] = defaultdict(list)
_event_log_lock = threading.Lock()

# Per-project subscriber lists for SSE push
_subscribers: dict[str, list] = defaultdict(list)
_subscribers_lock = threading.Lock()


def _make_event_callback(project_id: str):
    """
    Returns a callback that:
    1. Appends the event to the persistent log (so late-connecting SSE clients
       can replay missed events)
    2. Pushes to all currently connected SSE subscribers
    """
    def callback(event: dict):
        event["_ts"] = time.time()
        with _event_log_lock:
            _event_log[project_id].append(event)
        # Push to all live subscribers
        with _subscribers_lock:
            dead = []
            for sub in _subscribers.get(project_id, []):
                try:
                    sub.append(event)
                except Exception:
                    dead.append(sub)
            if dead:
                for d in dead:
                    try:
                        _subscribers[project_id].remove(d)
                    except ValueError:
                        pass
    return callback


# ── Startup ────────────────────────────────────────────────────────────────

with app.app_context():
    errors = Config.validate()
    for e in errors:
        logger.warning("Config: %s", e)
    init_db()
    logger.info("DevSquad AI started on port %d (model: %s)",
                Config.PORT, Config.GROQ_MODEL)


# ── Frontend ───────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


# ── Projects ───────────────────────────────────────────────────────────────

@app.route("/api/projects", methods=["GET"])
def list_projects():
    return jsonify(models.list_projects())


@app.route("/api/projects", methods=["POST"])
def create_project():
    data = request.get_json(force=True, silent=True) or {}
    name = str(data.get("name", "")).strip()
    description = str(data.get("description", "")).strip()
    language = str(data.get("language", "python")).strip() or "python"

    if not name:
        return jsonify({"error": "Project name required"}), 400
    if not description:
        return jsonify({"error": "Project description required"}), 400
    if not Config.GROQ_API_KEY:
        return jsonify({"error": "GROQ_API_KEY not configured. Add it to .env file."}), 503

    project_id = models.create_project(name, description, language)
    return jsonify({"project_id": project_id, "name": name, "status": "created"}), 201


@app.route("/api/projects/<project_id>", methods=["GET"])
def get_project(project_id: str):
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404
    return jsonify(project)


@app.route("/api/projects/<project_id>", methods=["DELETE"])
def delete_project(project_id: str):
    models.delete_project(project_id)
    delete_project_files(project_id)
    with _event_log_lock:
        _event_log.pop(project_id, None)
    with _subscribers_lock:
        _subscribers.pop(project_id, None)
    return jsonify({"ok": True})


@app.route("/api/projects/<project_id>/start", methods=["POST"])
def start_project(project_id: str):
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404

    if project["status"] in ("running", "awaiting_approval", "completed"):
        return jsonify({"error": f"Project is already {project['status']}"}), 409

    # Clear old event log for fresh start
    with _event_log_lock:
        _event_log[project_id] = []

    callback = _make_event_callback(project_id)
    engine = WorkflowEngine(event_callback=callback)
    result = engine.start_project(project_id)
    return jsonify(result)


@app.route("/api/projects/<project_id>/approve", methods=["POST"])
def approve_checkpoint(project_id: str):
    data = request.get_json(force=True, silent=True) or {}
    notes = data.get("notes", "")

    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404

    checkpoint = models.get_pending_checkpoint(project_id)
    if not checkpoint:
        return jsonify({"error": "No pending checkpoint found"}), 404

    models.approve_checkpoint(checkpoint["id"], notes)

    callback = _make_event_callback(project_id)
    engine = WorkflowEngine(event_callback=callback)

    wf_state = project["workflow_state"]
    if wf_state == "awaiting_requirements_approval":
        engine.resume_after_requirements(project_id)
    elif wf_state == "awaiting_design_approval":
        engine.resume_after_design(project_id)
    else:
        return jsonify({"error": f"No resume handler for state: {wf_state}"}), 400

    return jsonify({"ok": True, "checkpoint": checkpoint["checkpoint_name"],
                    "message": "Workflow resumed."})


@app.route("/api/projects/<project_id>/reject", methods=["POST"])
def reject_checkpoint(project_id: str):
    data = request.get_json(force=True, silent=True) or {}
    notes = data.get("notes", "")

    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404

    checkpoint = models.get_pending_checkpoint(project_id)
    if not checkpoint:
        return jsonify({"error": "No pending checkpoint found"}), 404

    models.reject_checkpoint(checkpoint["id"], notes)
    models.update_project_status(project_id, "rejected", project["workflow_state"])
    return jsonify({"ok": True, "message": "Checkpoint rejected."})


@app.route("/api/projects/<project_id>/cancel", methods=["POST"])
def cancel_project(project_id: str):
    models.update_project_status(project_id, "cancelled", "cancelled")
    return jsonify({"ok": True})


# ── Polling endpoint (primary update mechanism) ────────────────────────────

@app.route("/api/projects/<project_id>/poll", methods=["GET"])
def poll_project(project_id: str):
    """
    Returns the full current project state in one call.
    The JS frontend polls this every 2 seconds instead of relying on SSE alone.
    """
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404

    logs = models.get_agent_logs(project_id, limit=50)
    tasks = models.get_agent_tasks(project_id)
    test_result = models.get_latest_test_result(project_id)
    checkpoint = models.get_pending_checkpoint(project_id)
    debug_history = models.get_debug_history(project_id)

    return jsonify({
        "project": dict(project),
        "logs": logs,
        "tasks": tasks,
        "test_result": dict(test_result) if test_result else None,
        "pending_checkpoint": dict(checkpoint) if checkpoint else None,
        "debug_history": debug_history,
    })


# ── SSE (secondary, for real-time push when connected) ────────────────────

@app.route("/api/projects/<project_id>/events")
def project_events(project_id: str):
    """
    SSE stream. Replays all buffered events first, then streams new ones.
    """
    # Create a local list that the callback will append to
    local_buf = []

    with _subscribers_lock:
        _subscribers[project_id].append(local_buf)

    def cleanup():
        with _subscribers_lock:
            try:
                _subscribers[project_id].remove(local_buf)
            except (ValueError, KeyError):
                pass

    def generate():
        try:
            # 1. Send current project state
            project = models.get_project(project_id)
            if project:
                yield f"data: {json.dumps({'type': 'init', 'project': dict(project)})}\n\n"

            # 2. Replay all events that already happened
            with _event_log_lock:
                past = list(_event_log.get(project_id, []))
            for ev in past:
                yield f"data: {json.dumps(ev)}\n\n"

            # 3. Stream new events as they arrive
            last_check = time.time()
            while True:
                time.sleep(0.3)
                # Drain local_buf
                while local_buf:
                    ev = local_buf.pop(0)
                    yield f"data: {json.dumps(ev)}\n\n"
                # Heartbeat every 20s
                if time.time() - last_check > 20:
                    yield 'data: {"type":"heartbeat"}\n\n'
                    last_check = time.time()
        finally:
            cleanup()

    class CleanupResponse(Response):
        def close(self):
            cleanup()
            super().close()

    return CleanupResponse(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        }
    )


# ── Artifacts ──────────────────────────────────────────────────────────────

@app.route("/api/projects/<project_id>/artifacts", methods=["GET"])
def get_artifacts(project_id: str):
    artifact_type = request.args.get("type")
    arts = (models.get_artifacts_by_type(project_id, artifact_type)
            if artifact_type else models.get_all_artifacts(project_id))
    return jsonify(arts)


@app.route("/api/projects/<project_id>/artifacts/<name>", methods=["GET"])
def get_artifact(project_id: str, name: str):
    art = models.get_artifact(project_id, name)
    if not art:
        return jsonify({"error": "Artifact not found"}), 404
    return jsonify(art)


# ── Logs / Tasks ───────────────────────────────────────────────────────────

@app.route("/api/projects/<project_id>/logs", methods=["GET"])
def get_logs(project_id: str):
    agent = request.args.get("agent")
    try:
        limit = max(1, min(int(request.args.get("limit", 200)), 1000))
    except (TypeError, ValueError):
        limit = 200
    return jsonify(models.get_agent_logs(project_id, agent, limit))


@app.route("/api/projects/<project_id>/tasks", methods=["GET"])
def get_agent_tasks(project_id: str):
    return jsonify(models.get_agent_tasks(project_id))


# ── Test Results ───────────────────────────────────────────────────────────

@app.route("/api/projects/<project_id>/tests", methods=["GET"])
def get_test_results(project_id: str):
    return jsonify(models.get_all_test_results(project_id))


@app.route("/api/projects/<project_id>/tests/latest", methods=["GET"])
def get_latest_test(project_id: str):
    result = models.get_latest_test_result(project_id)
    if not result:
        return jsonify({"error": "No test results"}), 404
    return jsonify(result)


@app.route("/api/projects/<project_id>/tests/report", methods=["GET"])
def get_test_report(project_id: str):
    art = models.get_artifact(project_id, "test_report.html")
    if not art:
        return "<h2>No test report available yet.</h2>", 404
    return art["content"], 200, {"Content-Type": "text/html"}


@app.route("/api/projects/<project_id>/tests/rerun", methods=["POST"])
def rerun_tests(project_id: str):
    from agents.chat_assistant import rerun_project_tests
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404
    data = request.get_json(force=True, silent=True) or {}
    regenerate = bool(data.get("regenerate", False))
    callback = _make_event_callback(project_id)
    res = rerun_project_tests(project_id, regenerate=regenerate, event_callback=callback)
    if not res.get("ok"):
        return jsonify({"error": res.get("error", "Test re-run failed")}), 400
    return jsonify(res)


@app.route("/api/projects/<project_id>/tests/autofix", methods=["POST"])
def autofix_tests(project_id: str):
    from agents.chat_assistant import autofix_and_retest
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404
    callback = _make_event_callback(project_id)
    res = autofix_and_retest(project_id, event_callback=callback)
    if not res.get("ok"):
        return jsonify({"error": res.get("error", "Auto-fix failed")}), 400
    return jsonify(res)


@app.route("/api/projects/<project_id>/errors", methods=["GET"])
def project_errors(project_id: str):
    from agents.chat_assistant import check_project_errors
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404
    return jsonify(check_project_errors(project_id))


@app.route("/api/projects/<project_id>/run", methods=["POST"])
def run_project_app(project_id: str):
    from agents.chat_assistant import run_project_smoke
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404
    data = request.get_json(force=True, silent=True) or {}
    target_file = data.get("file")
    return jsonify(run_project_smoke(project_id, target_file))


# ── Project Chatbot ────────────────────────────────────────────────────────

@app.route("/api/projects/<project_id>/chat", methods=["GET"])
def get_project_chat(project_id: str):
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404
    return jsonify(models.get_chat_messages(project_id))


@app.route("/api/projects/<project_id>/chat", methods=["POST"])
def post_project_chat(project_id: str):
    from agents.chat_assistant import ProjectChatAssistant
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404
    data = request.get_json(force=True, silent=True) or {}
    message = str(data.get("message", "")).strip()
    if not message:
        return jsonify({"error": "message required"}), 400
    callback = _make_event_callback(project_id)
    assistant = ProjectChatAssistant()
    res = assistant.handle_message(project_id, message, event_callback=callback)
    if not res.get("ok"):
        return jsonify({"error": res.get("error", "Chat error")}), 400
    return jsonify(res)


@app.route("/api/projects/<project_id>/chat", methods=["DELETE"])
def clear_project_chat(project_id: str):
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404
    models.clear_chat_messages(project_id)
    return jsonify({"ok": True})


# ── Debug ──────────────────────────────────────────────────────────────────

@app.route("/api/projects/<project_id>/debug", methods=["GET"])
def get_debug_history(project_id: str):
    return jsonify(models.get_debug_history(project_id))


# ── Checkpoints ────────────────────────────────────────────────────────────

@app.route("/api/projects/<project_id>/checkpoints", methods=["GET"])
def get_checkpoints(project_id: str):
    return jsonify(models.get_checkpoints(project_id))


# ── File Operations ────────────────────────────────────────────────────────

def _is_within_project(project_id: str, rel_path: str) -> bool:
    if not project_id or "/" in project_id or "\\" in project_id or project_id in (".", ".."):
        return False
    workspace = Config.WORKSPACE_DIR.resolve()
    proj_dir = (workspace / project_id).resolve()
    target = (proj_dir / rel_path).resolve()
    return proj_dir.is_relative_to(workspace) and target.is_relative_to(proj_dir)


@app.route("/api/projects/<project_id>/files", methods=["GET"])
def project_files(project_id: str):
    return jsonify(list_project_files(project_id))


@app.route("/api/projects/<project_id>/files/read", methods=["GET"])
def read_project_file(project_id: str):
    path = request.args.get("path", "")
    if not path:
        return jsonify({"error": "path required"}), 400
    if not _is_within_project(project_id, path):
        return jsonify({"success": False, "error": "Invalid path"}), 403
    return jsonify(read_file(f"{project_id}/{path}"))


@app.route("/api/projects/<project_id>/files/save", methods=["POST"])
def save_project_file(project_id: str):
    from tools.file_manager import edit_file
    data = request.get_json(force=True, silent=True) or {}
    path = data.get("path", "")
    content = data.get("content", "")
    if not path:
        return jsonify({"error": "path required"}), 400
    if not _is_within_project(project_id, path):
        return jsonify({"success": False, "error": "Invalid path"}), 403
    return jsonify(edit_file(f"{project_id}/{path}", content))


# ── Export ─────────────────────────────────────────────────────────────────

@app.route("/api/projects/<project_id>/export", methods=["GET"])
def export_project(project_id: str):
    project = models.get_project(project_id)
    if not project:
        return jsonify({"error": "Project not found"}), 404
    zip_bytes = export_project_zip(project_id)
    if not zip_bytes:
        return jsonify({"error": "No files to export"}), 404
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_"
                        for c in project["name"])
    return send_file(io.BytesIO(zip_bytes), mimetype="application/zip",
                     as_attachment=True, download_name=f"{safe_name}.zip")


# ── Run single phase ───────────────────────────────────────────────────────

@app.route("/api/projects/<project_id>/run_phase", methods=["POST"])
def run_single_phase(project_id: str):
    data = request.get_json(force=True, silent=True) or {}
    phase = data.get("phase", "")
    context = data.get("context", {})
    valid = ["requirements", "design", "development",
             "testing", "debugging", "documentation"]
    if phase not in valid:
        return jsonify({"error": f"Invalid phase. Valid: {valid}"}), 400
    callback = _make_event_callback(project_id)
    engine = WorkflowEngine(event_callback=callback)
    threading.Thread(target=engine.run_phase,
                     args=(project_id, phase, context), daemon=True).start()
    return jsonify({"ok": True, "phase": phase})


# ── Summary / Plan ─────────────────────────────────────────────────────────

@app.route("/api/projects/<project_id>/summary", methods=["GET"])
def project_summary(project_id: str):
    from agents.project_manager import ProjectManagerAgent
    pm = ProjectManagerAgent.__new__(ProjectManagerAgent)
    pm._on_event = None
    return jsonify(pm.summarize_progress(project_id))


@app.route("/api/projects/<project_id>/plan", methods=["GET"])
def project_plan(project_id: str):
    art = models.get_artifact(project_id, "execution_plan.json")
    if not art:
        return jsonify({"error": "No plan yet"}), 404
    return jsonify({"plan": json.loads(art["content"])})


# ── Health ─────────────────────────────────────────────────────────────────

@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "groq_configured": bool(Config.GROQ_API_KEY),
        "model": Config.GROQ_MODEL,
        "workspace": str(Config.WORKSPACE_DIR),
        "max_debug_cycles": Config.MAX_DEBUG_CYCLES,
    })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=Config.PORT, debug=Config.DEBUG, threaded=True)
