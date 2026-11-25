# RPSVI RevelaAI staging deployment

This is a separate manual staging deployment template. It does not alter or replace the production `render.yaml`.

## Create it

1. In Render, create a new independent Blueprint from the RevelaAI repository.
2. Select branch `verification/rpsvi-ai-benchmark` and Blueprint file `render.rpsvi-staging.yaml`.
3. Inspect the preview and confirm it creates only the service `revelaai-rpsvi-staging`. Do not sync or edit the production Blueprint.
4. Confirm the `0.5c-512mb` service plan price before applying. This is only a small always-on staging starting point, not a 100K concurrency configuration.
5. Provide the following secrets only through Render's protected Environment settings:
   - `CORS_ORIGINS`: exact staging frontend origin(s), comma-separated. The companion frontend template expects `https://revelacode-rpsvi-frontend.onrender.com`; confirm the actual Render hostname. Do not include production or wildcard origins.
   - `REVELAAI_SERVICE_KEY`: the same random staging-only service credential used by the staging RevelaCode backend.
   - `JWT_SECRET`: the staging backend's generated JWT secret only, if required by platform endpoints. Never use the production secret.
   - `MONGO_URI`: dedicated staging MongoDB credentials. The Smart Memory service uses the database named `revelai`; use an isolated staging cluster or a user restricted to that database. Do not point it at production.
   - `GEMINI_API_KEY`: staging provider credential with a small explicit usage quota/budget.
6. Verify `REVELACODE_BACKEND_URL` points to the actual staging RevelaCode backend URL. The authoritative auth bridge calls `/api/auth/me`; leaving the production URL would authenticate against real accounts.
7. Deploy manually, then check `/health` and `/capabilities`. These are preflight checks only; they do not prove that a model generation call succeeded.
8. Do not attach production Core Mesh services, daily learning, deep research, external search providers, payment systems or background schedulers to the initial benchmark.
9. Confirm the actual assigned hostname in Render before running the benchmark. Set `EXPECTED_STAGING_HOST` to that exact hostname.

The staging CORS implementation uses only explicitly configured origins when `ENVIRONMENT=staging`, and does not inherit the production default list. Production and non-staging environments retain their previous default-plus-configured behavior.

## Data and cost

The `POST /api/chat` endpoint writes a conversation turn to Smart Memory when enabled. Use a synthetic staging identity and isolated staging MongoDB. The benchmark refuses to run without `ENABLE_BILLABLE_AI_TESTS=YES`, an access token, a synthetic user ID and a staging hostname. The first profile is limited to nine AI requests maximum; begin with one request.

The non-streaming endpoint provides end-to-end and response-waiting metrics, not true time-to-first-token. A separate streaming test is needed for TTFT. Avoid broad concurrency tests against paid model-provider endpoints until request budgets and provider quotas are approved.
