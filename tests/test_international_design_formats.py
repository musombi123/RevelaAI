import pytest
from PIL import Image

from services.design_formats import (
    MAX_PIXELS,
    MAX_SIDE_PX,
    make_print_canvas,
    resolve_design_preset,
)
from services import image_service
from services.design_studio import build_design_brief


def test_iso_paper_presets_include_physical_and_pixel_dimensions():
    a4 = resolve_design_preset("A4")
    assert a4["trim_width_mm"] == 210
    assert a4["trim_height_mm"] == 297
    assert a4["width"] == 1240
    assert a4["height"] == 1754
    assert "210 × 297 mm" in a4["size_label"]
    assert "1240 × 1754 px" in a4["size_label"]

    a0 = resolve_design_preset("A0")
    assert a0["width"] <= MAX_SIDE_PX
    assert a0["height"] <= MAX_SIDE_PX
    assert a0["width"] * a0["height"] <= MAX_PIXELS


def test_b_series_envelopes_and_us_sizes_are_registered():
    for preset in ("B0", "B1", "B2", "B3", "B4", "B5", "B6", "C0", "C1", "C2", "C3", "C4", "C5", "C6", "DL", "LETTER", "LEGAL", "TABLOID"):
        result = resolve_design_preset(preset)
        assert result["width"] > 0
        assert result["height"] > 0
        assert result["trim_width_mm"] > 0
        assert result["trim_height_mm"] > 0


def test_social_presets_have_exact_pixel_dimensions():
    assert resolve_design_preset("WHATSAPP_STATUS")["width"] == 1080
    assert resolve_design_preset("YOUTUBE_THUMBNAIL")["height"] == 720
    assert resolve_design_preset("FACEBOOK_COVER")["width"] == 1640
    assert resolve_design_preset("SLIDE_4_3")["width"] == 1440


def test_preset_resolution_is_bounded_and_rejects_unknown_preset():
    with pytest.raises(ValueError, match="supported"):
        resolve_design_preset("NOT_A_REAL_PRESET")
    with pytest.raises(ValueError, match="safe rendering"):
        resolve_design_preset("A0", width=8192, height=8192)


def test_bleed_and_crop_marks_expand_canvas_without_modifying_trim_image():
    original = Image.new("RGB", (300, 200), "white")
    output, metadata = make_print_canvas(original, bleed_mm=3, crop_marks=True, dpi=150)
    assert output.width > original.width
    assert output.height > original.height
    assert metadata["bleed_mm"] == 3
    assert metadata["crop_marks"] is True
    assert metadata["trim_width_px"] == 300
    assert original.size == (300, 200)


def test_image_options_accept_international_preset_and_locale():
    options = image_service.parse_image_options({
        "format_preset": "A4",
        "dpi": 200,
        "bleed_mm": 3,
        "crop_marks": True,
        "language": "ar",
        "text_direction": "rtl",
        "output_format": "svg",
    })
    assert options["format_preset"] == "A4"
    assert options["width"] > 1240
    assert options["height"] > 1754
    assert options["bleed_mm"] == 3
    assert options["crop_marks"] is True
    assert options["text_direction"] == "rtl"
    assert options["output_format"] == "svg"


def test_invalid_bleed_and_text_direction_are_rejected():
    with pytest.raises(ValueError, match="bleed"):
        image_service.parse_image_options({"bleed_mm": 11})
    with pytest.raises(ValueError, match="direction"):
        image_service.parse_image_options({"language": "en", "text_direction": "sideways"})


def test_design_brief_retains_language_direction_and_preset_metadata(monkeypatch):
    monkeypatch.setattr("services.design_studio.ask_hf", lambda *args, **kwargs: {
        "success": True,
        "response": '{"layout":"right aligned Arabic poster","palette":["#10243A"],"title":"مرحبا"}',
    })
    preset = resolve_design_preset("A4")
    brief = build_design_brief(
        "Create an Arabic A4 event poster",
        {"kind": "poster", "aspect_ratio": "a4", "palette": []},
        {
            "format_preset": "A4", "width": preset["width"], "height": preset["height"],
            "language": "ar", "text_direction": "rtl", "title": "مرحبا",
        },
    )
    assert brief["language"] == "ar"
    assert brief["text_direction"] == "rtl"
    assert brief["width"] == preset["width"]
    assert brief["height"] == preset["height"]
    assert brief["format_preset"]["preset"] == "A4"


def test_non_diagram_svg_export_is_saved_and_marked_as_raster_wrapper(monkeypatch, tmp_path):
    monkeypatch.setattr(image_service, "IMAGE_DIR", str(tmp_path))
    monkeypatch.setattr(image_service, "build_image_prompt", lambda _request: {
        "kind": "poster", "aspect_ratio": "1:1", "palette": [], "prompt": "poster",
        "negative_prompt": None, "has_text": True, "engine": "image",
    })
    monkeypatch.setattr(image_service, "build_design_brief", lambda *args, **kwargs: {
        "template": "poster", "width": 80, "height": 80, "title": "Test",
        "palette": ["#0A74DA"], "safe_margin": 0.08, "title_scale": 1.2,
        "language": "en", "text_direction": "ltr",
    })
    monkeypatch.setattr(image_service, "render_design", lambda brief: Image.new("RGB", (brief["width"], brief["height"]), "white"))

    result = image_service.generate_image_asset(
        "Create a poster saying Test",
        image_options={"format_preset": "INSTAGRAM_SQUARE"},
        request_base_url="https://revelaai.example",
    )
    assert set(result["downloads"]) == {"png", "jpg", "pdf", "svg"}
    assert result["format_metadata"]["svg_export"] == "embedded_raster"
    svg_url = result["downloads"]["svg"]
    svg_path = tmp_path / svg_url.rsplit("/", 1)[-1]
    assert svg_path.is_file()
    assert 'data:image/png;base64,' in svg_path.read_text(encoding="utf-8")
