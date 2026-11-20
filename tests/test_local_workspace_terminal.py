from pathlib import Path

import pytest

from automation_fabric.local_workspace import run_safe_local_command


def test_safe_terminal_supports_project_inspection_and_static_validation(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
    (tmp_path / "src" / "config.json").write_text('{"enabled": true}', encoding="utf-8")

    assert run_safe_local_command(tmp_path, "pwd")["output"] == str(tmp_path.resolve())
    assert "src/" in run_safe_local_command(tmp_path, "ls")["output"]
    assert "src/main.py" in run_safe_local_command(tmp_path, "find")["output"]
    assert "return 42" in run_safe_local_command(tmp_path, "cat src/main.py")["output"]
    assert "2:    return 42" in run_safe_local_command(tmp_path, "grep return src/main.py")["output"]
    assert run_safe_local_command(tmp_path, "validate src/main.py")["status"] == "valid"
    assert run_safe_local_command(tmp_path, "validate src/config.json")["status"] == "unavailable"


def test_safe_terminal_rejects_shell_commands_and_parent_paths(tmp_path):
    with pytest.raises(ValueError, match="Unsupported command"):
        run_safe_local_command(tmp_path, "python -c \"print(1)\"")
    with pytest.raises(ValueError):
        run_safe_local_command(tmp_path, "cat ../outside.py")
    assert "no shell" in run_safe_local_command(tmp_path, "help")["output"].lower()
