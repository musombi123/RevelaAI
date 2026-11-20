import pytest

from services.ai_service import detect_capability, is_presentation_export_request


def test_presentation_brief_with_image_generation_slide_is_not_an_image_request():
    prompt = """Create a complete, professional, eight-slide PowerPoint presentation titled "Meet RevelaAI — The Intelligence Behind the RevelaCode Ecosystem."\n\nSlides:\n1. Title: Meet RevelaAI.\n2. Problem: fragmented digital tools and disconnected intelligence.\n3. Vision: one intelligent ecosystem connecting people, businesses and institutions.\n4. Ecosystem hubs: Biashara, Shamba, Elimu, Faith and Jumuiya.\n5. Capabilities: AI reasoning, research, document generation, image generation and software engineering.\n6. Architecture: Gemini intelligence, native tool orchestration, secure APIs, local-first workspace and filesystem-based artifact delivery.\n7. Why RevelaAI: accessibility, productivity, contextual intelligence and human-centred innovation.\n8. Closing: CODE. INNOVATE. TRANSFORM.\n\nCreate an editable PPTX and a PDF preview. Use native PowerPoint layouts and diagrams; do not generate a separate image."""

    assert is_presentation_export_request(prompt) is True
    assert detect_capability(prompt, intent="image_generation") == "text"


def test_a_cover_image_request_for_a_presentation_remains_image_generation():
    prompt = "Create a cover image for a presentation about RevelaAI."

    assert is_presentation_export_request(prompt) is False
    assert detect_capability(prompt) == "image_generation"


def test_standalone_image_request_remains_image_generation():
    assert detect_capability("Create an image of a Kenyan farmer using a tablet.") == "image_generation"


def test_standalone_powerpoint_request_is_recognised_as_presentation_content():
    assert is_presentation_export_request("Prepare a PowerPoint presentation for the leadership team.") is True
