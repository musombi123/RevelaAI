# International design formats in RevelaAI

RevelaAI exposes the supported design and print registry at:

`GET /api/workspace/formats`

Paper/envelope dimensions are expressed in millimetres. Social and slide presets are fixed pixel canvases. A print preset reports trim size, effective DPI and pixel dimensions. Render sizes are bounded to prevent unexpectedly large memory allocations; very large paper sizes may use a lower effective DPI than the requested value.

## Supported paper, envelope and print presets

- ISO A0–A6 and B0–B6
- C0–C6 envelopes and DL
- US Letter, Legal and Tabloid
- Business card ISO (85 × 55 mm) and US (3.5 × 2 in)
- Flyer A4/A5, poster A2/A3 and a 2 × 1 m banner canvas

## Supported social/web canvases

| Preset | Dimensions |
| --- | ---: |
| Instagram square | 1080 × 1080 px |
| Instagram portrait | 1080 × 1350 px |
| Instagram story | 1080 × 1920 px |
| Facebook post | 1200 × 630 px |
| Facebook cover | 1640 × 624 px |
| WhatsApp status | 1080 × 1920 px |
| YouTube thumbnail | 1280 × 720 px |
| LinkedIn post | 1200 × 627 px |
| LinkedIn cover | 1584 × 396 px |
| X post | 1600 × 900 px |
| TikTok video | 1080 × 1920 px |
| Slide 16:9 | 1920 × 1080 px |
| Slide 4:3 | 1440 × 1080 px |

## Print exports

Print requests may set `bleed_mm` from 0 to 10 and `crop_marks=true`. Three millimetres is a typical commercial-print bleed; printer specifications may differ. The output preview records trim and export pixel dimensions, bleed and crop-mark state. The PDF page uses the requested effective physical DPI.

## Export formats and Canva

The image/design pipeline returns PNG, JPG, PDF and SVG files with signed artifact links. Existing diagram SVGs remain native vector SVG. For rendered bitmap designs, the SVG export is an SVG document containing an embedded PNG image; this provides SVG container compatibility but does not convert the design into editable vector paths. The original PNG/JPG/PDF files remain available.

Canva is an optional, per-user integration. When connected, the artifact import service chooses editable source files where possible and uses PDF when that is the available supported format. Canva import is asynchronous and edit links can be refreshed. Canva's export types are PDF, PNG, JPG, GIF, MP4 and PPTX; Canva does not provide a proprietary editable Canva project file download.

## Language and right-to-left text

Image design options accept a BCP-47-like language code (examples: `en`, `sw`, `fr`, `ar`) and `text_direction` of `ltr` or `rtl`. Arabic shaping and bidirectional ordering use `arabic-reshaper` and `python-bidi`. The renderer does not silently translate copy: it preserves supplied text unless the prompt explicitly asks for translation.
