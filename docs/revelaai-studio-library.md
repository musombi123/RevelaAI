# RevelaAI Studio and Files Library

## Scope

The artifact registry is shared by AI-generated deliverables and user-uploaded files. The frontend provides:

- Chat attachment cards with Preview and Open in Studio actions.
- A resizable preview panel and a full-screen Studio workspace.
- Document, spreadsheet, presentation and code editing surfaces.
- An authenticated Files Library with search, type filtering, import, rename, Trash and restore.
- Explicit export actions for supported formats.

## Import support

The upload route accepts PDF, PNG, JPG/JPEG, GIF, safe SVG, DOCX, PPTX, XLSX, CSV, TXT, Markdown, JS/JSX, TS/TSX, Python, HTML, CSS, JSON and SQL, up to 15 MB.

DOCX, XLSX, PPTX and CSV import into bounded structured editor models. TXT, Markdown and supported source-code files import as text models. PNG/JPEG imports support basic non-destructive transforms. PDFs are read-only; GIF/SVG are preview-only in this release. Oversized files and Office content that the native editor cannot safely round-trip are retained in read-only mode.

Office import is intentionally conservative. Complex formatting, images, macros, charts, animations, external workbook links, SmartArt and other advanced elements may not round-trip. The original uploaded file remains version 1. Files with embedded Word/PowerPoint pictures are locked against a text-only save that would drop those images.

Office packages are checked for entry count, expansion size, compression ratio and unsafe archive paths before parsing. Imported code is text only and is never executed by Studio.

## Version and export rules

- Native Studio saves include the expected artifact version and create a new immutable version.
- Active Studio edit sessions use a four-hour lease renewed by saves; an abandoned session automatically releases its editing lock.
- The first imported/generated file remains separately addressable as the original source after later edits and exports.
- Version conflicts return HTTP 409 instead of overwriting a newer version.
- Studio saves and version restores retain the Studio edit session until the user returns to chat.
- User-uploaded artifacts do not automatically start Canva import jobs.
- Exports are generated only from an explicit POST /api/artifacts/{id}/exports request. Document exports include DOCX, PDF, TXT and Markdown; image exports include PNG, JPG and PDF.
- An export is attached to the version from which it was generated and does not replace the editable source.

## API additions

- GET /api/artifacts?q=&type=&folder=&include_trash=&trash_only=
- PATCH /api/artifacts/{id} for title/folder/tags/Trash metadata
- DELETE /api/artifacts/{id} to move an artifact to Trash
- PUT /api/artifacts/{id}/content to save the native editor source
- POST /api/artifacts/{id}/exports to create a requested format

The existing authenticated upload, detail, download-link refresh and AI edit routes remain in place.

## Production storage requirement

The artifact service currently uses REVELAAI_PRODUCTIVITY_DIR, which defaults to /tmp/revelaai-productivity. That path is suitable for development and short-lived runtime storage, but it is NOT durable across replacement of an ephemeral service instance or a redeploy.

Before treating the Files Library as permanent production storage, configure REVELAAI_PRODUCTIVITY_DIR to a persistent mounted disk or replace the local file adapter with durable object storage. The deployment manifest currently declares the RevelaAI web service on Render's free plan and does not declare a persistent disk. Do not claim durable cross-redeploy file retention until that infrastructure is configured and tested.

## Recommended verification

Backend import tests: pytest -q tests/test_artifact_import_service.py

Frontend feature regression test: npm run test:studio-library

Frontend production build: npm run build
