import pytest

from ai.gemini_tool_gateway import gemini_tool_declarations, is_gateway_tool
from ai.workspace_tool_adapters import WORKSPACE_TOOL_DECLARATIONS, required_tool_names


def test_workspace_artifact_tools_are_registered_as_native_gemini_functions():
    declarations = gemini_tool_declarations()
    names = {item["name"] for item in declarations}
    expected = {
        "revelaai_export_artifact",
        "revelaai_generate_image",
        "revelaai_create_web_project",
        "revelaai_create_zip",
        "revelaai_propose_local_project_changes",
    }
    assert expected.issubset(names)
    assert all(is_gateway_tool(name) for name in expected)
    assert len({item["name"] for item in declarations}) == len(declarations)


def test_explicit_artifact_intents_force_the_matching_tool_only():
    assert required_tool_names("Please create a PowerPoint presentation about RevelaAI") == ["revelaai_export_artifact"]
    assert required_tool_names("Generate a new image of an East African farm", "image_generation") == ["revelaai_generate_image"]
    assert required_tool_names("Build a responsive website for a school") == ["revelaai_create_web_project"]
    assert required_tool_names("Package these project files into a ZIP archive") == ["revelaai_create_zip"]
    assert required_tool_names("What is a PowerPoint presentation?") == []

    image_tool = next(item for item in WORKSPACE_TOOL_DECLARATIONS if item["name"] == "revelaai_generate_image")
    assert "flux" in image_tool["parameters"]["properties"]["model"]["enum"]


def test_tool_declarations_are_native_schemas_not_system_prompt_text():
    export = next(item for item in WORKSPACE_TOOL_DECLARATIONS if item["name"] == "revelaai_export_artifact")
    assert export["parameters"]["type"] == "object"
    assert "slides" in export["parameters"]["properties"]
    assert "sections" in export["parameters"]["properties"]
    assert "sheets" in export["parameters"]["properties"]



def test_local_project_edits_are_forced_only_when_local_context_is_available():
    assert required_tool_names(
        "Fix the login component and update its API handling",
        local_workspace_available=True,
    ) == ["revelaai_propose_local_project_changes"]
    assert required_tool_names(
        "Fix the login component and update its API handling",
        local_workspace_available=False,
    ) == []
    assert required_tool_names(
        "Create a PowerPoint about my project",
        local_workspace_available=True,
    ) == ["revelaai_export_artifact"]


def test_local_project_proposals_are_bounded_and_reject_unsafe_paths():
    from ai.workspace_tool_adapters import _validate_local_change_proposal

    result = _validate_local_change_proposal({
        "title": "Fix login",
        "summary": "Fix the token refresh bug.",
        "files": [{"path": "src/auth.js", "content": "export function login() {}", "reason": "Replace broken login flow."}],
    })
    assert result["requires_user_approval"] is True
    assert result["applied"] is False
    assert result["files"][0]["sha256"]

    for unsafe in ("../outside.js", ".env", "config/secrets.json", "C:/Windows/system.ini"):
        with pytest.raises(ValueError):
            _validate_local_change_proposal({
                "title": "Unsafe",
                "summary": "No",
                "files": [{"path": unsafe, "content": "x"}],
            })
