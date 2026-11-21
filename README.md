# **RevelaCode / RevelaAI — README**

## 🚀 **RevelaCode | Where Faith Meets Intelligence**

RevelaCode is a next-generation, AI-powered platform designed to bridge ancient scripture with modern technology. Built for the digital generation, it transforms biblical verses, symbols, and prophecies into structured, interactive, and meaningful insights through intelligent computation.

RevelaAI — the intelligent assistant within the ecosystem — serves as a personal companion for curiosity, learning, and growth, engaging users in human-like dialogue across science, philosophy, technology, and spirituality.

---

## 🎯 **Vision**

To make wisdom accessible, interactive, and future-proof by fusing AI, faith, and culture into one seamless digital experience.

---

## 🧠 **What This Platform Does**

* Decodes scripture using structured logic and AI-assisted reasoning
* Provides conversational AI through **RevelaAI**
* Delivers intuitive, professional UI/UX for seamless exploration
* Supports continuous learning and knowledge expansion
* Maintains secure and private user interactions

---

## 🛠 **Tech Stack**

**Frontend**

* HTML, CSS, JavaScript
* Responsive UI with modern layout principles

**Backend**

* Node.js
* RESTful APIs
* Regex-based text processing
* Caching for performance optimization

**Deployment**

* Cloud-hosted frontend
* GitHub for version control and collaboration

---

## 🔗 **Live Links**

* 🌐 **RevelaAI / RevelaCode Frontend:** [https://revelacode-frontend.onrender.com/](https://revelacode-frontend.onrender.com/)
* 🧑‍💻 **Backend Repository:** [https://github.com/musombi123/RevelaCode-Backend](https://github.com/musombi123/RevelaCode-Backend)

---

## 📂 **Project Structure (High-Level)**

```
/frontend
  ├── index.html
  ├── stylesheet.css
  ├── assets/
  └── scripts/

/backend
  ├── server.js
  ├── routes/
  ├── controllers/
  └── utils/
```

---

## 🏗 **Key Features**

### 🔹 RevelaAI Capabilities

* Conversational intelligence
* Cross-disciplinary knowledge
* Personalized learning guidance
* Secure and private interaction
* Continuously updated knowledge base

### 🔹 RevelaCode Capabilities

* Scripture analysis engine
* Prophecy decoding dashboard
* User profile & settings panel
* AI-powered interpretation tools

---

## 👨‍💻 **Creator**

**Musombi William**
Founder & Lead Engineer — RevelaCode
Full-Stack Developer | Tech-Faith Innovator

📧 [musombiwilliam769@gmail.com](mailto:musombiwilliam769@gmail.com)
🔗

 
## USECT Core Mesh: Core-Zero + Genesis (Core-One) + Infinite Mind (Core-Two)

### Render deployment wiring

The root `render.yaml` blueprint defines the public RevelaAI Flask gateway and three private Go services: `usect-zero-core`, `genesis-core-one`, and `infinite-mind-core`. Keep the cores private; the gateway uses Render's private `hostport` references and imports each core's server-side token with `fromService`. Both `USECT_ZERO_URL` (gateway adapter) and `USECT_ZERO_BASE_URL` (Core Mesh dashboard and Mind proxy) must refer to the same Core-Zero service. Core-One and Core-Two similarly use `GENESIS_BASE_URL` and `MIND_BASE_URL`. The Python gateway and Core-Two normalize Render's internal `service-name:port` references to HTTP and permit clear-text only to loopback/internal single-label service names; public hosts must use HTTPS.

After syncing the Blueprint, verify each service's health endpoint and then refresh RevelaCode Admin → Core Mesh. A green application root or a healthy gateway does not by itself prove all three cores are connected. The dashboard must show `reachable: true` for ZERO, ONE and TWO. This blueprint must be synced/applied in Render; merging the file alone does not provision services or edit existing environment values.


RevelaAI exposes a server-side Core Mesh integration for authenticated status, orchestrator routing metadata, and operator-triggered proposals:

- `GET /api/core-mesh/dashboard` — safe, credential-free status for ZERO, Genesis, and Infinite Mind.
- `POST /api/core-mesh/genesis/invent` — submit an invention demand to Genesis through the Mind proxy; returns a proposal only.
- `POST /api/core-mesh/mind/evolve` — request a guarded Core-Two evolution proposal; it does not merge or deploy it.

**Tools do not need individual URLs.** Signed Genesis tools are identified by their registered name, version, and artifact hash. RevelaAI retrieves the signed registry and dispatches each invocation through one server-side Core-One connection; tool manifests do not accept or expose endpoint URLs.

On Render, sync the root `render.yaml` Blueprint: its `fromService` bindings inject the private host/port and matching credentials for USECT-ZERO, Genesis, and Infinite Mind into RevelaAI, and wire ZERO/Genesis into Mind. This is deployment-level service discovery, not a per-tool setup screen. The browser and tool manifests never receive private service URLs or core credentials. Re-sync the Blueprint after changing service names or topology.

For local development, the shared core resolver supplies loopback defaults on ports 8780/8781/8782 when the daemons run on the same host. For a non-Render deployment, configure the three service origins once in the RevelaAI runtime environment: `USECT_ZERO_BASE_URL`, `GENESIS_BASE_URL`, and `MIND_BASE_URL`. The Mind service also needs its existing ZERO and Genesis origins so its proxy can reach both cores. Individual tools remain URL-free.

The RevelaAI server uses `MIND_ADMIN_TOKEN` for proposal requests and `GENESIS_ADMIN_TOKEN` (or `GENESIS_TOKEN`) for Genesis proxy authentication. These must match the server-side settings of the corresponding core services. Add comma-separated approved operator user IDs in `CORE_MESH_ADMIN_USER_IDS` to enable proposal controls; `META_ENGINEER_ADMIN_USER_IDS` is accepted as a fallback. The browser never receives these secrets. Normal chat/orchestration only produces advisory routing metadata and cannot trigger an invention/evolution. Guardians remain authoritative, and all proposed changes require human review; automatic execution and automatic merge remain disabled.

### Production runtime configuration

- **USECT-ZERO gateway and dashboard:** set `USECT_ZERO_ENABLED=true`. The dashboard uses `USECT_ZERO_BASE_URL`; the gateway accepts `USECT_ZERO_URL` as its explicit override and falls back to `USECT_ZERO_BASE_URL` when the override is empty. Point them at the same deployed Core-Zero origin.
- **USECT-ZERO admin operations:** set `USECT_ZERO_ADMIN_TOKEN` on both RevelaAI and the Core-Zero service to the same strong secret. A successful health probe proves reachability only; it does not prove that the admin token matches or that the key-management store is writable.
- **JWT:** `JWT_SECRET` must match the signing secret used by RevelaCode Backend and be at least 32 random bytes for HS256. Rotate it on both services as one coordinated change; changing only one side breaks token verification until both sides match and users obtain valid sessions.
- **Gemini:** set `GEMINI_MODEL=gemini-3.8-flash` and `GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite` in the RevelaAI Render environment. Environment values override source defaults. If a configured model responds with 404, the code currently falls back, but keeping the primary model current avoids a failed provider call on each new chat.

## RevelaAI Smart Memory v2 — deployment configuration

RevelaAI stores filtered conversation memory in the separate MongoDB database `revelai`. It does not read or write `revelacode.users`; user existence is verified through the protected RevelaCode endpoint.

Configure these server-side environment variables in the RevelaAI deployment (never commit secrets):

- `MONGO_URI`: the same MongoDB Atlas Cluster0 connection string used by RevelaCode.
- `JWT_SECRET`: the same JWT signing secret as RevelaCode so incoming Bearer tokens can be validated.
- `REVELACODE_BACKEND_URL=https://revelacode-backend.onrender.com`
- `REVELAAI_SERVICE_KEY`: a long, random shared service secret; configure the exact same value in both RevelaAI and RevelaCode-Backend. Never expose it to the browser or commit it.
- Optional: `REVELACODE_VERIFY_TIMEOUT_SECONDS=4`.

RevelaCode-Backend remains the source of identity. The frontend can use `GET /api/auth/me` with its existing Bearer JWT to retrieve the canonical `userId`. RevelaAI validates the signed JWT, checks that its subject matches the requested user ID, and calls `GET /api/auth/verify/:userId` using `X-REVELAAI-SERVICE-KEY`. Memory requests fail closed if identity verification is unavailable.

Memory API (all user-specific requests require a valid Bearer JWT):

- `POST /api/memory/chat` — filters and saves useful conversation turns.
- `GET /api/memory/:userId` — returns the authenticated user's bestThings.
- `POST /api/memory/ideas` and `GET /api/memory/ideas/:userId` — deduplicated ideas.
- `POST /api/memory/ideas/:ideaId/implementation` — records a reviewed implementation artifact and reference; submitted code is never executed by this endpoint.
- `DELETE /api/memory/useless/:userId` — prunes legacy noise from stored conversation messages.

Noise is discarded before persistence. Idea records are proposals with status `new`; generated chat text is not executed as code or written into production files automatically. Implementation should be tested and reviewed before being marked implemented.


## Worldwide country adapters and user-taught learning

**Born in Nairobi, Built for Worldwide.** Kenya remains the default country profile (KE) for backward compatibility. Requests may send a country and language; the shared adapters provide a country-specific currency label, supplier directory, language choice, nominal electrical reference and local-regulation reminders. Supplier names are lookup leads, not verified quotes or stock. Electrical guides require datasheet and qualified local review.

### Unknown-topic learning lifecycle

1. The existing orchestrator compares a niche request against the local Core-One inventory and human-published Living Brain records. A low-evidence specialist request is marked unknown; it is not repeatedly retried or sent to the language model to invent technical steps.
2. The chat asks for one to three safe steps. An authenticated caller may submit the teaching packet to POST /v1/learn/unknown. The API accepts text steps and an optional SHA-256 photo reference, not raw image bytes.
3. Content is screened before it is stored. Matching restricted content is rejected and only a minimized audit record is written. Submitted notes are private by default; cross-user use requires explicit consent_to_share: true.
4. With that consent, RevelaAI may ask the existing Core-One Genesis to create a proposal. The result is await_merge, not a deployed endpoint. Genesis retains its own Guardian; no automatic execution or merge is enabled.
5. Only an authenticated Core Mesh operator may publish a shared knowledge record, attesting that the tool and endpoint were reviewed/merged and providing a merge commit SHA. Publication requires a consented submission. At that point, existing Core-Two Mind may stage one improvement proposal, which also remains await_merge.
6. GET /v1/learn/known returns only explicitly shared, human-reviewed records. It does not disclose the submitter's user ID.

### Learning API and deployment

- POST /v1/learn/unknown: requires the normal RevelaCode Bearer JWT. Body fields: topic, steps (1–12 strings), optional country, language, photo_hash, source_request, and explicit Boolean consent_to_share.
- GET /v1/learn/known: authenticated list of reviewed, shareable knowledge and the staged improvement status, if any.
- POST /v1/learn/known/{topic_key}/publish: authenticated Core Mesh operator only. Attests review/publication with tool_name, endpoint and merge_commit. The server checks input format and consent; the operator remains responsible for confirming the merge really exists.
- Configure REVELAAI_LEARNING_ROOT to a persistent, access-controlled storage directory in production. Defaults point to the repository's living-brain/ folder for local development. The application needs write permissions; back up and restrict this directory.

This feature is a deterministic unknown detector plus a reviewed learning workflow. It is not proof of AGI, perfect safety detection, legal compliance, or uncopyability. RVX/provider secrets must remain in server-side secret storage and never in public commits.


## USECT end-to-end API contract and honest capability boundaries

The platform gateway starts with `uvicorn revela_platform.fastapi_app:app`. It serves the license/meter/marketplace/factory routes and mounts the native FastAPI app from `asgi.py`; do not replace the start command with `asgi:app` unless the revenue routes are deliberately moved too.

### Canonical calls

- `POST /v1/zero/heal` — accepts `tool_id` and `error`. Requires a valid RevelaCode JWT, `X-Revela-License`, and a registered tool/factory owned by the user or approved reviewer. Returns a bounded recovery proposal, not proof of a repaired target.
- `POST /v1/one/genesis` — accepts free-text `demand` plus optional `country` and `language`; queues a Genesis request. A queue entry is not a built or deployed artifact.
- `POST /v1/two/improve/{tool_id}` — an omitted objective receives a safe default. The target must be registered and owned/authorized; the response remains a proposal.
- `POST /v1/orchestrator/run` — accepts `{"demand":"..."}`; `tool_id` and `error` are optional. Without a registry target, Mind receives a demand-scoped proposal target whose `target_exists_in_registry` is explicitly `false`. The route never reports a production merge or automatic execution.
- `GET /api/memory/{user_id}/history` — authenticated, user-scoped, entitlement-gated history in the `revelai` database.
- `GET /api/elimu/hubs`, `GET/POST /api/elimu/progress`, and `GET /api/elimu/hubs/{hub_id}` — same-origin AI routes that forward the signed user session to the existing RevelaCode Backend paths under `/api/study/elimu/...`.
- Personal chat questions such as “Which hubs am I using?” or “What is my Elimu progress?” receive a request-scoped, minimal profile/progress context from those same authenticated backend endpoints. Ordinary chat does not fetch this account context, and the adapter does not copy the underlying records into RevelaAI storage.
- `POST /api/certificates/generate` and `GET /api/certificates/{certificate_id}` — forward Elimu learning-certificate issuance/download to the authoritative backend; `GET /api/verify/certificate/{certificate_id}` routes `RC-EL-...` IDs to the Elimu verifier and `RC-AC-...` IDs to the account verifier.
- `GET /api/accounts/profile/download?format=pdf|json`, `POST /api/accounts/certificates`, and `GET /api/accounts/certificates/{certificate_id}/download` — forward to account-document APIs. These routes store no profile, progress, or certificate records in RevelaAI.
- `POST /v1/seed/create` — accepts `factory_id` and optional `child_name`, `buyer_country`, and `purchase_id`. It delegates to the same approved-factory, license, quota, ownership/purchase, and bundle-signing checks as the build-ID route.
- `POST /v1/migrate/scan` — returns only explicitly enrolled, verified inventory for the authenticated owner; no ambient network scan is performed.
- `POST /v1/migrate/migrate` — accepts `seed_id` and `target_device`, then creates a dry-run plan. It does not move a Seed or run remote commands.
- `POST /v1/migrate/build-robot` — accepts `resources` for a non-actuating proposal, or `inventory_device_ids` for an inventory-backed blueprint. Declared-but-unverified resources are never reported as verified.
- `POST /v1/marketplace/publish` accepts either `factory_build_id` or the documented alias `factory_id`; listings still require reviewer approval before they become callable.

The Migration compatibility routes require a backend-verified Bearer JWT, `X-Revela-License` with the relevant entitlement, and the server-side `X-Organ-Admin-Token`. Never put either secret in browser code.

### Render runtime prerequisites

The Render Blueprint now declares the required environment slots and links the USECT-ZERO private-service URL to both `USECT_ZERO_URL` and `USECT_ZERO_BASE_URL`, with `USECT_ZERO_ENABLED=true`. It also declares `MONGO_URI`, `REVELAAI_SERVICE_KEY`, `REVELA_DATABASE_URL`, `GEMINI_API_KEY`, the platform-license keypair, and a generated server-side `REVELA_ORGAN_ADMIN_TOKEN`.

Those values still must be correctly supplied in Render: `MONGO_URI` must point to the intended cluster/database; `REVELAAI_SERVICE_KEY` must match the shared secret in RevelaCode-Backend; `REVELA_DATABASE_URL` should point to durable PostgreSQL for billing, factories, licenses, and usage; the license public/private keys must be the matching platform keypair; and `GEMINI_API_KEY` must authorize the selected models. Defining a `sync: false` variable is a required slot, not proof that it is populated. Applying the Blueprint is a deployment action and still needs live smoke tests.

### What these routes do not claim

- USECT-EVOLVE currently uses lexical-token Jaccard similarity for twin candidates, not embedding similarity, and it does not automatically evolve or publish a factory.
- USECT-AUDIT currently generates integrity-verifiable *draft readiness reports*. CE/UL/ISO/ROHS/FCC legal certification is not issued by this application.
- USECT-MIGRATE creates inventory-backed plans; it does not discover arbitrary network devices, silently migrate software, issue remote commands, or actuate robots.
- USECT-SEED returns a signed child bundle subject to the configured license and offline lease. This does not prove a separate Raspberry Pi image builder, automatic 30-day self-wipe, or Phoenix restore works on physical hardware.
- USECT-UNCOPYABLE reports lock configuration and supports authenticated restore/dialect workflows. Destructive self-wipe is deliberately disabled; do not describe all five locks as operational unless their live secrets and target-specific tests pass.
- The Elimu hub's school, profile, progress, and certificate records remain in RevelaCode-Backend; the RevelaAI bridge forwards authenticated requests instead of creating duplicate stores. The companion backend fix merged from PR #37 routes `RC-EL-...` IDs through the canonical Elimu verifier on the shared public QR endpoint.

The regression tests in `tests/test_usect_contracts.py` cover route registration, path precedence, demand-only orchestration, marketplace/seed compatibility, Render environment declarations, and request-scoped Elimu personalization. A deployed health endpoint alone does not validate credentials, persistence, upstream core reachability, or a complete paid flow; those need authenticated staging checks against the live services.


---

## RevelaAI Portable Field Kit (USB / Offline) — v0.2.0

RevelaAI includes a local-first Field Kit under portable/. It provides standard-library utilities for case creation, evidence inventory and SHA-256 verification, hash-chained custody records, PE/ELF/Mach-O/WebAssembly header and APK structure inspection, redacted source-secret scanning, tool discovery, offline reference search, and Markdown case reports.

- USB guide: portable/README.md
- Launcher: portable/Start-RevelaAI.cmd (Windows) or portable/start-linux.sh (Linux)
- Python runtime preparation: portable/prepare-windows-runtime.ps1
- Offline AI: optional localhost-only Ollama bridge; the Ollama runtime and selected model are separate downloads and are not included in this repository.
- Automated tests/package: .github/workflows/portable-fieldkit.yml

The Field Kit does not change source evidence, execute inspected files, perform arbitrary network scans, or upload local data. Inventory hashing is not a forensic disk image. Specialist applications such as Ghidra, ddrescue, Autopsy, Volatility, Wireshark, JADX, Semgrep and Trivy remain separate upstream tools and must be independently installed/verified. This USB edition is an offline utility layer, not a full offline clone of cloud RevelaAI, Genesis, Infinite Mind or paid model providers.


## Production workspace tools and local project agent

See [RevelaAI tool runtime and local workspace](docs/REVELAAI_TOOL_RUNTIME_AND_LOCAL_WORKSPACE.md) for native Gemini function routing, filesystem-backed exports, signed web previews, Flux image generation, local folder indexing, restricted terminal commands, and the persistent-disk configuration required for durable Render artifacts.
---

## Geographically aware deep web research

The main /api/ai and /api/chat conversation paths share services/deep_research.py and the existing services/scraper.py extraction service. Gemini's revelaai_research function uses this same runtime; it no longer treats the Sci-Core academic-paper lookup as a substitute for current web research.

### Search providers and the free-first fallback stack

The deep-research runtime combines API-backed search with independent keyless news/search discovery. **Brave Search is not required and is not configured by this provider stack.**

| Provider | Cost | Role |
| --- | --- | --- |
| **Tavily** | Free: **1,000 API credits/month**; basic search costs 1 credit | Primary AI-oriented web and news search |
| **SerpAPI** | Free: **250 searches/month** | Secondary API fallback when Tavily is not configured, unavailable, rate-limited or returns no results |
| **GDELT** | Free; no API key | Worldwide and regional news/event discovery |
| **Google News RSS** | Free; no API key | Local and international news discovery |
| **Regional/global RSS** | Free; no API key | Additional country/region-specific news feeds from `research_global` packs |
| **DuckDuckGo** | Free access for the scraper's available fallback method; no API key | Additional search fallback, not the sole production source |

Official plan details: [Tavily credits and pricing](https://docs.tavily.com/documentation/api-credits), [Tavily Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search), and [SerpAPI pricing](https://serpapi.com/pricing). Free allowances are vendor-managed and can change.

Tavily is the preferred keyed provider. The adapter uses Tavily's Search API, requests publication dates, and defaults to `basic` depth to conserve credits. SerpAPI is not called alongside successful Tavily results; it is invoked only when Tavily is missing, unavailable or returns no results for a selected query. If neither key is configured, the keyless discovery sources still run.

Optional additional integrations remain available:
- **SEARXNG_BASE_URL** — self-hosted SearXNG endpoint.
- **BING_SEARCH_API_ENDPOINT** plus `BING_SEARCH_GATEWAY_KEY` — deployment-managed Bing-compatible proxy. The retired classic Bing Search REST endpoints are not called directly.
- **GOOGLE_CSE_API_KEY** plus `GOOGLE_CSE_CX` — legacy Google Custom Search JSON API for existing customers only; check Google's migration requirements before relying on it.

Configure `TAVILY_API_KEY` and the optional `SERPAPI_API_KEY` in the backend deployment environment, never in browser code or frontend variables. Render defaults to `TAVILY_SEARCH_DEPTH=basic` and `REVELAAI_API_PROVIDER_QUERIES_PER_BATCH=1` to limit API-credit use; keyless discovery providers continue searching across the full generated query set. A Tavily or SerpAPI result is a discovery lead: the runtime inspects original pages and independently checks publication dates before treating them as evidence.
### Location and timezone

A request may include researchLocation (or research_location) with city, region, county, country, country_code, timezone, source and confidence. An explicit place or country in the user's question takes precedence over this selected/saved location. A saved user preference may be read from settings_json.language_region.research_location (with location accepted as a legacy preference key).

For browser geolocation, send coordinates only after the user has granted browser permission, with both permission_granted: true and source: browser_permission. The API does not infer user location from the server IP. A request such as “near me” with no explicit or saved location returns location_required without claiming that a search ran.

REVELAAI_DEFAULT_COUNTRY is an optional deployment-wide default. Leave it unset unless the deployment intentionally wants a default country; it does not provide a city-level location. timezone may be sent in the location object or as the X-Timezone request header. The engine validates IANA timezone names and normalizes evidence timestamps to UTC.

### Freshness, extraction and evidence

The engine decomposes broad questions into several distinct queries; concurrently executes configured providers; normalizes and de-duplicates results; expands the search when initial relevance/date/domain coverage is weak; and inspects up to the configured number of original pages through the existing scraper.

A requested window such as “past 24 hours” is evaluated against publication timestamps and meaningful page-update timestamps, not retrieval time. Sources with missing, malformed, future or out-of-window dates are excluded from strict-window evidence. An old article may be retained only when a separately extracted meaningful update date falls within the requested window; the original publication date remains present. Search snippets are identified as uninspected evidence and are not described as page verification.

Fetched public pages are subject to URL/DNS and redirect checks, private-network blocking, MIME and response-size limits, timeouts, robots.txt policy checks, and bounded concurrency. Browser-rendered extraction is optional: enable REVELAAI_PLAYWRIGHT_ENABLED=true only after installing Playwright and its Chromium runtime in the deployment image. It is off by default on the standard Render Python service.

### Research controls

render.yaml documents the following bounded settings:

- REVELAAI_DEEP_RESEARCH_ENABLED=true
- REVELAAI_RESEARCH_PROVIDER_TIMEOUT=12
- REVELAAI_RESEARCH_MAX_QUERIES=9 and REVELAAI_RESEARCH_MAX_DEEP_QUERIES=10
- REVELAAI_PROVIDER_CIRCUIT_FAILURES=4 and REVELAAI_PROVIDER_CIRCUIT_COOLDOWN=60 seconds; REVELAAI_PROVIDER_MIN_INTERVAL=0.25 seconds between calls to the same provider
- REVELAAI_RESEARCH_CONCURRENCY=6
- REVELAAI_DEEP_RESEARCH_ENRICH_LIMIT=8
- REVELAAI_DEEP_RESEARCH_MAX_SOURCES=18
- REVELAAI_WEB_MAX_BYTES=2097152
- REVELAAI_WEB_REALTIME_TTL=60 and REVELAAI_WEB_CACHE_TTL=900
- REVELAAI_WEB_MAX_REDIRECTS=4 and REVELAAI_ROBOTS_CACHE_TTL=21600 (optional overrides)

REVELAAI_WEB_USER_AGENT can override the crawler identification string. Realtime requests have a short cache lifetime and may bypass cache with force_refresh; date-window and geographic dimensions are part of the research cache key.

### API response metadata

The successful /api/ai response exposes the research result under meta.online and its source records under the response sources array. Key fields include:

- research_executed, research_complete, status, location, and time_window.
- research_plan, queries_executed, providers_used, provider_failures, and provider_count.
- progress with backend stages such as query planning, news/web search, research expansion, original-page inspection, evidence triage and report preparation.
- source_count, inspected_source_count, independent_domain_count, excluded_sources, and limitations.
- Per-source canonical URL, publisher, publication/update/retrieval timestamps, source class, geographical relevance, extraction status and verification status.

The progress array is a record of actual backend stages returned with the completed response; it is not a live token-by-token or server-sent-event stream. sufficient_source_coverage means the engine found relevant dated sources across multiple domains and inspected at least one page. It is not a claim that every individual assertion has been independently proven. Claim-level synthesis must cite the evidence, preserve disagreements and distinguish official statements from independent reports. When no sufficient evidence is found, status remains no_evidence or partial_evidence, with provider attempts and limitations retained.

### Verification

Run the new deterministic regression suite with:

python -m pytest -q tests/test_deep_research.py

The suite covers explicit-location precedence, missing “near me” location, coordinate permission, timezone validation, publication-date parsing, 24-hour filtering, university strike query expansion, article metadata extraction, SSRF/redirect safeguards, JavaScript fallback opt-in, adaptive search after historical-only results, honest empty-result reporting, and Gemini research-tool routing. It uses mocked provider responses and does not require paid search-provider credentials.
