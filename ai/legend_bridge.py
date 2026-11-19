"""RevelaAI's lightweight primary-route client for Legend Home/Child."""
from __future__ import annotations
import json
import os
import urllib.error
import urllib.request

def generate_verified(message: str) -> dict | None:
    base=os.getenv("LEGEND_API_BASE","").strip().rstrip("/")
    if not base or not message:
        return None
    payload={"inputs":message}
    headers={"Content-Type":"application/json"}
    key=os.getenv("LEGEND_API_KEY","").strip()
    if key:
        headers["X-Child-Key"]=key
        headers["X-Child-Id"]=os.getenv("LEGEND_CHILD_ID","revelaai").strip()
    request=urllib.request.Request(base+"/legend/generate",data=json.dumps(payload).encode("utf-8"),headers=headers,method="POST")
    try:
        with urllib.request.urlopen(request,timeout=float(os.getenv("LEGEND_REQUEST_TIMEOUT","1.8"))) as response:
            data=json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError,TimeoutError,ValueError,OSError):
        return None
    if not data.get("verified") or data.get("answer") is None:
        return None
    answer=data.get("answer")
    if isinstance(answer,(dict,list)):
        answer=json.dumps(answer,ensure_ascii=False)
    return {
        "response":str(answer),
        "confidence":"high",
        "intent":"legend_verified",
        "domain":"general",
        "provider":"revelacode-legend",
        "model":"legend-tlang",
        "legend_template":data.get("template_used"),
        "legend_verified":True,
        "fallback_used":False,
    }

def learn_from_gemini(user_message: str, teacher_answer: str, modality: str = "text") -> dict | None:
    """Ask Gemini to synthesize a bounded method candidate, then import to Legend verifier."""
    if os.getenv("LEGEND_LEARNING_ENABLED","true").strip().lower() in {"0","false","no","off"}:
        return None
    base=os.getenv("LEGEND_API_BASE","").strip().rstrip("/")
    child_key=os.getenv("LEGEND_API_KEY","").strip()
    child_id=os.getenv("LEGEND_CHILD_ID","revelaai").strip()
    if not base or not child_key or not user_message or not teacher_answer:
        return None
    if len(user_message)>4000 or len(teacher_answer)>8000:
        return None
    allowed=["add","subtract","multiply","divide","percentage_of","percentage_change","average","minimum","maximum","sort_ascending","sort_descending","unique","count","word_count","uppercase","lowercase","reverse_text","celsius_to_fahrenheit","fahrenheit_to_celsius","km_to_miles","miles_to_km","kg_to_pounds","pounds_to_kg","implies","logical_and","logical_or","logical_not","absolute","round_number","greater_than","less_than","equals","identity"]
    system=(
        "You are RevelaCode Legend's method synthesizer. Convert a fallback teacher answer into a compact, "
        "bounded T-Lang v1 procedure ONLY if it can be expressed entirely using this operation allowlist: "
        + json.dumps(allowed) + ". Do not invent a procedure for arbitrary language, image, audio, or video outputs. "
        "Return JSON only: {candidate: object|null, reason: string}. A candidate must contain version='tlang/1', "
        "id, domain, task, triggers (specific phrases), inputs (typed schema), steps (allowlisted operations), "
        "result, tests (at least 2 independently calculable cases), provenance. Tests must be correct and executable. "
        "Never return source code, weights, raw datasets, or tool invocation claims. Return null when no deterministic "
        "procedure can be verified from the lesson."
    )
    prompt=json.dumps({"request":user_message,"Gemini_answer":teacher_answer,"modality":modality},ensure_ascii=False)
    try:
        from ai.ai_client import ask_gemini
        extraction=ask_gemini(prompt,system_prompt=system)
        if not extraction.get("success"):
            return {"status":"teacher_extraction_failed","error_code":extraction.get("error_code")}
        text=str(extraction.get("response") or "").strip()
        if text.startswith("```"):
            text=text.strip("```")
            if text.lower().startswith("json"): text=text[4:].strip()
        data=json.loads(text)
        candidate=data.get("candidate")
        if not isinstance(candidate,dict):
            return {"status":"not_learnable","reason":str(data.get("reason") or "No deterministic T-Lang candidate")}
        request=urllib.request.Request(base+"/v1/devour/import",data=json.dumps({"candidate":candidate,"modality":modality,"teacher_model_id":"Gemini","submit_home":True}).encode("utf-8"),headers={"Content-Type":"application/json","X-Child-Id":child_id,"X-Child-Key":child_key},method="POST")
        with urllib.request.urlopen(request,timeout=8) as response:
            imported=json.loads(response.read().decode("utf-8"))
        return imported
    except (urllib.error.URLError,TimeoutError,ValueError,KeyError,TypeError,OSError):
        return {"status":"learning_failed"}
