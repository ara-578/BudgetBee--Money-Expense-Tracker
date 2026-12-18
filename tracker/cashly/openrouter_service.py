from __future__ import annotations

from typing import Iterable
import time
import uuid

import requests
from django.conf import settings


class OpenRouterError(Exception):
    pass


def _provider_message(status_code: int, payload: dict) -> str:
    error = payload.get("error") if isinstance(payload, dict) else None
    detail = ""
    if isinstance(error, dict):
        detail = str(error.get("message") or error.get("code") or "")
    elif isinstance(error, str):
        detail = error

    if status_code in {401, 403}:
        return "OpenRouter rejected the API key. Check OPENROUTER_API_KEY."
    if status_code == 402:
        return "OpenRouter reports insufficient credits."
    if status_code == 429:
        return "OpenRouter is rate-limited. Please try again shortly."
    if status_code == 404:
        return "The configured OpenRouter model is unavailable. Check OPENROUTER_MODEL."
    if status_code >= 500:
        return "The OpenRouter provider is temporarily unavailable."
    if detail:
        return f"OpenRouter request failed: {detail}"
    return f"OpenRouter request failed with HTTP {status_code}."


def generate_chat_result(
    messages: Iterable[dict[str, str]],
    *,
    temperature: float = 0.3,
) -> dict:
    api_key = getattr(settings, "OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise OpenRouterError(
            "OpenRouter is not configured. Set OPENROUTER_API_KEY in your .env file."
        )
    model = getattr(settings, "OPENROUTER_MODEL", "").strip()
    if not model:
        raise OpenRouterError(
            "OpenRouter model is not configured. Set OPENROUTER_MODEL in your .env file."
        )

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    app_url = getattr(settings, "OPENROUTER_APP_URL", "").strip()
    if app_url:
        headers["HTTP-Referer"] = app_url
    app_name = getattr(settings, "OPENROUTER_APP_NAME", "").strip()
    if app_name:
        headers["X-Title"] = app_name

    payload = {
        "model": model,
        "messages": list(messages),
        "temperature": temperature,
    }
    started = time.monotonic()
    try:
        response = requests.post(
            getattr(settings, "OPENROUTER_API_URL", "https://openrouter.ai/api/v1/chat/completions"),
            headers=headers,
            json=payload,
            timeout=float(getattr(settings, "OPENROUTER_TIMEOUT", 30)),
        )
    except requests.Timeout as exc:
        raise OpenRouterError("OpenRouter timed out. Please try again.") from exc
    except requests.RequestException as exc:
        raise OpenRouterError("Could not reach OpenRouter. Check the network connection.") from exc
    duration_ms = int((time.monotonic() - started) * 1000)

    try:
        body = response.json()
    except (ValueError, requests.exceptions.JSONDecodeError):
        raise OpenRouterError("OpenRouter returned an invalid response.")

    if not response.ok:
        raise OpenRouterError(_provider_message(response.status_code, body))

    choices = body.get("choices") if isinstance(body, dict) else None
    if not isinstance(choices, list) or not choices:
        raise OpenRouterError("OpenRouter returned a malformed response.")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise OpenRouterError("OpenRouter returned an empty response.")
    request_id = str(body.get("id") or response.headers.get("x-request-id") or uuid.uuid4())
    return {
        "content": content.strip(),
        "provider": "OpenRouter",
        "model": model,
        "request_id": request_id,
        "duration_ms": duration_ms,
        "status": response.status_code,
        "usage": body.get("usage") if isinstance(body, dict) else None,
        "response_path": "openrouter_central",
        "ai_generated": True,
    }


def generate_chat(
    messages: Iterable[dict[str, str]],
    *,
    temperature: float = 0.3,
) -> str:
    return generate_chat_result(messages, temperature=temperature)["content"]
