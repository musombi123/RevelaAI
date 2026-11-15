# FixPoint — model-free product and engineering specification

**Product:** FixPoint by RevelaCode Software Solutions  
**Positioning:** Evidence-led diagnostics and controlled repair for technicians and IT teams.  
**Tagline:** Diagnose with evidence. Repair with control.  
**Architecture decision:** deterministic tools only. No Ollama, local LLM, hosted LLM, model download, inference server or model credential is required for any FixPoint workflow.

## 1. Reuse-first implementation decision

FixPoint is the commercial product layer built on the existing RevelaAI Portable Field Engine. It is not a second diagnostic engine and must not fork or duplicate the USECT cores, Guardian, Python evidence companion, vulnerability feed verifier, or Meta Engineer finding hand-off.

Existing capabilities to reuse:
- Native Go Field Engine and platform build pipeline.
- Guardian-first authorization and local-only scope.
- Host and network metadata inventory.
- Bounded file hashing and evidence references.
- Versioned finding contract and authenticated Meta Engineer review hand-off.
- Signed offline vulnerability-feed verification and exact package matching.
- Existing Python case/evidence companion and Workspace Auditor.
- Existing portfolio diagnostics viewer and USB release pipeline.

The website repository is a presentation, documentation and release surface. The authoritative engine remains in musombi123/RevelaAI.

## 2. Product boundaries

FixPoint Field is the offline USB/portable edition. FixPoint Desktop is the local operator workspace. FixPoint Command is a later optional fleet/reporting service. All three use the same diagnostic contracts and engine.

Core diagnostics must function without network access. Optional cloud services may support licensing, signed intelligence distribution, team administration and fleet reporting; they must never be required to inspect a local machine or read a local report.

No silent USB autorun, ambient network scanning, remote command execution, credential collection, private-file upload, security-control disabling, unknown software removal or automatic repair.

## 3. MVP customer and workflow

Initial buyer: independent computer repair technicians and small IT service providers.

1. Technician launches FixPoint on a machine they own or are authorized to service.
2. Technician chooses a bounded diagnostic profile and explicitly confirms the target.
3. Engine collects the minimum required system metadata and event evidence.
4. Deterministic rules produce findings with evidence, confidence, limitations and a next action.
5. Technician reviews a repair proposal and its risk, prerequisites and expected side effects.
6. Any supported repair requires explicit approval, a precondition check, backup, transaction record and postcondition verification.
7. Technician exports a customer-ready report and retains a local device/case history.

## 4. MVP diagnostic profiles

- System overview: OS/build, CPU, memory and storage capacity.
- Storage: available capacity, supported health indicators and relevant system errors. Do not claim SMART health when the platform or device does not expose it.
- Startup and services: service-state inventory for a fixed Windows allowlist (RPC, Event Log, Base Filtering Engine, Defender and selected supporting services); report only evidence-backed state observations. Startup inventory remains a later collector task. Never start, stop, enable, disable or reconfigure services automatically.
- Reliability: bounded Windows System/Application Critical and Error event samples, repeated provider/event-ID correlation, and application crash evidence. Event message text is excluded from the exported report.
- Network: physical adapter status, local IPv4 addresses, configured gateway and DNS server inventory; no external connectivity probes or scanning. Missing configuration is reported as an informational observation.
- Software inventory: installed package metadata from supported platform sources.
- Vulnerability matching: reuse the signed offline feed and exact-match semantics; explicitly disclose inventory and matching coverage gaps.
- Windows readiness: supported hardware/OS requirements, with source and timestamp for every checked property.

Every finding must include a stable rule ID, severity, category, affected component, evidence references, observation time, explanation, confidence/limitations, recommended next step, repair availability and verification method. A suspicion is not a confirmed malware verdict.

## 5. Repair safety contract

MVP starts read-only. A repair adapter may be introduced only for a narrowly defined, reversible operation.

A repair transaction must bind the exact target/resource, action/parameters, expected pre-change state, policy decision/risk, backup location/digest, explicit approval and expiry, execution result, postcondition verification, rollback result and audit reference.

Reject stale preconditions, path traversal, symlinks, untrusted scripts, unsupported resources and actions outside the allowlist. Never imply a repair succeeded until the postcondition is measured. Keep the existing source-repair plan workflow; do not create a second transaction system.

## 6. Commercial packaging

Initial pricing hypotheses (validate with pilot customers; not committed prices):
- Free: basic read-only diagnostics and limited local reports.
- Solo: KES 1,499/month — expanded profiles, repair playbooks and case history.
- Shop: KES 4,999/month — small-team workflow, customer/device history and branded reports.
- MSP: negotiated — multi-customer reporting, roles and optional fleet functions.

Do not block core offline diagnostics behind an online subscription check. Licensing should gate premium workflow/reporting features, not prevent access to a user's local evidence or exported reports.

## 7. MVP delivery gates

### Gate A — source audit
Map current Go commands, platform collectors, finding schema, Guardian checks, repair plan implementation, tests and release packaging. Mark each capability implemented, partial, missing or unverified. Do not duplicate existing features.

### Gate B — diagnostic profiles
Implement only missing deterministic Windows collectors/rules. Add fixtures and tests for normal, degraded, missing-permission, unsupported-platform and malformed-data cases. Every collector must be bounded, read-only and explicit about unavailable evidence.

### Gate C — safe repair
Extend the existing transaction mechanism only where a concrete supported repair can satisfy preconditions, backup, approval, rollback and verification. No general-purpose command runner.

### Gate D — operator experience
Expose the existing engine through a compact FixPoint workflow, with scan profiles, findings, evidence, repair review, transaction history and report export. Preserve the current USB launchers and Python evidence companion.

### Gate E — pilot and release
Test on a representative set of Windows devices and with at least 10 repair technicians. Track false positives, unsupported evidence, diagnostic duration, repair verification and rollback. Release only from a tested commit with checksums and platform-specific smoke-test evidence.

## 8. Acceptance criteria

- No model runtime, model files, inference API or model credentials in the FixPoint execution path.
- Offline diagnostics work with network disconnected.
- No target is inspected until explicitly selected/authorized.
- Read-only mode is the default and is enforced by the engine, not just the UI.
- Findings reference evidence and disclose confidence/coverage limitations.
- Repairs are allowlisted, explicitly approved, backed up, logged and verifiable.
- Existing finding schema and Meta Engineer review contract remain compatible.
- Existing Go, Python, Windows package and portfolio CI continue to pass.
- USB release contains no customer evidence, credentials or private keys.

## 9. First engineering task

Complete the source-level inventory in the existing native engine and map each FixPoint MVP requirement to the exact implementation file and test. Then implement the highest-value missing deterministic Windows diagnostic profile. Do not begin with a new cloud dashboard or a second database.
