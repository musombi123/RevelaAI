import http from "k6/http";
import { check, fail } from "k6";
import { Counter, Trend } from "k6/metrics";
import { requireStagingBaseUrl } from "./staging-target.js";

const baseUrl = requireStagingBaseUrl();
const accessToken = String(__ENV.ACCESS_TOKEN || "").trim();
const userId = String(__ENV.TEST_USER_ID || "").trim();
const enabled = String(__ENV.ENABLE_BILLABLE_AI_TESTS || "").trim();

const targetVus = Number(__ENV.TARGET_VUS || 1);
const iterationsPerVu = Number(__ENV.ITERATIONS_PER_VU || 1);

if (enabled !== "YES") {
  fail("Set ENABLE_BILLABLE_AI_TESTS=YES to explicitly approve bounded model-provider usage.");
}
if (!accessToken || !userId) {
  fail("ACCESS_TOKEN and TEST_USER_ID are required for a dedicated synthetic staging identity.");
}
if (!Number.isInteger(targetVus) || targetVus < 1 || targetVus > 3) {
  fail("TARGET_VUS must be from 1 to 3 for the initial AI benchmark.");
}
if (!Number.isInteger(iterationsPerVu) || iterationsPerVu < 1 || iterationsPerVu > 3) {
  fail("ITERATIONS_PER_VU must be from 1 to 3.");
}
if (targetVus * iterationsPerVu > 9) {
  fail("This first benchmark is capped at nine total AI requests.");
}

const endToEnd = new Trend("ai_end_to_end_ms", true);
const responseWaiting = new Trend("ai_response_waiting_ms", true);
const reportedInference = new Counter("ai_reported_inference_count");
const policyResponse = new Counter("ai_policy_response_count");
const unlabelledResponse = new Counter("ai_unlabelled_response_count");
const fallbackResponse = new Counter("ai_fallback_response_count");

const prompts = [
  "In no more than 70 words, explain why database indexes can improve read-query performance and give one simple example.",
  "In no more than 70 words, explain the difference between authentication and authorisation in a multi-tenant application.",
  "In no more than 70 words, describe two safe ways to reduce API latency without weakening access control."
];

const POLICY_PROVIDERS = new Set([
  "revelaai-manifest",
  "revelaai-hub-identity"
]);

export const options = {
  scenarios: {
    bounded_ai_benchmark: {
      executor: "per-vu-iterations",
      vus: targetVus,
      iterations: iterationsPerVu,
      maxDuration: "4m"
    }
  },
  thresholds: {
    http_req_failed: ["rate<0.05"],
    ai_end_to_end_ms: ["p(95)<20000"],
    checks: ["rate>0.90"]
  }
};

export default function () {
  const prompt = prompts[(__VU + __ITER) % prompts.length];
  const payload = {
    message: prompt,
    hub: "general",
    userId,
    sessionId: "rpsvi-ai-benchmark-" + __VU
  };

  const response = http.post(
    baseUrl + "/api/chat",
    JSON.stringify(payload),
    {
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        Authorization: "Bearer " + accessToken
      },
      timeout: "90s",
      tags: { profile: "rpsvi-ai-benchmark", endpoint: "/api/chat" }
    }
  );

  endToEnd.add(response.timings.duration);
  responseWaiting.add(response.timings.waiting);

  let body = null;
  try {
    body = response.json();
  } catch (_error) {
    body = null;
  }

  const data = body && typeof body === "object" && body.data && typeof body.data === "object"
    ? body.data
    : {};
  const provider = String(data.provider || "").trim().slice(0, 80);
  const model = String(data.model || "").trim().slice(0, 120);
  const isSuccess = response.status >= 200 && response.status < 300 && body && body.status === "success";
  const isPolicy = POLICY_PROVIDERS.has(provider);
  const hasInferenceLabel = Boolean(provider && model) && !isPolicy;
  const fallback = Boolean(data.fallback || data.text_only_fallback);

  if (isPolicy) policyResponse.add(1);
  else if (hasInferenceLabel && isSuccess) {
    reportedInference.add(1, {
      provider,
      model,
      fallback: String(fallback)
    });
  } else {
    unlabelledResponse.add(1);
  }
  if (fallback) fallbackResponse.add(1, { provider: provider || "unknown", model: model || "unknown" });

  check(response, {
    "AI endpoint returns 2xx": (r) => r.status >= 200 && r.status < 300,
    "AI endpoint reports success": () => Boolean(isSuccess),
    "generated response identifies provider and model": () => Boolean(isSuccess && hasInferenceLabel)
  });
}
