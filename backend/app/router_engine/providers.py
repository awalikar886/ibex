from __future__ import annotations

import json
from typing import Any
import httpx

from app.router_engine.free_policy import assert_model_is_verified_free
from app.router_engine.registry import FreeModelSpec
from hermes.types import LLMResponse, ToolCallRequest


class ProviderRateLimitError(RuntimeError):
    """Raised when a free-tier endpoint returns HTTP 429 or quota exceeded."""


class ProviderTransientError(RuntimeError):
    """Raised when a free-tier endpoint returns a transient 5xx/network error."""


class ProviderPermanentError(RuntimeError):
    """Raised on non-retryable auth/config/malformed-request 4xx errors."""


async def _openai_compatible_chat(
    *,
    base_url: str,
    api_key: str | None,
    spec: FreeModelSpec,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
    extra_headers: dict[str, str] | None = None,
) -> LLMResponse:
    assert_model_is_verified_free(spec)
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)

    payload: dict[str, Any] = {
        "model": spec.upstream_model,
        "messages": messages,
        "temperature": temperature,
    }
    if tools and "tool_calling" in spec.capabilities:
        payload["tools"] = tools

    url = f"{base_url.rstrip('/')}/chat/completions"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(35.0, connect=10.0)) as client:
            resp = await client.post(url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        raise ProviderTransientError(f"{spec.id} network/timeout error: {exc}") from exc

    if resp.status_code == 429:
        raise ProviderRateLimitError(f"{spec.id} hit free-tier rate limit (HTTP 429)")
    if resp.status_code >= 500:
        raise ProviderTransientError(f"{spec.id} upstream error HTTP {resp.status_code}")
    if resp.status_code in (400, 401, 403, 404):
        raise ProviderPermanentError(f"{spec.id} non-retryable HTTP {resp.status_code}: {resp.text[:300]}")
    if resp.status_code >= 400:
        raise ProviderTransientError(f"{spec.id} rejected request (HTTP {resp.status_code}): {resp.text[:300]}")

    data = resp.json()
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    content = message.get("content") or ""

    parsed_tools: list[ToolCallRequest] = []
    for tc in message.get("tool_calls") or []:
        fn = tc.get("function") or {}
        raw_args = fn.get("arguments") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except json.JSONDecodeError:
            args = {}
        parsed_tools.append(
            ToolCallRequest(
                id=str(tc.get("id") or f"call-{len(parsed_tools)}"),
                name=str(fn.get("name") or ""),
                arguments=args,
            )
        )

    usage = data.get("usage") or {}
    return LLMResponse(
        content=content,
        model_id=spec.id,
        provider_id=spec.provider_id,
        tool_calls=parsed_tools,
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
    )


async def _gemini_free_chat(
    *,
    base_url: str,
    api_key: str,
    spec: FreeModelSpec,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
) -> LLMResponse:
    assert_model_is_verified_free(spec)
    system_parts: list[str] = []
    contents: list[dict[str, Any]] = []

    for msg in messages:
        role = msg.get("role")
        text = str(msg.get("content") or "")
        if role == "system":
            system_parts.append(text)
        elif role == "assistant":
            contents.append({"role": "model", "parts": [{"text": text}]})
        elif role == "tool":
            contents.append(
                {
                    "role": "user",
                    "parts": [{"text": f"Tool `{msg.get('name', 'tool')}` result:\n{text}"}],
                }
            )
        else:
            contents.append({"role": "user", "parts": [{"text": text}]})

    body: dict[str, Any] = {
        "contents": contents or [{"role": "user", "parts": [{"text": "Continue"}]}],
        "generationConfig": {"temperature": temperature},
    }
    if system_parts:
        body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
    if tools and "tool_calling" in spec.capabilities:
        decls = []
        for t in tools:
            fn = t["function"]
            params = fn.get("parameters") or {}
            decl: dict[str, Any] = {
                "name": fn["name"],
                "description": fn.get("description", ""),
            }
            if params.get("properties"):
                decl["parameters"] = params
            decls.append(decl)
        body["tools"] = [{"functionDeclarations": decls}]

    url = f"{base_url.rstrip('/')}/models/{spec.upstream_model}:generateContent"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(35.0, connect=10.0)) as client:
            resp = await client.post(url, params={"key": api_key}, json=body)
    except httpx.HTTPError as exc:
        raise ProviderTransientError(f"{spec.id} Gemini network/timeout error: {exc}") from exc

    if resp.status_code == 429:
        raise ProviderRateLimitError(f"{spec.id} hit Gemini free tier limit (HTTP 429)")
    if resp.status_code >= 500:
        raise ProviderTransientError(f"{spec.id} Gemini upstream HTTP {resp.status_code}")
    if resp.status_code in (400, 401, 403, 404):
        raise ProviderPermanentError(f"{spec.id} non-retryable HTTP {resp.status_code}: {resp.text[:300]}")
    if resp.status_code >= 400:
        raise ProviderTransientError(f"{spec.id} rejected request (HTTP {resp.status_code}): {resp.text[:300]}")

    data = resp.json()
    cand = (data.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text_chunks: list[str] = []
    tool_calls: list[ToolCallRequest] = []
    for part in parts:
        if "text" in part:
            text_chunks.append(part["text"])
        if "functionCall" in part:
            fc = part["functionCall"]
            tool_calls.append(
                ToolCallRequest(
                    id=f"gemini-fc-{len(tool_calls)}",
                    name=str(fc.get("name") or ""),
                    arguments=dict(fc.get("args") or {}),
                )
            )
    usage = data.get("usageMetadata") or {}
    return LLMResponse(
        content="\n".join(text_chunks),
        model_id=spec.id,
        provider_id=spec.provider_id,
        tool_calls=tool_calls,
        prompt_tokens=int(usage.get("promptTokenCount") or 0),
        completion_tokens=int(usage.get("candidatesTokenCount") or 0),
    )


async def _cloudflare_free_chat(
    *,
    base_url: str,
    api_key: str,
    account_id: str,
    spec: FreeModelSpec,
    messages: list[dict[str, Any]],
    temperature: float,
) -> LLMResponse:
    assert_model_is_verified_free(spec)
    url = f"{base_url.rstrip('/')}/accounts/{account_id}/ai/v1/chat/completions"
    return await _openai_compatible_chat(
        base_url=url.rsplit("/chat/completions", 1)[0],
        api_key=api_key,
        spec=spec,
        messages=messages,
        tools=None,
        temperature=temperature,
    )


async def _ollama_local_chat(
    *,
    base_url: str,
    spec: FreeModelSpec,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
) -> LLMResponse:
    assert_model_is_verified_free(spec)
    return await _openai_compatible_chat(
        base_url=f"{base_url.rstrip('/')}/v1",
        api_key=None,
        spec=spec,
        messages=messages,
        tools=tools,
        temperature=temperature,
    )


async def invoke_free_provider(
    *,
    spec: FreeModelSpec,
    base_url: str,
    api_key: str | None,
    account_identifier: str | None,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
) -> LLMResponse:
    assert_model_is_verified_free(spec)

    if spec.provider_id == "gemini":
        if not api_key:
            raise ProviderPermanentError("Gemini free API key missing")
        return await _gemini_free_chat(
            base_url=base_url,
            api_key=api_key,
            spec=spec,
            messages=messages,
            tools=tools,
            temperature=temperature,
        )

    if spec.provider_id == "cloudflare":
        if not api_key or not account_identifier:
            raise ProviderPermanentError("Cloudflare API key or Account ID missing")
        return await _cloudflare_free_chat(
            base_url=base_url,
            api_key=api_key,
            account_id=account_identifier,
            spec=spec,
            messages=messages,
            temperature=temperature,
        )

    if spec.provider_id == "ollama":
        return await _ollama_local_chat(
            base_url=base_url,
            spec=spec,
            messages=messages,
            tools=tools,
            temperature=temperature,
        )

    extra_headers = None
    if spec.provider_id == "openrouter":
        extra_headers = {
            "HTTP-Referer": "http://localhost:3107",
            "X-Title": "Hermes AI IDE",
        }

    return await _openai_compatible_chat(
        base_url=base_url,
        api_key=api_key,
        spec=spec,
        messages=messages,
        tools=tools,
        temperature=temperature,
        extra_headers=extra_headers,
    )
