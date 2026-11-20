from pathlib import Path

import pytest

from automation_fabric.local_workspace import _index, _read_text, _safe_relative


def test_local_index_only_includes_supported_text_files_and_skips_secrets(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hello')", encoding="utf-8")
    (tmp_path / "README.md").write_text("# project", encoding="utf-8")
    (tmp_path / ".env").write_text("API_KEY=never-read", encoding="utf-8")
    (tmp_path / "credentials.json").write_text("{}", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.js").write_text("secret dependency", encoding="utf-8")

    results = _index(tmp_path, limit=50)
    paths = {item["path"] for item in results}

    assert paths == {"README.md", "src/main.py"}
    assert all("score" in item and "size_bytes" in item for item in results)


def test_local_index_scores_matching_paths_first(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "auth_service.py").write_text("def login(): pass", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "readme.md").write_text("Project guide", encoding="utf-8")

    results = _index(tmp_path, query="auth login", limit=20)
    assert results[0]["path"] == "src/auth_service.py"


def test_local_reads_reject_parent_traversal_and_binary_content(tmp_path):
    (tmp_path / "source.py").write_text("print(1)", encoding="utf-8")
    (tmp_path / "image.png").write_bytes(b"\x89PNG\x00binary")

    with pytest.raises(ValueError):
        _safe_relative(tmp_path, "../outside.py")

    with pytest.raises(ValueError):
        _read_text(tmp_path / "image.png", 100)

    assert _read_text(tmp_path / "source.py", 100) == "print(1)"


def test_local_safe_relative_rejects_symlinks(tmp_path):
    target = tmp_path / "target.py"
    target.write_text("print(1)", encoding="utf-8")
    link = tmp_path / "linked.py"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available on this test host.")

    with pytest.raises(ValueError):
        _safe_relative(tmp_path, "linked.py")
