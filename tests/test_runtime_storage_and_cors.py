from fastapi.testclient import TestClient

from revela_platform.fastapi_app import app
from services import productivity_service


def test_productivity_storage_falls_back_when_configured_path_is_unavailable(monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("occupied", encoding="utf-8")
    fallback_parent = tmp_path / "runtime-temp"

    monkeypatch.setenv("REVELAAI_PRODUCTIVITY_DIR", str(blocker / "revelaai"))
    monkeypatch.setattr(productivity_service.tempfile, "gettempdir", lambda: str(fallback_parent))

    root = productivity_service.storage_root()

    assert root == fallback_parent / "revelaai-productivity"
    assert root.is_dir()


def test_ai_post_preflight_is_handled_by_cors_middleware():
    response = TestClient(app).options(
        "/ai",
        headers={
            "Origin": "https://revelacode.co.ke",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://revelacode.co.ke"
    assert "POST" in response.headers["access-control-allow-methods"]


def test_ai_endpoint_accepts_plain_options_probe():
    response = TestClient(app).options("/ai")

    assert response.status_code == 204
    assert response.headers["allow"] == "POST, OPTIONS"
