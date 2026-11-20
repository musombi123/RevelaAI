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
