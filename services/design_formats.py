"""International design presets, print geometry and export metadata.

Paper units are millimetres; raster dimensions are calculated from a preset's
effective DPI and bounded before rendering. Social canvas dimensions are pixels.
The print renderer adds bleed and optional crop marks around the trim artwork.
"""
from __future__ import annotations

import math
from typing import Any

MAX_SIDE_PX = 8192
MAX_PIXELS = 50_000_000
DEFAULT_PRINT_DPI = 150
PRINT_MARK_AREA_MM = 5.0

PAPER_MM = {
    "A0": (841, 1189), "A1": (594, 841), "A2": (420, 594),
    "A3": (297, 420), "A4": (210, 297), "A5": (148, 210), "A6": (105, 148),
    "B0": (1000, 1414), "B1": (707, 1000), "B2": (500, 707),
    "B3": (353, 500), "B4": (250, 353), "B5": (176, 250), "B6": (125, 176),
    "C0": (917, 1297), "C1": (648, 917), "C2": (458, 648), "C3": (324, 458),
    "C4": (229, 324), "C5": (162, 229), "C6": (114, 162),
    "DL": (110, 220),
    "LETTER": (215.9, 279.4), "LEGAL": (215.9, 355.6), "TABLOID": (279.4, 431.8),
    "BUSINESS_CARD_ISO": (85, 55), "BUSINESS_CARD_US": (88.9, 50.8),
    "FLYER_A5": (148, 210), "FLYER_A4": (210, 297),
    "POSTER_A3": (297, 420), "POSTER_A2": (420, 594),
    "BANNER_2X1M": (1000, 2000),
}

SOCIAL_PX = {
    "INSTAGRAM_SQUARE": (1080, 1080),
    "INSTAGRAM_PORTRAIT": (1080, 1350),
    "INSTAGRAM_STORY": (1080, 1920),
    "FACEBOOK_POST": (1200, 630),
    "FACEBOOK_COVER": (1640, 624),
    "WHATSAPP_STATUS": (1080, 1920),
    "YOUTUBE_THUMBNAIL": (1280, 720),
    "LINKEDIN_POST": (1200, 627),
    "LINKEDIN_COVER": (1584, 396),
    "X_POST": (1600, 900),
    "TIKTOK_VIDEO": (1080, 1920),
    "SLIDE_16_9": (1920, 1080),
    "SLIDE_4_3": (1440, 1080),
}

ALIASES = {
    "A0": "A0", "A1": "A1", "A2": "A2", "A3": "A3", "A4": "A4", "A5": "A5", "A6": "A6",
    "LETTER": "LETTER", "US_LETTER": "LETTER", "LEGAL": "LEGAL", "US_LEGAL": "LEGAL",
    "TABLOID": "TABLOID", "LEDGER": "TABLOID", "DL": "DL",
    "BUSINESS_CARD": "BUSINESS_CARD_ISO", "BUSINESS_CARD_ISO": "BUSINESS_CARD_ISO",
    "BUSINESS_CARD_US": "BUSINESS_CARD_US", "FLYER": "FLYER_A4", "POSTER": "POSTER_A3",
    "BANNER": "BANNER_2X1M",
    "INSTAGRAM": "INSTAGRAM_SQUARE", "INSTAGRAM_POST": "INSTAGRAM_SQUARE",
    "INSTAGRAM_SQUARE": "INSTAGRAM_SQUARE", "INSTAGRAM_PORTRAIT": "INSTAGRAM_PORTRAIT",
    "INSTAGRAM_STORY": "INSTAGRAM_STORY", "FACEBOOK": "FACEBOOK_POST",
    "FACEBOOK_POST": "FACEBOOK_POST", "FACEBOOK_COVER": "FACEBOOK_COVER",
    "WHATSAPP": "WHATSAPP_STATUS", "WHATSAPP_STATUS": "WHATSAPP_STATUS",
    "YOUTUBE": "YOUTUBE_THUMBNAIL", "YOUTUBE_THUMBNAIL": "YOUTUBE_THUMBNAIL",
    "LINKEDIN": "LINKEDIN_POST", "LINKEDIN_POST": "LINKEDIN_POST",
    "LINKEDIN_COVER": "LINKEDIN_COVER", "X": "X_POST", "X_POST": "X_POST",
    "TIKTOK": "TIKTOK_VIDEO", "TIKTOK_VIDEO": "TIKTOK_VIDEO",
    "SLIDE_16_9": "SLIDE_16_9", "SLIDE_4_3": "SLIDE_4_3",
}

SOCIAL_LABELS = {
    "INSTAGRAM_SQUARE": "Instagram post",
    "INSTAGRAM_PORTRAIT": "Instagram portrait",
    "INSTAGRAM_STORY": "Instagram story",
    "FACEBOOK_POST": "Facebook post",
    "FACEBOOK_COVER": "Facebook cover",
    "WHATSAPP_STATUS": "WhatsApp status",
    "YOUTUBE_THUMBNAIL": "YouTube thumbnail",
    "LINKEDIN_POST": "LinkedIn post",
    "LINKEDIN_COVER": "LinkedIn cover",
    "X_POST": "X post",
    "TIKTOK_VIDEO": "TikTok video",
    "SLIDE_16_9": "16:9 presentation slide",
    "SLIDE_4_3": "4:3 presentation slide",
}


def _normalize_preset(value: Any) -> str:
    raw = str(value or "").strip().upper().replace("-", "_").replace(" ", "_")
    return ALIASES.get(raw, raw)


def resolve_design_preset(
    preset: Any,
    *,
    dpi: int = DEFAULT_PRINT_DPI,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any] | None:
    """Return bounded raster dimensions and human-readable output/trim dimensions."""
    key = _normalize_preset(preset)
    if not key:
        return None
    if key in SOCIAL_PX:
        px_width, px_height = SOCIAL_PX[key]
        label = SOCIAL_LABELS.get(key, key.replace("_", " ").title())
        return {
            "preset": key, "label": label, "width": px_width, "height": px_height,
            "trim_width_mm": None, "trim_height_mm": None, "dpi": None,
            "size_label": f"{label} · {px_width} × {px_height} px",
            "orientation": "landscape" if px_width >= px_height else "portrait",
        }
    if key not in PAPER_MM:
        raise ValueError("Choose a supported international paper, envelope, print or social preset.")
    mm_width, mm_height = PAPER_MM[key]
    try:
        requested_dpi = int(dpi)
    except (TypeError, ValueError):
        requested_dpi = DEFAULT_PRINT_DPI
    requested_dpi = max(72, min(requested_dpi, 300))
    # Keep large-format work inside the renderer's side and pixel safety limits.
    max_dpi_side = math.floor(MAX_SIDE_PX * 25.4 / max(mm_width, mm_height))
    max_dpi_pixels = math.floor(math.sqrt(MAX_PIXELS * 25.4 * 25.4 / (mm_width * mm_height)))
    effective_dpi = max(72, min(requested_dpi, max_dpi_side, max_dpi_pixels))
    px_width = width or round(mm_width * effective_dpi / 25.4)
    px_height = height or round(mm_height * effective_dpi / 25.4)
    if px_width < 1 or px_height < 1 or px_width > MAX_SIDE_PX or px_height > MAX_SIDE_PX or px_width * px_height > MAX_PIXELS:
        raise ValueError("The selected design size exceeds safe rendering limits. Choose a lower DPI or smaller preset.")
    return {
        "preset": key, "label": key.replace("_", " ").title(),
        "width": int(px_width), "height": int(px_height),
        "trim_width_mm": float(mm_width), "trim_height_mm": float(mm_height),
        "dpi": int(effective_dpi),
        "size_label": f"{key.replace('_', ' ')} · {mm_width:g} × {mm_height:g} mm · {px_width} × {px_height} px @ {effective_dpi} DPI",
        "orientation": "landscape" if mm_width >= mm_height else "portrait",
    }


def make_print_canvas(image, *, bleed_mm: float = 0, crop_marks: bool = False, dpi: int = DEFAULT_PRINT_DPI):
    """Expand a rendered trim image with edge bleed and crop marks outside the bleed."""
    from PIL import Image, ImageDraw

    bleed = max(0.0, min(float(bleed_mm or 0), 10.0))
    if bleed <= 0 and not crop_marks:
        return image, {
            "bleed_mm": 0,
            "crop_marks": False,
            "trim_width_px": image.width,
            "trim_height_px": image.height,
            "export_width_px": image.width,
            "export_height_px": image.height,
        }
    dpi_value = max(72, min(int(dpi or DEFAULT_PRINT_DPI), 300))
    bleed_px = int(round(bleed * dpi_value / 25.4))
    mark_px = int(round(PRINT_MARK_AREA_MM * dpi_value / 25.4)) if crop_marks else 0
    offset = bleed_px + mark_px
    canvas_width = image.width + offset * 2
    canvas_height = image.height + offset * 2
    if canvas_width > MAX_SIDE_PX + 2 * mark_px or canvas_height > MAX_SIDE_PX + 2 * mark_px or canvas_width * canvas_height > MAX_PIXELS:
        raise ValueError("Bleed and crop marks make this export too large. Reduce the preset DPI or bleed.")
    mode = "RGBA" if image.mode == "RGBA" else "RGB"
    background = (255, 255, 255, 255) if mode == "RGBA" else (255, 255, 255)
    result = Image.new(mode, (canvas_width, canvas_height), background)
    artwork = image.convert(mode)
    result.paste(artwork, (offset, offset))

    # Extend the four outermost artwork edges through the bleed area.
    if bleed_px:
        top = artwork.crop((0, 0, image.width, 1)).resize((image.width, bleed_px))
        bottom = artwork.crop((0, image.height - 1, image.width, image.height)).resize((image.width, bleed_px))
        left = artwork.crop((0, 0, 1, image.height)).resize((bleed_px, image.height))
        right = artwork.crop((image.width - 1, 0, image.width, image.height)).resize((bleed_px, image.height))
        result.paste(top, (offset, mark_px))
        result.paste(bottom, (offset, mark_px + bleed_px + image.height))
        result.paste(left, (mark_px, offset))
        result.paste(right, (mark_px + bleed_px + image.width, offset))
        for x, y, corner in (
            (mark_px, mark_px, artwork.getpixel((0, 0))),
            (mark_px + bleed_px + image.width, mark_px, artwork.getpixel((image.width - 1, 0))),
            (mark_px, mark_px + bleed_px + image.height, artwork.getpixel((0, image.height - 1))),
            (mark_px + bleed_px + image.width, mark_px + bleed_px + image.height, artwork.getpixel((image.width - 1, image.height - 1))),
        ):
            result.paste(Image.new(mode, (bleed_px, bleed_px), corner), (x, y))

    if crop_marks:
        draw = ImageDraw.Draw(result)
        trim_left = mark_px
        trim_top = mark_px
        trim_right = mark_px + bleed_px * 2 + image.width
        trim_bottom = mark_px + bleed_px * 2 + image.height
        length = max(3, int(round(3.0 * dpi_value / 25.4)))
        gap = max(2, int(round(1.5 * dpi_value / 25.4)))
        color = (20, 20, 20, 255) if mode == "RGBA" else (20, 20, 20)
        # Each mark stops before the bleed boundary; it never crosses the final trim.
        for x, y, sx, sy in (
            (trim_left + bleed_px, trim_top + bleed_px, -1, -1),
            (trim_right - bleed_px, trim_top + bleed_px, 1, -1),
            (trim_left + bleed_px, trim_bottom - bleed_px, -1, 1),
            (trim_right - bleed_px, trim_bottom - bleed_px, 1, 1),
        ):
            draw.line((x + sx * gap, y - sy * mark_px, x + sx * (gap + length), y - sy * mark_px), fill=color, width=max(1, dpi_value // 100))
            draw.line((x - sx * mark_px, y + sy * gap, x - sx * mark_px, y + sy * (gap + length)), fill=color, width=max(1, dpi_value // 100))
    return result, {
        "bleed_mm": bleed,
        "bleed_px": bleed_px,
        "crop_marks": bool(crop_marks),
        "trim_width_px": image.width,
        "trim_height_px": image.height,
        "export_width_px": result.width,
        "export_height_px": result.height,
    }


def list_design_presets() -> list[dict[str, Any]]:
    values = list(PAPER_MM) + list(SOCIAL_PX)
    return [
        resolve_design_preset(value)
        for value in values
    ]
