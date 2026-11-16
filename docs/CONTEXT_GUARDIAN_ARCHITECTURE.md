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

## Rollout sequence

- Stage 1 — shared contract (this change): provider-neutral workload model, strategies, lossless source units, fail-closed tool execution policy and regression tests.
- Stage 2 — chat adapter: route normal chat history and long user input through the shared plan while preserving current chat response and memory contracts.
- Stage 3 — document/workspace adapters: use the same plan for uploads, document generation, code tasks and dataset analysis; preserve file/source metadata end-to-end.
- Stage 4 — research and tool adapters: preserve evidence provenance and pass prepared arguments to the existing authorized gateway.
- Stage 5 — operations: expose per-workload telemetry, unit progress, provider failures, cancellation, retry budgets and admin policy controls.

## Operational invariants

- Context overflow is not an upstream outage; report the correct failure category.
- Provider unavailability is not disguised as a successful result.
- Retry only bounded transient failures and never repeat side-effecting tools without idempotency protection.
- Never execute incomplete/truncated native tool calls.
- Never claim a document, research report, code change or tool action completed unless its required units and downstream executor have confirmed success.
- Log correlation IDs, workload kind, strategy, unit counts, durations and error codes; do not log secrets or raw private document content by default.
