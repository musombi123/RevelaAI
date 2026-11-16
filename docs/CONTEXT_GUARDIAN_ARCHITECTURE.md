# Context Guardian — Shared Intelligence Service

## Mission

Context Guardian is the provider-neutral workload preparation and context-management layer used by RevelaAI. It is not a model, provider, tool executor, document renderer, or code sandbox. It coordinates the context and execution plan that those existing systems consume.

## Workload contracts

| Workload | Preparation strategy | Required behaviour |
|---|---|---|
| Normal conversation | Direct / map-reduce | Keep system policy and latest user turn; compact older history first; preserve the user's full request. |
| Document processing | Section analysis | Keep source IDs, file metadata, offsets and section order; extract first, process bounded sections, synthesize only after every required section succeeds. |
| Programming | Code windowing | Preserve file paths, language, line/offset ranges and dependency context; never execute generated code in the planner. |
| Research | Evidence synthesis | Preserve source identity, URL/citation metadata and claims per source; distinguish retrieved evidence from synthesis. |
| Tool execution | Tool preparation | Build bounded arguments and context; the existing tool gateway remains the only executor and must enforce entitlement, authorization, approval, idempotency and audit policy. |

## Service boundary

The ai/context_guardian.py module provides deterministic request types and prepare_workload(). It uses the existing ai/context_resilience.py token estimation, history compaction and lossless text chunking primitives. It emits a serializable WorkloadPlan with strategy, source-preserving units, estimates, execution restrictions and warnings.

The planner is intentionally side-effect free:
- no provider/network calls;
- no filesystem or database access;
- no tool invocation;
- no code execution;
- no implicit network access;
- no source truncation or silent omission.

## Shared-service integration rules

1. Chat, productivity/document, workspace/programming, research and tool-gateway adapters call the same planner contract.
2. Adapters retain their existing authentication, entitlements, API schemas, storage, rendering and executor ownership.
3. Provider adapters may map/reduce prepared units using Gemini, HF, MVI or another configured provider. The planner itself never assumes Gemini.
4. A unit failure blocks final synthesis when that unit is required. Return an explicit partial-processing state with completed/failed unit IDs; never label incomplete work as complete.
5. Tool execution remains in the existing ai/gemini_tool_gateway.py / registered tool dispatch path. Context Guardian can prepare and validate context, but cannot grant permissions.
6. Programming execution remains in the existing isolated workspace/sandbox service. The planner cannot run source code.
7. Document creation remains in services/productivity_service.py; Context Guardian prepares and validates source context, not the final binary artifact.
8. Research retrieval remains in the existing research services; the planner preserves provenance and supports evidence synthesis, not fabricated citations.

## Implemented integration status

| Entry point | Current integration |
|---|---|
| Normal chat | Context Guardian compacts bounded conversation history before existing provider orchestration. The original user turn remains intact and is handled by the existing provider resilience layer. |
| Uploaded documents | PDF, DOCX, XLSX, PPTX and text extraction now create document plans with file identity and chunk counts. Extracted text is no longer silently cut at the old 90k model threshold; uploads above the explicit source cap are rejected. |
| Workspace documents | Markdown, Word/PDF, official documents, multiple-document PDF, PowerPoint and generated spreadsheet prompts use bounded map/reduce when the request requires multiple source units. |
| Programming | Workspace code-generation prompts use code-window planning. The Python sandbox prepares code and attached-file context before forwarding the unchanged payload to the existing isolated sandbox. |
| Research | Global research and RSS results carry evidence plans retaining URLs, titles, publishers, dates and citation identifiers. Retrieval remains in the existing research providers. |
| Tool execution | The existing Gemini tool gateway prepares bounded argument context before dispatch; its original authorization, entitlement, approval and audit path remains authoritative. |

## Rollout sequence

- Stage 1 — shared contract: complete. Provider-neutral workload model, strategies, lossless source units, fail-closed tool execution policy and regression tests.
- Stage 2 — chat adapter: complete for conversation history preparation; original user input and provider routing remain unchanged.
- Stage 3 — document/workspace adapters: integrated for uploaded document extraction, generated document formats, code-generation prompts and sandbox preflight.
- Stage 4 — research and tool adapters: integrated for evidence provenance and pre-dispatch argument preparation.
- Stage 5 — operations: partially implemented. Workspace map/reduce now reports completed unit IDs, failed unit identity and required-unit count, and blocks final synthesis on the first required-unit failure. Durable progress, correlation IDs, cancellation, bounded retry budgets and admin policy controls remain outstanding.

## Operational invariants

- Context overflow is not an upstream outage; report the correct failure category.
- Provider unavailability is not disguised as a successful result.
- Retry only bounded transient failures and never repeat side-effecting tools without idempotency protection.
- Never execute incomplete/truncated native tool calls.
- Never claim a document, research report, code change or tool action completed unless its required units and downstream executor have confirmed success.
- Log correlation IDs, workload kind, strategy, unit counts, durations and error codes; do not log secrets or raw private document content by default.


## Current configuration and limits

- `REVELAAI_MAX_DOCUMENT_SOURCE_CHARS`: maximum extracted upload size accepted by the document service; defaults to 240,000 characters and is capped at 500,000.
- `REVELAAI_CHAT_CONTEXT_TOKEN_BUDGET`: chat history preparation budget; defaults to 24,000 estimated tokens.
- `REVELAAI_CONTEXT_CHUNK_CHARS`: shared chat context chunk size; defaults to 24,000 characters.
- `REVELAAI_CONTEXT_MAX_CHUNKS`: shared chat context chunk ceiling; defaults to 32.
- Workspace map/reduce uses 6,000-character units and a maximum of 12 units per request. A failed unit aborts synthesis.
- Document upload planning uses 12,000-character units and a maximum of 32 units. Oversized sources fail explicitly rather than being silently truncated.
- Sandbox execution limits, isolation and timeout remain controlled by the existing sandbox service.
