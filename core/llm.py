import json
import re
import time

import requests

from . import config


class LLMError(Exception):
    pass


def chat(messages, temperature=0.8, max_tokens=2500):
    if not config.LLM_API_KEY:
        raise LLMError("LLM_API_KEY (or OPENROUTER_API_KEY) is not set")
    headers = {
        "Authorization": f"Bearer {config.LLM_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/omartrai/SocialManager",
        "X-Title": "Social Manager",
    }
    # LLM_MODEL may list fallbacks: "model-a,model-b". Free models often answer empty or 429; then try the next one.
    models = [m.strip() for m in config.LLM_MODEL.split(",") if m.strip()] or ["openrouter/free"]
    last = None
    for attempt in range(4 + 2 * (len(models) - 1)):
        model = models[min(attempt // 2, len(models) - 1)] if len(models) > 1 else models[0]
        body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        try:
            r = requests.post(f"{config.LLM_BASE_URL}/chat/completions", headers=headers, json=body, timeout=120)
            if r.status_code in (429, 500, 502, 503, 504):
                last = f"{model} {r.status_code}: {r.text[:300]}"
                time.sleep(4 * (attempt % 2 + 1))
                continue
            if r.status_code >= 400:
                raise LLMError(f"LLM {r.status_code}: {r.text[:500]}")
            data = r.json()
            text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            if not text.strip():
                last = f"{model}: empty response"
                time.sleep(2)
                continue
            return text
        except requests.RequestException as e:
            last = str(e)
            time.sleep(3 * (attempt % 2 + 1))
    raise LLMError(f"LLM failed after retries: {last}")


def parse_json(text):
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    try:
        return json.loads(t)
    except Exception:
        pass
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end <= start:
        raise LLMError(f"No JSON in model output: {text[:300]}")
    chunk = t[start : end + 1]
    try:
        return json.loads(chunk)
    except Exception:
        # common fixes: trailing commas
        chunk = re.sub(r",\s*([}\]])", r"\1", chunk)
        return json.loads(chunk)


def chat_json(messages, required_keys=(), **kw):
    err = None
    for _ in range(3):
        try:
            data = parse_json(chat(messages, **kw))
            missing = [k for k in required_keys if k not in data]
            if missing:
                raise LLMError(f"Missing keys {missing}")
            return data
        except (LLMError, ValueError) as e:
            err = e
            messages = messages + [
                {"role": "user", "content": "Your previous answer was not valid. Reply with ONLY the JSON object, nothing else."}
            ]
    raise LLMError(str(err))
