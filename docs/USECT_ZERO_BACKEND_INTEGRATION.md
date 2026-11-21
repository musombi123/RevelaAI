# USECT-ZERO backend integration

The native FastAPI gateway exposes the model-free Go core through a bounded gateway. The core remains an independent service: the adapter does not execute candidate code, auto-deploy changes, operate hardware, or substitute a paid AI model.

## Safe-by-default configuration

The gateway has a code-owned integration path. Availability comes from the real Go core health response; the legacy `USECT_ZERO_ENABLED` flag no longer controls it. If the core address is missing or the service cannot be reached, the gateway returns a configuration/unavailable status instead of pretending the integration is disabled.

For local development, build and start the core from the repository root:

```sh
go -C core-zero test ./...
go -C core-zero vet ./...
go -C core-zero build -o core-zero/usect-zero ./cmd/usect-zero

# Use the same long, random value for both processes. Do not commit it.
export REVELAAI_CORE_SERVICE_TOKEN='replace-with-one-long-random-secret'
./core-zero/usect-zero -mode serve -root . -listen 127.0.0.1:8780
```

Set `REVELAAI_CORE_SERVICE_TOKEN` to the same long random value in the RevelaAI gateway and each local core process (ZERO, Genesis and Mind). First-party users do not supply this value: RevelaAI validates their existing login session with the authoritative RevelaCode `/api/auth/me` endpoint, then sends the shared credential and a fixed allowlisted scope to the core. The value must never be exposed to frontend code, mobile bundles or users.

The current Render Blueprint links `USECT_ZERO_URL` and `USECT_ZERO_BASE_URL` to the ZERO service's assigned HTTPS URL through `USECT_ZERO_PUBLIC_URL`. The adapter also retains support for a Render private `host:port` reference for deployments that deliberately use private networking. Do not expose the core's admin-token routes to untrusted clients. The Blueprint does not require a per-tool URL: RevelaAI routes each named capability through its internal ZERO dispatcher and fixed allowlisted core paths.

## Render Blueprint

The current `render.yaml` describes the public FastAPI RevelaAI gateway and a separate Go service named `usect-zero-core-free`. The gateway obtains the assigned HTTPS core URLs through Render service references. A single generated `REVELAAI_CORE_SERVICE_TOKEN` is supplied by the `revelaa-core-auth` environment group attached to RevelaAI, ZERO, Genesis and Mind. No ZERO admin token or brain token is provisioned.

**Current deployment durability limitation:** the free ZERO service has no attached persistent disk. Its `USECT_ZERO_DATA_DIR=./.revela-state/usect-zero` files are ephemeral and can be lost when the service restarts, spins down or redeploys. This does not disable the ZERO dispatcher, but key requests, issued-key records, approvals, evidence, audit logs and other local state must not be treated as durable until persistent storage is configured. Render persistent disks require a paid service plan; do not change the plan without explicitly reviewing the ongoing cost.

- After the Blueprint is synced and deployed, verify the public core health endpoint and then the authenticated gateway health/status routes.
- The new ZERO store starts empty. Data on a previous ephemeral or unreachable core instance is not automatically migrated; preserve/export it first if that instance can still be accessed.


The local HTTP URL above is suitable only when both processes share the same host/network namespace. In production, the Render Blueprint supplies `USECT_ZERO_URL` through the service reference to the assigned HTTPS URL. Do not expose the Go admin endpoints directly to the public internet or pass the service credentials to a browser. If the service crosses an untrusted network, use TLS and network access controls.

RevelaAI and the Go cores share only `REVELAAI_CORE_SERVICE_TOKEN` for internal service authentication. First-party scoped calls require a valid existing RevelaCode session; administrative routes additionally require the authoritative platform-admin check. RevelaAI attaches only the fixed scope selected by the route. Neither this service credential nor the user's bearer session is forwarded to the Go core.

## Production readiness checklist

- The current Blueprint uses the assigned HTTPS service URL. The core's admin routes still require server-side credentials and must never be called directly from a browser.
- Configure gateway/ingress rate limits for the public `POST /api/usect-zero/keys/request` route before accepting external traffic. The adapter bounds payloads but does not implement a shared, multi-instance rate limiter.
- The current Go core persists key requests, issued-key hashes, baseline, evidence and audit events as files under `core-zero/state/`, `core-zero/evidence/` and `core-zero/audit_log/`. On a host with ephemeral storage, those records can be lost on restart/redeploy. Use persistent storage with restricted permissions and backups, or move the storage layer to a durable database before production key issuance.
- Sync the Render Blueprint so the service URL and generated credentials are linked. Do not add a manual per-tool URL, manual enable flag or timeout override. Do not provision separate admin, brain or approval tokens.

## Backend routes

Mounted under `/api/usect-zero`:

| Backend route | Core route | Access boundary |
|---|---|---|
| `GET /health` | `GET /v1/health` | Public; absolute repository path is removed |
| `POST /keys/request` | `POST /v1/keys/request` | Public intake; request stays pending, no key issued |
| `GET /keys/requests` | `GET /v1/keys/requests` | Existing authoritative platform-admin check |
| `GET /keys/issued?status=active` (also `revoked` or `expired`) | `GET /v1/keys/issued` | Logged-in RevelaCode platform admin; gateway attaches shared service credential; metadata only |
| `POST /keys/requests/{id}/approve` | Core approval route | Logged-in platform admin + explicit `ISSUE_KEY` confirmation |
| `POST /keys/issued/{id}/revoke` | Core revocation route | Logged-in platform admin + explicit `REVOKE_KEY` confirmation |
| `GET /scan` | `GET /v1/scan` | Existing RevelaCode session + gateway-assigned `scan:read`; optional developer API key remains supported |
| `GET /diagnostics` | `GET /v1/diagnostics` | Existing RevelaCode session + gateway-assigned `scan:read`; bounded, read-only diagnostics |
| `POST /heal/baseline` | Core baseline route | Logged-in platform admin; gateway attaches shared service credential |
| `POST /heal/proposals` | `POST /v1/heal/proposals` | Existing RevelaCode session + gateway-assigned `heal:propose` |
| `POST /heal/proposals/{id}/approve` | Core restore approval route | Platform admin + server-side admin token and core confirmation rules |
| `GET /assemble/templates` | `GET /v1/assemble/templates` | Go core validates `scan:read`; read-only versioned catalog and template validation status |
| `GET /assemble/boards` | `GET /v1/assemble/boards` | Go core validates `scan:read`; generic board-family profiles, voltage metadata and explicit unverified pin-map status |
| `POST /assemble` | `POST /v1/assemble` | Existing RevelaCode session + gateway-assigned `assemble:propose`; optional exact template version and review-only manifest |
| `POST /radar/compare` | `POST /v1/radar/compare` | Existing RevelaCode session + gateway-assigned `radar:compare` |
| `POST /bridge/plan` | `POST /v1/bridge/plan` | Existing RevelaCode session + gateway-assigned `bridge:propose` |
| `POST /mind/compile` | `POST /v1/mind/compile` | Existing RevelaCode session + gateway-assigned `mind:compile` |

The diagnostics report samples at most 50 paths per drift category while retaining full counts, omits absolute repository roots, and only probes USECT-ZERO data directories with temporary files that are removed immediately. Drift is informational and is never automatically repaired. Assembly is driven by the versioned in-code curated registry; invalid or unregistered target/version pairs are rejected, BOM wire quantities are checked against connection count, pin endpoints and connection references are validated, and the generated manifest records that hardware has not been verified. Board profiles are generic family-level references rather than exact manufacturer pin maps. If a template includes manufacturer-backed supply and logic limits, declared voltage conflicts block generation; missing limits or datasheet review are marked for human verification. These checks do not certify hardware compatibility. Existing files are not overwritten. Requests and responses are bounded; the native FastAPI gateway exposes an explicit set of routes mapped to `/v1/` endpoints, and the client rejects non-versioned or traversal paths; redirects are not followed; HTTP calls have short timeouts. The adapter forwards only `X-API-Key` for external developer operations. The gateway checks the user's session and platform-admin role where required, then attaches the single shared server credential. User Authorization headers are never forwarded to the Go core.

## What this first backend pass does not do

- It does not start or compile the Go process inside the FastAPI worker.
- It does not create a Render service or change deployment infrastructure automatically.
- The React admin console consumes the FastAPI gateway; the core service itself does not serve a separate admin dashboard.
- It does not make the existing Meta-Engineer or Brain OS routes depend on USECT-ZERO.

Deploy the Go core services and sync the Render Blueprint. The Blueprint supplies the service URLs and one shared server-side gateway credential through `revelaa-core-auth`. The user signs in only once through the existing RevelaCode session; no core API token is entered by the user. Optional external developer API keys and enrolled-device credentials remain separate product grants.


## Deployment wiring (automatic)

The Render Blueprint provisions one `REVELAAI_CORE_SERVICE_TOKEN` in the `revelaa-core-auth` environment group. The group is attached to RevelaAI, ZERO, Genesis and Infinite Mind. The shared value authenticates first-party service-to-service traffic only; it is not a user login token and must never appear in a frontend, APK, desktop bundle or user setting.

After the Blueprint is applied, remove the retired `USECT_ZERO_ADMIN_TOKEN`, `USECT_ZERO_BRAIN_TOKEN` and other per-core admin/approval-token variables from the Render services. The new application code no longer reads them. Rotate or revoke the old values according to your deployment's secret-management process.

First-party ZERO tools use the user's existing RevelaCode session and a fixed gateway-selected scope: `scan:read`, `heal:propose`, `assemble:propose`, `radar:compare`, `bridge:propose` and `mind:compile`. The Go core rejects an unapproved or mismatched scope. Optional developer API keys and enrolled-device credentials remain independent integrations.

Health is determined by the real `/v1/health` response; a missing service address or unreachable core remains an explicit error rather than a synthetic healthy status. The legacy `USECT_ZERO_ENABLED` and `USECT_ZERO_TIMEOUT_SECONDS` variables no longer control runtime behavior.
