"""Framework-neutral image and design studio service."""
from __future__ import annotations

import base64
import io
import logging
import os
import re
import uuid
from typing import Any

from PIL import Image

from ai.ai_client import generate_hf_image
from ai.image_prompt import build_image_prompt
from ai.svg_designer import generate_svg
from services.design_studio import build_design_brief, enhance_illustration_prompt, render_design
from services.design_formats import make_print_canvas, resolve_design_preset, MAX_SIDE_PX, MAX_PIXELS
from services.runtime_config import IMAGE_DIR
from services.ai_service import detect_capability

logger = logging.getLogger("revelaai.image_service")
DESIGN_REQUEST_RE = re.compile(
    r"\b(poster|flyer|leaflet|invitation|logo|brand mark|banner|instagram|social post|"
    r"whatsapp status|business card|visiting card|certificate|award graphic)\b",
    re.I,
)


def is_image_generation_request(message: str) -> bool:
    return detect_capability(str(message or ""), intent="general") == "image_generation"


def is_design_revision(message: str) -> bool:
    return bool(re.search(
        r"\b(change|switch|replace|make|increase|decrease|bigger|smaller|use|translate|"
        r"recolour|recolor|move|remove|add|edit|revise)\b",
        str(message or ""), re.I,
    ))


def _optional_int(value: Any, label: str) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Image {label} must be an integer.") from exc
    if parsed < 1 or parsed > MAX_SIDE_PX:
        raise ValueError(f"Image {label} must be between 1 and {MAX_SIDE_PX} pixels.")
    return parsed


def parse_image_options(source: Any) -> dict[str, Any]:
    if not isinstance(source, dict):
        return {}
    options: dict[str, Any] = {}
    ratio = str(source.get("aspect_ratio") or source.get("image_aspect_ratio") or "").strip().lower()
    if ratio:
        if ratio not in {"1:1", "4:5", "9:16", "16:9", "a4"}:
            raise ValueError("Choose a supported social ratio or select an international size preset.")
        options["aspect_ratio"] = ratio
    for field in ("width", "height"):
        value = _optional_int(source.get(field), field)
        if value is not None:
            options[field] = value
    seed_value = source.get("seed")
    if seed_value is not None and str(seed_value).strip():
        try:
            seed = int(seed_value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Image seed must be an integer.") from exc
        if seed < 0 or seed > 4_294_967_295:
            raise ValueError("Image seed must be between 0 and 4,294,967,295.")
        options["seed"] = seed
    output_format = str(source.get("output_format") or "png").strip().lower()
    if output_format not in {"png", "jpg", "jpeg", "pdf", "svg"}:
        raise ValueError("Image output format must be PNG, JPG, PDF or SVG.")
    options["output_format"] = "jpg" if output_format == "jpeg" else output_format
    template = str(source.get("template") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if template:
        allowed = {"poster", "flyer", "banner", "instagram_post", "story", "whatsapp_status", "business_card", "certificate", "logo_sheet"}
        if template not in allowed:
            raise ValueError("Unsupported design template.")
        options["template"] = template
    copy = source.get("text") if source.get("text") is not None else source.get("copy")
    if copy is not None:
        if not isinstance(copy, str) or len(copy) > 1200:
            raise ValueError("Design text must be a string of 1,200 characters or fewer.")
        options["text"] = copy
    for field, limit in (("title", 180), ("subtitle", 180), ("body", 600), ("footer", 180)):
        value = source.get(field)
        if value is not None:
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f"Design {field} must be a string of {limit} characters or fewer.")
            options[field] = value
    options["use_ai_background"] = source.get("use_ai_background") is True
    preset = source.get("format_preset") or source.get("preset")
    if preset is not None:
        preset_meta = resolve_design_preset(preset, dpi=source.get("dpi") or 150)
        options["format_preset"] = preset_meta["preset"]
        options["preset_metadata"] = preset_meta
        options["width"], options["height"] = preset_meta["width"], preset_meta["height"]
        options["dpi"] = preset_meta.get("dpi") or int(source.get("dpi") or 150)
        if preset_meta.get("trim_width_mm") is None:
            options["bleed_mm"] = 0.0
            options["crop_marks"] = False
    else:
        try:
            options["dpi"] = max(72, min(300, int(source.get("dpi") or 150)))
        except (TypeError, ValueError) as exc:
            raise ValueError("Print/export DPI must be an integer from 72 to 300.") from exc
    try:
        bleed = float(source.get("bleed_mm") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Print bleed must be a number from 0 to 10 mm.") from exc
    if not 0 <= bleed <= 10:
        raise ValueError("Print bleed must be from 0 to 10 mm.")
    options["bleed_mm"] = bleed
    options["crop_marks"] = source.get("crop_marks") is True
    language = str(source.get("language") or "en").strip().lower()
    if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})?", language):
        raise ValueError("Choose a valid language code such as en, sw, fr or ar.")
    direction = str(source.get("text_direction") or ("rtl" if language.split("-")[0] == "ar" else "ltr")).strip().lower()
    if direction not in {"ltr", "rtl"}:
        raise ValueError("Text direction must be ltr or rtl.")
    options["language"] = language[:24]
    options["text_direction"] = direction
    if options.get("width") and options.get("height") and int(options["width"]) * int(options["height"]) > MAX_PIXELS:
        raise ValueError("The selected canvas exceeds the safe image rendering pixel limit.")
    return options


def _save_svg(svg: str) -> tuple[str, str]:
    filename = f"revelaai_{uuid.uuid4().hex}.svg"
    path = os.path.join(IMAGE_DIR, filename)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(svg)
    return filename, path


def _save_svg_raster(image: Image.Image) -> tuple[str, str]:
    """Wrap a bitmap in SVG for layout compatibility; this is not a vector-path export."""
    stream = io.BytesIO()
    image.save(stream, format="PNG", optimize=True)
    payload = base64.b64encode(stream.getvalue()).decode("ascii")
    width, height = image.size
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        f'<image width="{width}" height="{height}" xlink:href="data:image/png;base64,{payload}"/>'
        '</svg>'
    )
    return _save_svg(svg)


def _save_image(image: Image.Image, extension: str) -> tuple[str, str]:
    filename = f"revelaai_{uuid.uuid4().hex}.{extension}"
    path = os.path.join(IMAGE_DIR, filename)
    if extension == "jpg":
        image.convert("RGB").save(path, format="JPEG", quality=94, optimize=True, progressive=True)
    else:
        image.save(path, format="PNG", optimize=True)
    return filename, path


def _save_pdf(
    image: Image.Image,
    *,
    dpi: int = 150,
    exact_physical_size: bool = False,
) -> tuple[str, str]:
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    filename = f"revelaai_{uuid.uuid4().hex}.pdf"
    path = os.path.join(IMAGE_DIR, filename)
    if exact_physical_size:
        effective_dpi = max(72, min(int(dpi or 150), 300))
        page_width = image.width * 72 / effective_dpi
        page_height = image.height * 72 / effective_dpi
    else:
        page_width = 595.28
        page_height = page_width * image.height / max(1, image.width)
    pdf = canvas.Canvas(path, pagesize=(page_width, page_height), pageCompression=1)
    pdf.drawImage(ImageReader(image.convert("RGB")), 0, 0, width=page_width, height=page_height, preserveAspectRatio=True, mask="auto")
    pdf.showPage()
    pdf.save()
    return filename, path


def _asset_urls(base_url: str, filenames: dict[str, str]) -> dict[str, str]:
    root = base_url.rstrip("/")
    return {kind: f"{root}/ai/images/{filename}" for kind, filename in filenames.items()}


def generate_image_asset(
    message: str,
    *,
    image_options: dict[str, Any] | None = None,
    request_base_url: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Route designed artefacts through exact-text layout; route artwork to Pollinations."""
    options = image_options if isinstance(image_options, dict) else {}
    base_request = str(options.get("base_request") or message or "").strip()
    revision = str(options.get("revision") or "").strip()
    planning_request = base_request + (f"\nRevision request: {revision}" if revision else "")
    plan = build_image_prompt(planning_request)
    ratio = str(options.get("aspect_ratio") or plan.get("aspect_ratio") or "1:1").lower()
    ratio = {"2:3": "4:5", "3:2": "16:9", "3:1": "16:9"}.get(ratio, ratio)
    if ratio not in {"1:1", "4:5", "9:16", "16:9", "a4"}:
        ratio = "4:5" if plan.get("kind") in {"poster", "social", "banner"} else "1:1"
    ratio_sizes = {"1:1": (1080, 1080), "4:5": (1080, 1350), "9:16": (1080, 1920), "16:9": (1920, 1080), "a4": (1240, 1754)}
    preset_meta = options.get("preset_metadata") if isinstance(options.get("preset_metadata"), dict) else None
    width = int(options.get("width") or ratio_sizes[ratio][0])
    height = int(options.get("height") or ratio_sizes[ratio][1])
    if width > MAX_SIDE_PX or height > MAX_SIDE_PX or width * height > MAX_PIXELS:
        raise ValueError("The requested image canvas exceeds safe rendering limits.")
    seed = options.get("seed")
    is_design = bool(DESIGN_REQUEST_RE.search(planning_request))
    # The native SVG designer is used only when SVG is the requested primary format.
    # Raster/PDF requests must pass through a renderer that actually emits those formats.
    is_diagram = plan.get("kind") == "diagram" and not is_design and options.get("output_format") == "svg"
    downloads: dict[str, str] = {}
    brief = None
    image: Image.Image | None = None
    svg_name = None
    print_meta = None

    logger.info("IMAGE ROUTED | request_id=%s | path=%s | kind=%s | ratio=%s", request_id,
                "design" if is_design else "illustration", plan.get("kind"), ratio)

    if is_diagram:
        svg = generate_svg(plan, text=plan.get("text"))
        if not svg:
            raise RuntimeError("The vector designer returned an empty diagram.")
        svg_name, _ = _save_svg(svg)
        filenames = {"svg": svg_name}
        asset_type = "svg"
        width, height = int(plan.get("width") or width), int(plan.get("height") or height)
        brief = {"template": "diagram", "brief_source": "existing_safe_svg_designer", "exact_copy": [plan.get("text")] if plan.get("text") else []}
    elif is_design:
        brief = build_design_brief(planning_request, plan, {**options, "aspect_ratio": ratio, "revision": revision})
        brief["aspect_ratio"] = ratio
        brief["width"], brief["height"] = width, height
        background = None
        if options.get("use_ai_background") or re.search(r"\b(photo background|photographic background|realistic background|image background)\b", planning_request, re.I):
            background_prompt = brief.get("background_prompt") or enhance_illustration_prompt(planning_request, plan)
            try:
                background = generate_hf_image(prompt=background_prompt, model=options.get("model"), aspect_ratio=ratio, width=width, height=height, seed=seed, has_text=False)
            except Exception as exc:
                logger.warning("Design background unavailable; using local template background | error=%s", type(exc).__name__)
        image = render_design(brief, background=background) if background is not None else render_design(brief)
        print_meta = None
        if preset_meta and preset_meta.get("trim_width_mm") is not None and (options.get("bleed_mm") or options.get("crop_marks")):
            image, print_meta = make_print_canvas(
                image,
                bleed_mm=options.get("bleed_mm", 0),
                crop_marks=options.get("crop_marks", False),
                dpi=options.get("dpi") or 150,
            )
        filenames = {}
        for extension in ("png", "jpg"):
            filename, _ = _save_image(image, extension)
            filenames[extension] = filename
        pdf_name, _ = _save_pdf(image, dpi=options.get("dpi") or 150, exact_physical_size=bool(preset_meta))
        filenames["pdf"] = pdf_name
        svg_name, _ = _save_svg_raster(image)
        filenames["svg"] = svg_name
        asset_type = "png"
        width, height = image.size
        downloads = _asset_urls(str(request_base_url or os.getenv("REVELAAI_PUBLIC_BASE_URL", "http://localhost")), filenames)
    else:
        illustration_prompt = enhance_illustration_prompt(planning_request, plan)
        image = generate_hf_image(
            prompt=illustration_prompt,
            model=options.get("model"),
            negative_prompt=plan.get("negative_prompt"),
            has_text=False,
            aspect_ratio=ratio,
            width=width,
            height=height,
            seed=seed,
        )
        if image is None:
            raise RuntimeError("The configured illustration provider returned no image.")
        print_meta = None
        if preset_meta and (options.get("bleed_mm") or options.get("crop_marks")):
            image, print_meta = make_print_canvas(
                image,
                bleed_mm=options.get("bleed_mm", 0),
                crop_marks=options.get("crop_marks", False),
                dpi=options.get("dpi") or 150,
            )
        filenames = {}
        for extension in ("png", "jpg"):
            filename, _ = _save_image(image, extension)
            filenames[extension] = filename
        pdf_name, _ = _save_pdf(image, dpi=options.get("dpi") or 150, exact_physical_size=bool(preset_meta))
        filenames["pdf"] = pdf_name
        svg_name, _ = _save_svg_raster(image)
        filenames["svg"] = svg_name
        asset_type = "png"
        width, height = image.size
        downloads = _asset_urls(str(request_base_url or os.getenv("REVELAAI_PUBLIC_BASE_URL", "http://localhost")), filenames)

    base_url = str(request_base_url or os.getenv("REVELAAI_PUBLIC_BASE_URL", "http://localhost")).rstrip("/")
    image_url = f"{base_url}/ai/images/{filenames.get('png') or svg_name or filenames.get('svg')}"
    if not downloads and filenames:
        downloads = _asset_urls(base_url, filenames)
    return {
        "filename": svg_name or filenames.get("png") or filenames.get("svg"),
        "image_url": image_url,
        "downloads": downloads,
        "asset_type": asset_type,
        "image_plan": {**plan, "engine": "design_renderer" if is_design else ("svg" if is_diagram else "pollinations")},
        "design_brief": brief,
        "aspect_ratio": ratio,
        "width": width,
        "height": height,
        "format_metadata": {
            "language": options.get("language", "en"),
            "text_direction": options.get("text_direction", "ltr"),
            **(preset_meta or {}),
            **(print_meta or {}),
            "dpi": options.get("dpi") or (preset_meta or {}).get("dpi"),
            "bleed_mm": options.get("bleed_mm", 0),
            "crop_marks": options.get("crop_marks", False),
            "svg_export": "embedded_raster" if svg_name and not is_diagram else "native_vector",
            "svg_export_note": "SVG contains embedded raster artwork; existing diagrams remain native SVG." if svg_name and not is_diagram else None,
        },
        "seed": seed,
    }
