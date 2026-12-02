"""
DevSquad AI - SQLite Database Connection
Provides thread-safe per-thread connections.
"""
import sqlite3
import threading
from pathlib import Path
from config import Config

_local = threading.local()


def get_connection() -> sqlite3.Connection:
    """Return a per-thread SQLite connection."""
    db_path = Config.DATABASE_PATH
    if (
        not hasattr(_local, "conn")
        or _local.conn is None
        or getattr(_local, "db_path", None) != db_path
    ):
        if hasattr(_local, "conn") and _local.conn is not None:
            _local.conn.close()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn = conn
        _local.db_path = db_path
    return _local.conn


def close_connection():
    if hasattr(_local, "conn") and _local.conn:
        _local.conn.close()
        _local.conn = None
        _local.db_path = None


def init_db():
    """Create all DevSquad AI tables."""
    conn = get_connection()
    conn.executescript("""
        -- Projects
        CREATE TABLE IF NOT EXISTS projects (
            id              TEXT PRIMARY KEY,
            name            TEXT NOT NULL,
            description     TEXT NOT NULL,
            language        TEXT NOT NULL DEFAULT 'python',
            status          TEXT NOT NULL DEFAULT 'created',
            workflow_state  TEXT NOT NULL DEFAULT 'init',
            debug_cycles    INTEGER NOT NULL DEFAULT 0,
            created_at      TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
        );

        -- Agent tasks — one row per agent execution
        CREATE TABLE IF NOT EXISTS agent_tasks (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            agent_name      TEXT NOT NULL,
            task_type       TEXT NOT NULL,
            status          TEXT NOT NULL DEFAULT 'pending',
            input_data      TEXT,
            output_data     TEXT,
            error_message   TEXT,
            started_at      TEXT,
            completed_at    TEXT,
            created_at      TEXT NOT NULL DEFAULT (datetime('now'))
        );

        -- Agent activity log (fine-grained events)
        CREATE TABLE IF NOT EXISTS agent_logs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            agent_name      TEXT NOT NULL,
            level           TEXT NOT NULL DEFAULT 'info',
            message         TEXT NOT NULL,
            created_at      TEXT NOT NULL DEFAULT (datetime('now'))
        );

        -- Generated artifacts (SRS, design docs, code files, reports)
        CREATE TABLE IF NOT EXISTS artifacts (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            agent_name      TEXT NOT NULL,
            artifact_type   TEXT NOT NULL,
            artifact_name   TEXT NOT NULL,
            content         TEXT NOT NULL,
            file_path       TEXT,
            created_at      TEXT NOT NULL DEFAULT (datetime('now'))
        );

        -- Test results
        CREATE TABLE IF NOT EXISTS test_results (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            cycle           INTEGER NOT NULL DEFAULT 1,
            total           INTEGER NOT NULL DEFAULT 0,
            passed          INTEGER NOT NULL DEFAULT 0,
            failed          INTEGER NOT NULL DEFAULT 0,
            errors          INTEGER NOT NULL DEFAULT 0,
            output          TEXT,
            report_html     TEXT,
            created_at      TEXT NOT NULL DEFAULT (datetime('now'))
        );

        -- Debugging history
        CREATE TABLE IF NOT EXISTS debug_history (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            cycle           INTEGER NOT NULL DEFAULT 1,
            error_analysis  TEXT,
            fixes_applied   TEXT,
            success         INTEGER NOT NULL DEFAULT 0,
            created_at      TEXT NOT NULL DEFAULT (datetime('now'))
        );

        -- Workflow checkpoints (approval gates)
        CREATE TABLE IF NOT EXISTS workflow_checkpoints (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            checkpoint_name TEXT NOT NULL,
            status          TEXT NOT NULL DEFAULT 'pending',
            user_notes      TEXT,
            created_at      TEXT NOT NULL DEFAULT (datetime('now')),
            approved_at     TEXT
        );

        -- Project assistant chat messages
        CREATE TABLE IF NOT EXISTS chat_messages (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            role            TEXT NOT NULL,
            message         TEXT NOT NULL,
            metadata        TEXT,
            created_at      TEXT NOT NULL DEFAULT (datetime('now'))
        );
    """)
    conn.commit()
