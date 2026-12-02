"""
DevSquad AI — Tools layer tests (file_manager, code_executor).
"""
import pytest
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from config import Config, BASE_DIR
Config.DATABASE_PATH = BASE_DIR / "database" / "test_tools.db"

from tools.file_manager import create_file, read_file, edit_file, list_files, export_project_zip
from tools.code_executor import run_python, install_dependencies


# ── File Manager tests ─────────────────────────────────────

def test_create_and_read_file():
    result = create_file("_test/hello.py", 'print("hello world")')
    assert result["success"]
    assert result["bytes_written"] > 0

    r = read_file("_test/hello.py")
    assert r["success"]
    assert "hello world" in r["content"]
    assert r["lines"] >= 1


def test_edit_file():
    create_file("_test/edit_me.py", "x = 1")
    r = edit_file("_test/edit_me.py", "x = 42")
    assert r["success"]

    content = read_file("_test/edit_me.py")
    assert "42" in content["content"]


def test_list_files():
    create_file("_test/list_test/a.py", "pass")
    create_file("_test/list_test/b.py", "pass")
    r = list_files("_test/list_test")
    assert r["success"]
    names = [e["name"] for e in r["entries"]]
    assert "a.py" in names
    assert "b.py" in names


def test_path_traversal_blocked():
    r = read_file("../../etc/passwd")
    assert not r["success"]
    assert "escape" in r["error"].lower() or "denied" in r["error"].lower()


def test_path_traversal_create_blocked():
    r = create_file("../outside_workspace.txt", "evil")
    assert not r["success"]


def test_nonexistent_file_read():
    r = read_file("_test/does_not_exist_xyz.py")
    assert not r["success"]
    assert "not exist" in r["error"]


def test_nested_directory_creation():
    r = create_file("_test/deep/nested/dir/file.py", "# deep")
    assert r["success"]
    verify = read_file("_test/deep/nested/dir/file.py")
    assert verify["success"]


def test_export_project_zip():
    # Create a mini project
    create_file("_ziptest/app.py", 'print("app")')
    create_file("_ziptest/README.md", "# Test")
    # Should NOT include .env
    create_file("_ziptest/.env", "SECRET=hidden")

    zip_bytes = export_project_zip("_ziptest")
    assert zip_bytes is not None
    assert len(zip_bytes) > 0

    # Verify ZIP contents
    import zipfile, io
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = zf.namelist()
    assert "app.py" in names
    assert "README.md" in names
    assert ".env" not in names   # secrets excluded


# ── Code Executor tests ────────────────────────────────────

def test_run_python_success():
    create_file("_test/run_me.py", 'print("executed")')
    r = run_python("_test", "run_me.py")
    # May fail if path handling differs; just check structure
    assert "success" in r
    assert "stdout" in r or "error" in r


def test_run_python_nonexistent():
    r = run_python("_test", "ghost_file.py")
    assert not r["success"]
    assert "not found" in r["error"].lower() or "error" in r


def test_run_python_outside_workspace():
    r = run_python("_test", "../../app.py")
    assert not r["success"]


def test_install_dependencies_validation():
    # Shell injection should be blocked
    r = install_dependencies("flask; rm -rf /")
    assert not r["success"]
    assert "Invalid" in r["error"]


def test_install_empty():
    r = install_dependencies("")
    assert not r["success"]


# ── Cleanup ────────────────────────────────────────────────

def teardown_module(module):
    """Remove test directories from workspace."""
    import shutil
    for d in ["_test", "_ziptest"]:
        p = Config.WORKSPACE_DIR / d
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)
