# RevelaAI

RevelaAI is the AI service layer for the RevelaCode ecosystem. It provides authenticated AI capabilities and server-side orchestration while keeping the main RevelaCode application backend and AI service responsibilities separate.

## Responsibilities

- Serve AI and assistant capabilities to authenticated RevelaCode clients.
- Integrate supported model providers through server-side configuration.
- Expose controlled routes for chat, tools, voice/vision workflows, and domain-specific assistance where implemented.
- Keep provider credentials, service-to-service tokens, and private core endpoints on the server.
- Provide operator-facing health and integration status without exposing secrets.

## Core Mesh

The repository contains the gateway and integration code for the USECT Core Mesh:

| Component | Responsibility |
|---|---|
| Core-Zero | Defensive/body layer and guarded execution boundary |
| Genesis / Core-One | Invention and capability proposals; proposals do not auto-merge |
| Infinite Mind / Core-Two | Higher-level reasoning and guarded evolution proposals |
| RevelaAI gateway | Authenticated client-facing integration and orchestration |

The root `render.yaml` blueprint defines the public gateway and private Go core services. Keep the cores private. The gateway uses Render private service references and server-side credentials; do not expose private service URLs or tokens to the browser.

Useful operator routes documented by the implementation include:

- `GET /api/core-mesh/dashboard` — safe status for ZERO, ONE, and TWO.
- `POST /api/core-mesh/genesis/invent` — submit an invention demand and receive a proposal.
- `POST /api/core-mesh/mind/evolve` — request a guarded evolution proposal.

A healthy gateway alone does not prove that all three cores are reachable. Verify each service health endpoint and the Core Mesh dashboard after deployment. Updating `render.yaml` does not by itself provision services or apply environment changes; sync the Render Blueprint and verify the resulting service configuration.

## Repository layout

The repository is organised around the gateway entry points and service modules, including:

- `app.py` and `asgi.py` — application entry points.
- `fastapi_routes/`, `routes/`, and `services/` — API and service layers.
- `core-zero/`, `core-one/`, `core-two/`, and related core modules — mesh integration and core implementation.
- `config/`, `schemas/`, and `workflows/` — configuration, contracts, and workflow definitions.
- `tests/` — automated tests.

Use the actual module and deployment configuration as the source of truth; this overview does not imply that every listed capability is enabled in every environment.

## Development and operations

- Python dependencies are declared in `requirements.txt`.
- Deployment topology is declared in `render.yaml`.
- Keep secrets in the deployment provider's secret/environment configuration. Never commit credentials or production data.
- Preserve authentication, authorization, tenant boundaries, API contracts, and service isolation.
- Do not silently add a second database owner or move RevelaCode backend responsibilities into this service.
- Do not claim a core is operational without live health and integration evidence.

For local setup, inspect the entry point and environment requirements for the service being worked on, install the declared dependencies, and run the relevant tests under `tests/`. Do not copy production secrets into local files or commits.

## Security

Report suspected vulnerabilities privately to the repository maintainers. Do not publish credentials, tokens, private endpoints, or exploitable details in public issues.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) before participating.

## Licence

The original RevelaAI source and materials are proprietary and all rights are reserved. Third-party dependencies and assets remain subject to their own licences. See [LICENSE](LICENSE).
