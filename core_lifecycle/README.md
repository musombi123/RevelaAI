# Core Lifecycle — Legal & Research

> **Bounded Research Layer - Not a Completed Living System**

**Status:** research_mode=true · production_mode=false

This layer is additive. It does not replace USECT ZERO/ONE/TWO, the existing evidence ledger, Core Mesh, Evolver proposal workflow, Foundary review, Global Brain adapter, authentication or entitlement controls.

## Implemented in this delta

- Authenticated /revelaai/birth, /revelaai/sync, /revelaai/death, /revelaai/inherit and /revelaai/research/metrics routes.
- Persistent daughter and observation records using the existing RevelaAI SQLAlchemy database. Lifecycle operations fail closed unless REVELA_DATABASE_URL points to PostgreSQL. Do not rely on Render's ephemeral filesystem.
- Birth preflight probes ZERO, Genesis/ONE and Infinite Mind/TWO. Living Brain, Global Brain, Evolver and Foundary each require an explicit healthy runtime flag; missing flags are unhealthy.
- First five births per account remain pending operator review.
- Birth records declare a hub tool policy: Shamba → Shamba, Elimu → Elimu, Biashara → Biashara, Free → no tools/text-only. Enforcement inside the existing tool dispatcher is not yet integrated, so this is not a production entitlement boundary.
- Defensive-memory filtering and measured observation records. No raw payload, citizen identity, password, IP address or conversation is part of the inheritance schema.
- 30-day server-side lease records, warning schedule and expiry status transitions.
- Retirement preserves research evidence and all user-owned data. It does not claim to wipe device keys.

## Birth and device key custody

The device must generate its key pair locally using its platform cryptography provider and send only the public key. The private key must never be sent to RevelaAI or stored in this service. The server does not mint a substitute private key. The birth certificate is a server-side record bound to the submitted public key and device identifier digest.

A server-side lease is not proof of 30 days of offline execution. Offline operation requires a client runtime that verifies the signed certificate and expiry against a trusted clock policy. This repository layer does not yet ship a fully integrated browser, Android, desktop or USB key-wiping runtime.

## Expiry and death

check_expiry() records Day 25, Day 27 and Day 29 warnings and marks overdue instances expired. The scheduled job must be enabled by deployment after persistent PostgreSQL has been configured.

The server never deletes user files, school records, farm records, chats or unrelated keys. Because the private key is device-local by design, a device-side runtime must perform any local key deletion. The API can report expiry and request local cleanup; it cannot attest that a disconnected device erased a key.

A new daughter can be born after expiry/retirement. Expiry does not brick the user's device or account.

## Inheritance

A child can inherit only after the parent is retired/expired, the same authenticated account owns both records, and the request explicitly consents. Only pattern_id, attack_type, block_method, tool_born and generation are retained. Inheritance does not copy executable code or deploy Foundary tools. Foundary still requires its existing human review and approval before deployment.

The mother/child single-active-handler failover protocol is not implemented by this research layer. No active request routing is switched between Mothers and Daughters. This must remain a separate reviewed architecture change.

## Device transfer

Two-party device transfer (flash drive/Bluetooth) is not yet implemented. A PIN alone is not sufficient authorization. A complete implementation must use authenticated source and destination device keys, explicit Allow Transfer taps on both devices, a single-use transfer envelope, replay protection and server-confirmed source lock. Do not interpret device binding as transfer implementation.

## Research metrics

GET /revelaai/research/metrics?generation=G1 reports only observations recorded with evidence hashes. It does not invent benchmark counts. Offline days remain null until device-side signed telemetry exists. user_data_lost=0 means no loss event is recorded by this server; it is not independent proof that a device retained every local file.

A publishable comparison requires a fixed benchmark suite, repeated runs, false-positive accounting, independent evidence review and a defined denominator. Do not infer an 8×/50× improvement from generation labels alone.

## Deployment requirements

1. Configure REVELA_DATABASE_URL to durable PostgreSQL.
2. Configure all four explicit lifecycle health flags only after corresponding service readiness checks exist and pass:
   - REVELA_LIFECYCLE_LIVING_BRAIN_HEALTHY=true
   - REVELA_LIFECYCLE_GLOBAL_BRAIN_HEALTHY=true
   - REVELA_LIFECYCLE_EVOLVE_HEALTHY=true
   - REVELA_LIFECYCLE_FOUNDRY_HEALTHY=true
3. Ensure the existing ZERO/ONE/TWO dashboard reports all three reachable.
4. Keep operator IDs and secrets server-side. Do not add client-side service tokens.
5. Run lifecycle tests and inspect persistent audit records before any research trial.
6. Keep production mode disabled until human research/security review approves runtime, device key lifecycle, transfer protocol and evidence design.

## Safety boundaries

- Defensive-only; no hacking back.
- USECT TWO honeypot activity remains confined to RevelaCode-owned infrastructure.
- No citizen tracking or raw attacker identities.
- No autonomous execution or deployment of generated tools.
- No deletion of user files or hub data.
- Legal & Research scope only; no production-readiness claim.

## Current limitations / not accepted as complete

- Device-side 30-day offline enforcement and local key deletion.
- Runtime enforcement of the birth certificate hub tool policy against the existing tool dispatcher.
- Flash/Bluetooth two-device consent and atomic source locking.
- Single-active-handler Mother/Daughter failover.
- Independent readiness endpoints for Living Brain, Global Brain, Evolver and Foundary.
- Full device-attested offline-day and data-retention evidence.
- End-to-end acceptance tests on real Android/desktop devices.

**Merge state:** AWAIT_MERGE. This layer must not be represented as a completed Living System.
