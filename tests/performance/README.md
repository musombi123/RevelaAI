# RPSVI RevelaAI benchmark

**This is a small, billable-provider integration benchmark, not a capacity test.** It sends at most nine requests to the authenticated staging `POST /api/chat` endpoint and requires an explicit opt-in flag.

## Requirements

- Dedicated staging RevelaAI gateway using the same route entrypoint as the intended deployment.
- Dedicated synthetic RevelaCode identity accepted by RevelaAI's existing auth bridge.
- A staging bearer token for that identity.
- Staging model-provider credentials with a per-run quota/budget.
- A known staging HTTPS hostname.
- Staging conversation persistence enabled for the synthetic identity only.

The chat endpoint persists conversation turns. Never use a production token, production user ID, production domain or real personal/customer data.

## PowerShell

```powershell
$env:BASE_URL = "https://YOUR-REVELAAI-STAGING-HOST"
$env:EXPECTED_STAGING_HOST = "YOUR-REVELAAI-STAGING-HOST"
$env:ACCESS_TOKEN = "<staging-bearer-token>"
$env:TEST_USER_ID = "<synthetic-staging-user-id>"
$env:ENABLE_BILLABLE_AI_TESTS = "YES"
$env:TARGET_VUS = "1"
$env:ITERATIONS_PER_VU = "1"

k6 run tests/performance/chat-benchmark.js
```

The first run sends one AI request. Only after reviewing its cost, quota, metadata and result should the test lead increase the run up to the hard cap of 3 VUs × 3 iterations (9 requests).

## Recorded metrics

- End-to-end request duration.
- HTTP response waiting time.
- Successful response provider/model labels.
- Fallback count and fallback labels.
- Policy/manifest responses counted separately from generative inference.
- Unlabelled responses, HTTP failures and failed checks.

The chat endpoint is non-streaming. `response.timings.waiting` is **not true time-to-first-token**; it is the load generator's time waiting for response data. A future streaming-specific harness must record the first streamed token event.

## Interpretation

A provider/model label returned by the server is evidence of the route's reported final inference provider/model for that request; the health endpoint's configured model name alone is not enough. Keep direct manifest/policy responses separate. Repeat the same versioned prompt suite several times before comparing models. Record build SHA, environment, prompt revision, run date, provider, model, fallback status, token usage when returned, and pricing-sheet version.

Do not infer that a model is "best" from speed alone. Compare answer quality, latency, reliability, fallback frequency, context handling and cost per successful task. This script does not perform a model-quality evaluation and does not claim 100K AI concurrency.
