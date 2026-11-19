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
