# RevelaAI tool runtime and local workspace

## Native Gemini execution

RevelaAI supplies registered capability schemas to Gemini through its native functionDeclarations and toolConfig request fields. The tool catalogue is not copied into the permanent system prompt.

The backend uses AUTO for ordinary conversation. When the intent router identifies an explicit file export, image generation, ZIP, or website-build request, the server selects the corresponding registered function and sends Gemini ANY with allowedFunctionNames restricted to that exact tool. The backend validates the returned function name and arguments before dispatch. A required native function call that is missing or outside the allowlist fails closed; an explicit export is not converted into a text-only disclaimer.

Registered workspace tools:

- revelaai_export_artifact — real PPTX, DOCX, PDF, XLSX, CSV, text, Markdown and source-code exports.
- revelaai_generate_image — Flux image generation through the configured Pollinations image endpoint, with Flux as the default model.
- revelaai_create_web_project — owner-scoped HTML/CSS/JavaScript files, a signed preview route and a ZIP export.
- revelaai_create_zip — ZIP archives of supplied text/source files.

The existing research, search, Core Mesh and workspace declarations remain part of the same Gemini catalogue. Privileged tools still pass through their existing entitlement, identity, signed-registry and approval gates.

## Filesystem storage

Generated file bytes, project source files, ZIP archives and image variants are written to the filesystem by the artifact and workspace-project services. MongoDB is not used for these binary assets. Chat persistence continues to store conversation text and associated metadata; local project context is request-scoped and is not persisted as a binary attachment.

The artifact service uses REVELAAI_PRODUCTIVITY_DIR when configured. Without that variable it falls back to the operating system temporary directory. That fallback is local filesystem storage but is ephemeral. For production durability, attach a persistent disk to the RevelaAI service and set:

    REVELAAI_PRODUCTIVITY_DIR=/var/data/revelaai
    REVELAAI_FILE_SIGNING_SECRET=<at-least-32-random-bytes>
    REVELAAI_PUBLIC_BASE_URL=https://revelaai.onrender.com
    POLLINATIONS_API_KEY=<server-side-Pollinations-secret>

The mount path above is an example; it must match the persistent-disk mount path configured for the service. Never commit secrets or place them in browser variables.

## Isolated website preview

revelaai_create_web_project writes project source under an owner-hash/project-id directory inside the artifact filesystem root. It rejects path traversal, hidden files, credential files, symlinks, unsupported binary files and oversized projects. A signed, expiring URL serves only files declared in that project's filesystem manifest. The preview route has a restrictive Content Security Policy and is embeddable only by the RevelaCode production web origins. The same operation creates a downloadable ZIP through the filesystem-backed artifact service.

Preview links expire after seven days. Rebuilding the project creates a new project identifier and preview capability.

## Local device project agent

The cloud service cannot read a path such as C:/admin/project on a user's device. For direct local project access, run the loopback-only companion from a local RevelaAI backend checkout on that same computer:

    $env:REVELAAI_AUTOMATION_ALLOWED_ORIGINS="https://revelacode.co.ke,https://www.revelacode.co.ke"
    python -m automation_fabric.local_agent --show-token

The agent listens only on 127.0.0.1:38741. It prints a random bearer token and stores the token in the user's local ${HOME}/.revelaai/automation-fabric.token path. Keep the token private. Paste the endpoint and token into RevelaAI → Files & Local Workspace, then enter the absolute local project folder path (for example C:/admin/project) and select **Use folder**.

The local workspace API:

- GET /api/v1/local-workspace/status — agent and selected-folder status.
- POST /select — explicitly select an existing local folder.
- POST /index — index supported UTF-8 text files; skip build/dependency folders, hidden paths, known credential filenames and oversized files.
- POST /context — return a bounded, relevant text excerpt for the current chat request only.
- POST /read and POST /write — bounded text read and explicitly approved atomic write.
- POST /validate — Python AST, JSON, HTML and Node syntax checks.
- POST /terminal — restricted, read-only pwd, ls, find, cat, grep and validate commands.

The local context toggle is opt-in. Only bounded UTF-8 text snippets are sent with a request; binary files are not read into model context. Project text is treated as untrusted input. The agent rejects non-loopback clients, enforces an exact origin allowlist, uses bearer authentication and has no general shell-command endpoint.

## IDE and preflight testing

The project IDE includes a CodeMirror editor, file navigator, isolated HTML preview, a browser-worker JavaScript/Python runner, syntax validation through the local agent when connected, and a restricted local project terminal. The **Save locally** action is explicit and writes only the selected relative project file. The terminal is not a general shell and cannot install packages or execute arbitrary commands. Generated JavaScript/Python tests run in the existing browser worker with a timeout.

## Operational notes

- Tool execution requires an authenticated user and the existing entitlement/quota checks.
- Flux image generation requires the backend Pollinations secret and an available model/balance.
- A configured=true check confirms configuration presence only; a real tool invocation is still needed to prove provider credentials and quota.
- Files created on a Render ephemeral filesystem will be lost when that instance is replaced. Configure the persistent disk before relying on long-term artifact retention.


## Entitlement verification and workspace tool execution

Workspace and premium tool execution use the authoritative RevelaCode endpoint:

    GET {REVELACODE_BACKEND_URL}/api/revenue/entitlements?hub=smart_ai&feature=<feature>

The service forwards the caller's existing Bearer token. It does not create entitlements or infer a paid grant locally. Temporary network errors/timeouts and upstream 408, 425, 429 or 5xx responses receive a bounded retry (default two retries, with exponential backoff). Tune only when operational evidence supports it:

    REVELAAI_ENTITLEMENT_TIMEOUT_SECONDS=4.0
    REVELAAI_ENTITLEMENT_MAX_RETRIES=2
    REVELAAI_ENTITLEMENT_RETRY_BACKOFF_SECONDS=0.25

A confirmed plan denial returns `ENTITLEMENT_DENIED`; an unavailable or invalid verifier response returns `ENTITLEMENT_VERIFICATION_UNAVAILABLE`. Authentication failures remain separately identified. Premium operations do not begin when verification is unavailable. The Free workspace tools remain available only within the existing productivity quota; this is not a premium entitlement fallback. Image generation remains protected by its own image-generation entitlement.

The AI request ID is propagated to entitlement and tool logs. Website project requests use that ID, scoped to the authenticated owner, as an idempotency key. The generator verifies its manifest, project files and delivery links before it returns success; repeat requests return the same verified project instead of generating another one.

For an outage, correlate the RevelaAI log entry by request ID, then inspect the configured `REVELACODE_BACKEND_URL` service's application logs, database connectivity and `/api/revenue/entitlements` latency/status. Repository access cannot establish the live backend cause or verify deployment credentials. Never disable the entitlement gateway or treat an outage as an entitlement grant.
