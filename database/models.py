"""
DevSquad AI - Database Model Helpers
All reads and writes go through these functions.
"""
import json
import uuid
from datetime import datetime
from database.db import get_connection


# ── Projects ──────────────────────────────────────────────────────────────────

def create_project(name: str, description: str, language: str = "python") -> str:
    pid = str(uuid.uuid4())
    conn = get_connection()
    conn.execute(
        "INSERT INTO projects (id, name, description, language) VALUES (?, ?, ?, ?)",
        (pid, name, description, language)
    )
    conn.commit()
    return pid


def get_project(project_id: str) -> dict | None:
    conn = get_connection()
    row = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    return dict(row) if row else None


def list_projects() -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM projects ORDER BY updated_at DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def update_project_status(project_id: str, status: str, workflow_state: str = None):
    conn = get_connection()
    if workflow_state:
        conn.execute(
            "UPDATE projects SET status=?, workflow_state=?, updated_at=datetime('now') WHERE id=?",
            (status, workflow_state, project_id)
        )
    else:
        conn.execute(
            "UPDATE projects SET status=?, updated_at=datetime('now') WHERE id=?",
            (status, project_id)
        )
    conn.commit()


def increment_debug_cycle(project_id: str):
    conn = get_connection()
    conn.execute(
        "UPDATE projects SET debug_cycles=debug_cycles+1, updated_at=datetime('now') WHERE id=?",
        (project_id,)
    )
    conn.commit()


def delete_project(project_id: str):
    conn = get_connection()
    conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
    conn.commit()


# ── Agent Tasks ───────────────────────────────────────────────────────────────

def create_agent_task(project_id: str, agent_name: str, task_type: str,
                      input_data: dict = None) -> int:
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO agent_tasks
           (project_id, agent_name, task_type, status, input_data)
           VALUES (?, ?, ?, 'running', ?)""",
        (project_id, agent_name, task_type,
         json.dumps(input_data) if input_data else None)
    )
    conn.commit()
    return cur.lastrowid


def complete_agent_task(task_id: int, output_data: dict, status: str = "completed"):
    conn = get_connection()
    conn.execute(
        """UPDATE agent_tasks
           SET status=?, output_data=?, completed_at=datetime('now')
           WHERE id=?""",
        (status, json.dumps(output_data), task_id)
    )
    conn.commit()


def fail_agent_task(task_id: int, error: str):
    conn = get_connection()
    conn.execute(
        """UPDATE agent_tasks
           SET status='failed', error_message=?, completed_at=datetime('now')
           WHERE id=?""",
        (error, task_id)
    )
    conn.commit()


def get_agent_tasks(project_id: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM agent_tasks WHERE project_id=? ORDER BY id",
        (project_id,)
    ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        d["input_data"] = json.loads(d["input_data"]) if d["input_data"] else {}
        d["output_data"] = json.loads(d["output_data"]) if d["output_data"] else {}
        result.append(d)
    return result


def get_latest_agent_task(project_id: str, agent_name: str, task_type: str = None) -> dict | None:
    conn = get_connection()
    if task_type:
        row = conn.execute(
            """SELECT * FROM agent_tasks WHERE project_id=? AND agent_name=? AND task_type=?
               ORDER BY id DESC LIMIT 1""",
            (project_id, agent_name, task_type)
        ).fetchone()
    else:
        row = conn.execute(
            """SELECT * FROM agent_tasks WHERE project_id=? AND agent_name=?
               ORDER BY id DESC LIMIT 1""",
            (project_id, agent_name)
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["input_data"] = json.loads(d["input_data"]) if d["input_data"] else {}
    d["output_data"] = json.loads(d["output_data"]) if d["output_data"] else {}
    return d


# ── Agent Logs ────────────────────────────────────────────────────────────────

def add_agent_log(project_id: str, agent_name: str, message: str, level: str = "info"):
    conn = get_connection()
    conn.execute(
        "INSERT INTO agent_logs (project_id, agent_name, level, message) VALUES (?, ?, ?, ?)",
        (project_id, agent_name, level, message)
    )
    conn.commit()


def get_agent_logs(project_id: str, agent_name: str = None,
                   limit: int = 100) -> list[dict]:
    conn = get_connection()
    if agent_name:
        rows = conn.execute(
            """SELECT * FROM agent_logs WHERE project_id=? AND agent_name=?
               ORDER BY id DESC LIMIT ?""",
            (project_id, agent_name, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM agent_logs WHERE project_id=? ORDER BY id DESC LIMIT ?",
            (project_id, limit)
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


# ── Artifacts ─────────────────────────────────────────────────────────────────

def save_artifact(project_id: str, agent_name: str, artifact_type: str,
                  artifact_name: str, content: str, file_path: str = None) -> int:
    conn = get_connection()
    # Upsert — replace if same project/type/name
    conn.execute(
        """DELETE FROM artifacts
           WHERE project_id=? AND artifact_type=? AND artifact_name=?""",
        (project_id, artifact_type, artifact_name)
    )
    cur = conn.execute(
        """INSERT INTO artifacts
           (project_id, agent_name, artifact_type, artifact_name, content, file_path)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (project_id, agent_name, artifact_type, artifact_name,
         content, file_path)
    )
    conn.commit()
    return cur.lastrowid


def get_artifact(project_id: str, artifact_name: str) -> dict | None:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM artifacts WHERE project_id=? AND artifact_name=? ORDER BY id DESC LIMIT 1",
        (project_id, artifact_name)
    ).fetchone()
    return dict(row) if row else None


def get_artifacts_by_type(project_id: str, artifact_type: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM artifacts WHERE project_id=? AND artifact_type=? ORDER BY id",
        (project_id, artifact_type)
    ).fetchall()
    return [dict(r) for r in rows]


def get_all_artifacts(project_id: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM artifacts WHERE project_id=? ORDER BY id",
        (project_id,)
    ).fetchall()
    return [dict(r) for r in rows]


# ── Test Results ──────────────────────────────────────────────────────────────

def save_test_result(project_id: str, cycle: int, total: int, passed: int,
                     failed: int, errors: int, output: str,
                     report_html: str = None) -> int:
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO test_results
           (project_id, cycle, total, passed, failed, errors, output, report_html)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (project_id, cycle, total, passed, failed, errors, output, report_html)
    )
    conn.commit()
    return cur.lastrowid


def get_latest_test_result(project_id: str) -> dict | None:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM test_results WHERE project_id=? ORDER BY id DESC LIMIT 1",
        (project_id,)
    ).fetchone()
    return dict(row) if row else None


def get_all_test_results(project_id: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM test_results WHERE project_id=? ORDER BY id",
        (project_id,)
    ).fetchall()
    return [dict(r) for r in rows]


# ── Debug History ─────────────────────────────────────────────────────────────

def save_debug_entry(project_id: str, cycle: int, error_analysis: str,
                     fixes_applied: str, success: bool) -> int:
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO debug_history
           (project_id, cycle, error_analysis, fixes_applied, success)
           VALUES (?, ?, ?, ?, ?)""",
        (project_id, cycle, error_analysis, fixes_applied, int(success))
    )
    conn.commit()
    return cur.lastrowid


def get_debug_history(project_id: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM debug_history WHERE project_id=? ORDER BY id",
        (project_id,)
    ).fetchall()
    return [dict(r) for r in rows]


# ── Workflow Checkpoints ──────────────────────────────────────────────────────

def create_checkpoint(project_id: str, checkpoint_name: str) -> int:
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO workflow_checkpoints (project_id, checkpoint_name)
           VALUES (?, ?)""",
        (project_id, checkpoint_name)
    )
    conn.commit()
    return cur.lastrowid


def approve_checkpoint(checkpoint_id: int, notes: str = None):
    conn = get_connection()
    conn.execute(
        """UPDATE workflow_checkpoints
           SET status='approved', user_notes=?, approved_at=datetime('now')
           WHERE id=?""",
        (notes, checkpoint_id)
    )
    conn.commit()


def reject_checkpoint(checkpoint_id: int, notes: str = None):
    conn = get_connection()
    conn.execute(
        """UPDATE workflow_checkpoints
           SET status='rejected', user_notes=?
           WHERE id=?""",
        (notes, checkpoint_id)
    )
    conn.commit()


def get_pending_checkpoint(project_id: str) -> dict | None:
    conn = get_connection()
    row = conn.execute(
        """SELECT * FROM workflow_checkpoints
           WHERE project_id=? AND status='pending'
           ORDER BY id DESC LIMIT 1""",
        (project_id,)
    ).fetchone()
    return dict(row) if row else None


def get_checkpoints(project_id: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM workflow_checkpoints WHERE project_id=? ORDER BY id",
        (project_id,)
    ).fetchall()
    return [dict(r) for r in rows]


# ── Chat Messages ─────────────────────────────────────────────────────────────

def add_chat_message(project_id: str, role: str, message: str,
                     metadata: dict = None) -> int:
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO chat_messages (project_id, role, message, metadata)
           VALUES (?, ?, ?, ?)""",
        (project_id, role, message, json.dumps(metadata) if metadata else None)
    )
    conn.commit()
    return cur.lastrowid


def get_chat_messages(project_id: str, limit: int = 100) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM chat_messages
           WHERE project_id=? ORDER BY id DESC LIMIT ?""",
        (project_id, limit)
    ).fetchall()
    result = []
    for r in reversed(rows):
        d = dict(r)
        d["metadata"] = json.loads(d["metadata"]) if d["metadata"] else {}
        result.append(d)
    return result


def clear_chat_messages(project_id: str):
    conn = get_connection()
    conn.execute("DELETE FROM chat_messages WHERE project_id=?", (project_id,))
    conn.commit()
