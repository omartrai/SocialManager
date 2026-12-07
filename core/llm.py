import json
import logging
import re
import time

import requests

from . import config

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


def _message_text(message):
    """Normalise OpenAI-compatible text and multimodal content payloads."""
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") in ("text", "output_text"):
                if item.get("text"):
                    parts.append(str(item["text"]))
        return "\n".join(parts).strip()
    return ""


def chat(messages, temperature=0.8, max_tokens=3500):
    if not config.LLM_API_KEY:
        raise LLMError("LLM_API_KEY (or OPENROUTER_API_KEY) is not set")

    provider = getattr(config, "LLM_PROVIDER", "openai").lower()
    auth_scheme = "Key" if provider == "fal" else "Bearer"
    headers = {
        "Authorization": f"{auth_scheme} {config.LLM_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/omartrai/SocialManager",
        "X-Title": "Social Manager",
    }
    primary = config.LLM_MODEL
    fallback = getattr(config, "LLM_FALLBACK_MODEL", "")
    models = [primary] + ([fallback] if fallback and fallback != primary else [])
    last = None

    for model in models:
        body = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        for attempt in range(3):
            try:
                response = requests.post(
                    f"{config.LLM_BASE_URL}/chat/completions",
                    headers=headers,
                    json=body,
                    timeout=120,
                )
                if response.status_code in (429, 500, 502, 503, 504):
                    last = f"{response.status_code}: {response.text[:300]}"
                    log.warning("LLM transient response model=%s attempt=%s detail=%s", model, attempt + 1, last)
                    time.sleep(3 * (attempt + 1))
                    continue
                if response.status_code >= 400:
                    raise LLMError(f"LLM {response.status_code} model={model}: {response.text[:500]}")

                data = response.json()
                choices = data.get("choices") or []
                choice = choices[0] if choices else {}
                message = choice.get("message") or {}
                text = _message_text(message)
                if text:
                    return text

                finish = choice.get("finish_reason") or "unknown"
                usage = data.get("usage") or {}
                detail = (
                    f"empty response (model={model}, finish_reason={finish}, "
                    f"response_id={data.get('id', 'unknown')}, usage={usage})"
                )
                # Some providers return a reasoning-only message or an empty
                # content block. Log metadata only; never log prompts or secrets.
                log.warning(
                    "LLM returned no text model=%s finish_reason=%s usage=%s message_fields=%s",
                    model, finish, usage, sorted(message.keys()),
                )
                last = detail
                if finish == "length":
                    body["max_tokens"] = min(int(body["max_tokens"]) * 2, 7000)
                time.sleep(2)
            except requests.RequestException as exc:
                last = f"request error model={model}: {exc}"
                log.warning("LLM request failed model=%s attempt=%s error=%s", model, attempt + 1, exc)
                time.sleep(2 * (attempt + 1))
            except (ValueError, KeyError, TypeError) as exc:
                last = f"invalid provider response model={model}: {exc}"
                log.warning("LLM response parsing failed model=%s error=%s", model, exc)
                time.sleep(1)

        log.warning("LLM model exhausted model=%s last_error=%s", model, last)

    raise LLMError(f"LLM generation failed: {last or 'no response from provider'}")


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
        chunk = re.sub(r",\s*([}\]])", r"\1", chunk)
        return json.loads(chunk)


def chat_json(messages, required_keys=(), **kw):
    err = None
    for _ in range(3):
        try:
            data = parse_json(chat(messages, **kw))
            if not isinstance(data, dict):
                raise LLMError("Model output must be a JSON object")
            missing = [k for k in required_keys if k not in data]
            if missing:
                raise LLMError(f"Missing keys {missing}")
            return data
        except LLMError as exc:
            err = exc
            # Empty provider responses cannot be fixed by asking for JSON again.
            if "empty response" in str(exc).lower() or "generation failed" in str(exc).lower():
                raise
            messages = messages + [
                {"role": "user", "content": "Your previous answer was not valid. Reply with ONLY the JSON object, nothing else."}
            ]
        except ValueError as exc:
            err = exc
            messages = messages + [
                {"role": "user", "content": "Your previous answer was not valid JSON. Reply with ONLY the JSON object, nothing else."}
            ]
    raise LLMError(str(err))
