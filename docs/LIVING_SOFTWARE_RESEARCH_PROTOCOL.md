# Living Software Research Protocol

**RevelaCode Research Lab — Mombasa, Kenya**  
**Protocol version:** 1.0  
**Implementation review date:** 17 November 2026

## 1. Research question

Can a defensive software instance preserve useful, evidence-backed security knowledge across controlled generations without inheriting attacker code, increasing its authority, or modifying production systems without human approval?

The project is an investigation into bounded software lifecycles and defensive knowledge inheritance. The biological terms *parent*, *child*, *birth* and *retirement* describe a research model. They do not mean that software is biologically alive.

## 2. What the current implementation does

The Living Systems Lab adds a durable lifecycle ledger to the existing RevelaAI MongoDB database. It does not create a second database, a second user identity system, or a second executable tool registry.

The authenticated lifecycle API is mounted through the existing RevelaAI ASGI application and reuses the current RevelaCode session identity, Core Mesh operator allowlist and Evolver entitlement.

| Lifecycle operation | Current code-level behaviour |
|---|---|
| Birth | Creates a lineage record with a system identifier, artifact SHA-256, generation, owner, parent reference and a lease of at most 30 days |
| Observation | Records a benchmark identifier, normalized defensive test class, outcome, source and evidence hash |
| Learning candidate | A blocked/detected observation can nominate one of a fixed set of defensive control identifiers |
| Memory review | An authenticated operator must approve specific evidence-backed control identifiers with a written rationale |
| Inheritance | A child may inherit only approved control identifiers and evidence hashes from its own retired/expired parent, after explicit owner consent |
| Retirement | Changes the instance state and records a reason; it preserves research records and user data |
| Expiry | The API marks overdue instances expired when the lifecycle store is read; it does not delete records or wipe keys |

### Safety boundaries

- No attacker code, exploit payload, raw request body, IP address, credentials, user prompt or user file is copied into inherited memory.
- Inherited memory is metadata identifying defensive controls, not executable code or an instruction to attack.
- An instance cannot inherit from a parent that is still alive.
- An instance cannot inherit without owner consent and a human-approved parent memory review.
- The research ledger cannot deploy a change, rewrite production source, merge code, operate hardware or change user permissions.
- Retirement does not erase user data or keys. Any future cryptographic key revocation must be a separately specified and tested device operation.

## 3. What is not yet proven or implemented

The lifecycle ledger is a control-plane research prototype. The following are **not** current claims:

1. **Thirty days of offline survival:** the API records a lease expiry timestamp. It does not yet ship a standalone offline daughter runtime or enforce an offline lease on a device.
2. **Device transfer:** there is no demonstrated PIN-protected A-to-B device transfer in this lifecycle service.
3. **Attack-blocking performance:** no attack-blocking totals or generation-to-generation improvement percentages are asserted by this protocol.
4. **Fifty-fold improvement:** no 50× claim is made. A ratio is meaningful only when a pre-registered benchmark, identical test set, baseline, false-positive count and reproducible evidence are available.
5. **Autonomous tool creation:** the existing Foundry/Genesis workflow remains a human-reviewed proposal/publication pipeline. A lifecycle record does not cause a new tool to be built or activated.
6. **Complete ecosystem protection:** Sci-Core and the platform boundary provide separate defensive controls, but no single scan or IP-block feature proves that every RevelaCode service, client, dependency and deployed device is protected.

## 4. Experiment design

### 4.1 Test environment

Use an isolated, owner-controlled lab. Run the same versioned fixture set against each generation. Do not attack public systems or third-party accounts.

For every run, retain:
- benchmark/run ID;
- exact artifact SHA-256;
- source category (synthetic fixture, controlled lab, or production telemetry);
- normalized test class and observed outcome;
- evidence artifact SHA-256;
- software version and configuration used by the test harness.

Do not store raw malicious payloads, user credentials, IP addresses or personal data in the lifecycle ledger.

### 4.2 Observation taxonomy

The initial defensive test classes are authentication brute force, SQL injection, cross-site scripting, path traversal, request-rate abuse, unsafe deserialization, dependency vulnerability, malformed input and other.

Each case receives exactly one outcome:
- **Blocked:** the control prevented the test action.
- **Detected:** the system detected the case but did not block it.
- **Missed:** the case was not detected or blocked.
- **False positive:** a benign test was incorrectly classified as hostile.

A blocked/detected observation may nominate a control from the fixed defensive catalog: authentication rate limit, parameterized queries, output encoding, path allowlist, request-body limit, dependency patch, MFA requirement or manual triage.

### 4.3 Generational procedure

**Generation 1:** create a root instance with the artifact hash and lease. Run a pre-registered benchmark. Record every case and its evidence hash. Review the candidate defensive controls. Retire the instance explicitly.

**Generation 2:** create a child from the retired parent. The owner must consent. A reviewer must have approved the parent memory. The child receives only the approved control identifiers and evidence hashes. Run the same benchmark plus a separately identified holdout set.

**Generation 3:** repeat the same procedure from Generation 2. Keep training and holdout fixtures separate. Never evaluate a generation solely on cases used to select its inherited controls.

The API can store more generations, but every generation still requires a new artifact hash, an eligible parent, consent and review.

## 5. Metrics and reporting

Report raw counts first. For a test set with blocked, detected, missed and false-positive outcomes:

- Cases faced = blocked + detected + missed.
- Block rate = blocked / cases faced.
- Detection rate = (blocked + detected) / cases faced.
- False positives are reported separately; they must not be hidden inside a success rate.

Break every metric down by test source. Do not combine synthetic fixtures, controlled-lab exercises and production telemetry into one number without labeling the sources.

Compare generations only when the benchmark, test distribution, artifact identity, measurement procedure and operating conditions are comparable. Report confidence intervals or repeated-run variation for claims that go beyond simple fixture counts.

The API labels submitted evidence **operator_recorded_not_independently_attested**. An evidence hash makes an artifact identifiable; it does not prove that the artifact is correct or that the reported observation happened.

## 6. Ethics and governance

- Only systems and devices owned or explicitly authorized by the research operator may be tested.
- No hacking back, persistence on third-party systems, citizen tracking or public honeypot operation is part of this experiment.
- Any honeypot work must remain on infrastructure controlled by RevelaCode and must not collect unnecessary personal data.
- Inheritance requires explicit owner consent and a human review decision.
- Defensive controls remain recommendations/lineage metadata until they pass the existing security review and release process.
- Physical hardware work requires separate device-owner consent, hardware-specific safety checks and supervised validation.
- On retirement, preserve the audit and evidence history. Do not delete user files or silently destroy device credentials.

## 7. Safe abstract for the paper

> We describe a bounded lifecycle ledger for defensive software experiments within RevelaAI. The implementation records software-instance lineage, controlled security observations, human-reviewed defensive memory and explicit retirement. A child instance can inherit only allowlisted defensive control identifiers and evidence hashes from a retired parent, with owner consent and a recorded review decision. The lifecycle service uses the existing RevelaAI MongoDB store and RevelaCode operator identity. It does not execute inherited code, modify production systems or erase user data at retirement. This paper defines the experiment protocol and the limits of the current implementation. Offline device survival, device-to-device transfer and comparative attack-blocking performance remain empirical questions to be evaluated in isolated, reproducible tests.

## 8. Evidence rule for publication

The earlier illustrative Generation 1/2/3 values (including 12, 58, 112, 95 and any 8×/47×/50× statements) are placeholders, not results. Do not copy them into an abstract, results table, presentation or grant application.

Publish a results table only after the actual benchmark artifacts, run IDs, source categories, test totals, false positives, missed cases and generation lineage have been retained and independently reviewed. A small reproducible result is more valuable than a large unsupported number.
