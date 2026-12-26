from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import time
from typing import Any
from weakref import WeakKeyDictionary
import httpx

from app.router_engine.free_policy import assert_model_is_verified_free
from app.router_engine.registry import FreeModelSpec
from hermes.types import LLMResponse, ToolCallRequest

StreamCallback = Callable[[str], Awaitable[None]]

# Keep-alive connection pool per active asyncio event loop so TCP/TLS sockets are reused
# across LLM calls in production without breaking isolated pytest event loops.
_HTTP_CLIENTS: WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = WeakKeyDictionary()


def get_http_client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _HTTP_CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(45.0, connect=10.0),
            limits=httpx.Limits(max_keepalive_connections=32, max_connections=64),
        )
        _HTTP_CLIENTS[loop] = client
    return client


async def close_http_clients() -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    client = _HTTP_CLIENTS.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()


class ProviderRateLimitError(RuntimeError):
    """Raised when a free-tier endpoint returns HTTP 429 or quota exceeded."""


class ProviderTransientError(RuntimeError):
    """Raised when a free-tier endpoint returns a transient 5xx/network error."""


class ProviderPermanentError(RuntimeError):
    """Raised on non-retryable auth/config/malformed-request 4xx errors."""


def _raise_for_status(spec: FreeModelSpec, status_code: int, body_text: str, label: str = "") -> None:
    prefix = f"{spec.id}{(' ' + label) if label else ''}"
    if status_code == 429:
        raise ProviderRateLimitError(f"{prefix} hit free-tier rate limit (HTTP 429)")
    if status_code >= 500:
        raise ProviderTransientError(f"{prefix} upstream error HTTP {status_code}")
    if status_code in (400, 401, 403, 404):
        raise ProviderPermanentError(f"{prefix} non-retryable HTTP {status_code}: {body_text[:300]}")
    if status_code >= 400:
        raise ProviderTransientError(f"{prefix} rejected request (HTTP {status_code}): {body_text[:300]}")


async def _openai_compatible_chat(
    *,
    base_url: str,
    api_key: str | None,
    spec: FreeModelSpec,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
    extra_headers: dict[str, str] | None = None,
    stream_callback: StreamCallback | None = None,
    timeout_seconds: float | None = None,
) -> LLMResponse:
    assert_model_is_verified_free(spec)
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)

    use_stream = stream_callback is not None
    payload: dict[str, Any] = {
        "model": spec.upstream_model,
        "messages": messages,
        "temperature": temperature,
    }
    if tools and "tool_calling" in spec.capabilities:
        payload["tools"] = tools
    if use_stream:
        payload["stream"] = True

    url = f"{base_url.rstrip('/')}/chat/completions"
    client = get_http_client()
    req_timeout = httpx.Timeout(timeout_seconds, connect=10.0) if timeout_seconds else None
    started = time.perf_counter()

    if use_stream and stream_callback is not None:
        chunks: list[str] = []
        streamed_tools: dict[int, dict[str, Any]] = {}
        first_token_at: float | None = None
        prompt_tokens = 0
        completion_tokens = 0
        try:
            kwargs: dict[str, Any] = {"headers": headers, "json": payload}
            if req_timeout is not None:
                kwargs["timeout"] = req_timeout
            async with client.stream("POST", url, **kwargs) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="ignore")
                    _raise_for_status(spec, resp.status_code, body)
                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        event = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    usage = event.get("usage") or {}
                    if usage:
                        prompt_tokens = int(usage.get("prompt_tokens") or prompt_tokens)
                        completion_tokens = int(usage.get("completion_tokens") or completion_tokens)
                    choice_delta = (event.get("choices") or [{}])[0].get("delta") or {}
                    delta = choice_delta.get("content") or ""
                    if delta:
                        if first_token_at is None:
                            first_token_at = time.perf_counter()
                        chunks.append(delta)
                        await stream_callback(delta)
                    for tc_delta in choice_delta.get("tool_calls") or []:
                        if first_token_at is None:
                            first_token_at = time.perf_counter()
                        idx = int(tc_delta.get("index") or 0)
                        bucket = streamed_tools.setdefault(
                            idx, {"id": "", "name": "", "arguments_parts": []}
                        )
                        if tc_delta.get("id"):
                            bucket["id"] = str(tc_delta["id"])
                        fn_delta = tc_delta.get("function") or {}
                        if fn_delta.get("name"):
                            bucket["name"] += str(fn_delta["name"])
                        if fn_delta.get("arguments") is not None:
                            bucket["arguments_parts"].append(str(fn_delta["arguments"]))
        except httpx.HTTPError as exc:
            raise ProviderTransientError(f"{spec.id} network/timeout error: {exc}") from exc

        total_ms = (time.perf_counter() - started) * 1000.0
        content = "".join(chunks)
        parsed_stream_tools: list[ToolCallRequest] = []
        raw_tool_chars = 0
        for _idx, bucket in sorted(streamed_tools.items()):
            raw_args = "".join(bucket["arguments_parts"]) or "{}"
            raw_tool_chars += len(raw_args) + len(bucket["name"])
            try:
                args = json.loads(raw_args)
                if not isinstance(args, dict):
                    args = {}
            except json.JSONDecodeError:
                args = {}
            parsed_stream_tools.append(
                ToolCallRequest(
                    id=bucket["id"] or f"call-{len(parsed_stream_tools)}",
                    name=bucket["name"],
                    arguments=args,
                )
            )

        ttft_ms = ((first_token_at - started) * 1000.0) if first_token_at is not None else total_ms
        if completion_tokens == 0 and (content or raw_tool_chars):
            completion_tokens = max(1, (len(content) + raw_tool_chars) // 4)
        tps = (completion_tokens / (total_ms / 1000.0)) if total_ms > 0 and completion_tokens > 0 else 0.0
        return LLMResponse(
            content=content,
            model_id=spec.id,
            provider_id=spec.provider_id,
            tool_calls=parsed_stream_tools,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            ttft_ms=round(ttft_ms, 2),
            total_ms=round(total_ms, 2),
            tokens_per_sec=round(tps, 2),
        )

    try:
        kwargs = {"headers": headers, "json": payload}
        if req_timeout is not None:
            kwargs["timeout"] = req_timeout
        resp = await client.post(url, **kwargs)
    except httpx.HTTPError as exc:
        raise ProviderTransientError(f"{spec.id} network/timeout error: {exc}") from exc

    if resp.status_code >= 400:
        _raise_for_status(spec, resp.status_code, resp.text)

    total_ms = (time.perf_counter() - started) * 1000.0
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
    completion_tokens = int(usage.get("completion_tokens") or 0)
    tps = (completion_tokens / (total_ms / 1000.0)) if total_ms > 0 and completion_tokens > 0 else 0.0
    return LLMResponse(
        content=content,
        model_id=spec.id,
        provider_id=spec.provider_id,
        tool_calls=parsed_tools,
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=completion_tokens,
        ttft_ms=round(total_ms, 2),
        total_ms=round(total_ms, 2),
        tokens_per_sec=round(tps, 2),
    )


async def _gemini_free_chat(
    *,
    base_url: str,
    api_key: str,
    spec: FreeModelSpec,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
    stream_callback: StreamCallback | None = None,
    timeout_seconds: float | None = None,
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

    client = get_http_client()
    req_timeout = httpx.Timeout(timeout_seconds, connect=10.0) if timeout_seconds else None
    use_stream = stream_callback is not None
    started = time.perf_counter()

    if use_stream and stream_callback is not None:
        url = f"{base_url.rstrip('/')}/models/{spec.upstream_model}:streamGenerateContent"
        text_chunks: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        first_token_at: float | None = None
        prompt_tokens = 0
        completion_tokens = 0
        try:
            kwargs: dict[str, Any] = {"params": {"key": api_key, "alt": "sse"}, "json": body}
            if req_timeout is not None:
                kwargs["timeout"] = req_timeout
            async with client.stream("POST", url, **kwargs) as resp:
                if resp.status_code >= 400:
                    raw_body = (await resp.aread()).decode("utf-8", errors="ignore")
                    _raise_for_status(spec, resp.status_code, raw_body, label="Gemini")
                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    try:
                        event = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    usage = event.get("usageMetadata") or {}
                    if usage:
                        prompt_tokens = int(usage.get("promptTokenCount") or prompt_tokens)
                        completion_tokens = int(usage.get("candidatesTokenCount") or completion_tokens)
                    cand = (event.get("candidates") or [{}])[0]
                    for part in (cand.get("content") or {}).get("parts") or []:
                        chunk_txt = part.get("text")
                        if chunk_txt:
                            if first_token_at is None:
                                first_token_at = time.perf_counter()
                            text_chunks.append(chunk_txt)
                            await stream_callback(chunk_txt)
                        if "functionCall" in part:
                            if first_token_at is None:
                                first_token_at = time.perf_counter()
                            fc = part["functionCall"]
                            tool_calls.append(
                                ToolCallRequest(
                                    id=f"gemini-fc-{len(tool_calls)}",
                                    name=str(fc.get("name") or ""),
                                    arguments=dict(fc.get("args") or {}),
                                )
                            )
        except httpx.HTTPError as exc:
            raise ProviderTransientError(f"{spec.id} Gemini network/timeout error: {exc}") from exc

        total_ms = (time.perf_counter() - started) * 1000.0
        content = "".join(text_chunks)
        ttft_ms = ((first_token_at - started) * 1000.0) if first_token_at is not None else total_ms
        if completion_tokens == 0 and (content or tool_calls):
            raw_fc_chars = sum(len(tc.name) + len(json.dumps(tc.arguments)) for tc in tool_calls)
            completion_tokens = max(1, (len(content) + raw_fc_chars) // 4)
        tps = (completion_tokens / (total_ms / 1000.0)) if total_ms > 0 and completion_tokens > 0 else 0.0
        return LLMResponse(
            content=content,
            model_id=spec.id,
            provider_id=spec.provider_id,
            tool_calls=tool_calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            ttft_ms=round(ttft_ms, 2),
            total_ms=round(total_ms, 2),
            tokens_per_sec=round(tps, 2),
        )

    url = f"{base_url.rstrip('/')}/models/{spec.upstream_model}:generateContent"
    try:
        kwargs = {"params": {"key": api_key}, "json": body}
        if req_timeout is not None:
            kwargs["timeout"] = req_timeout
        resp = await client.post(url, **kwargs)
    except httpx.HTTPError as exc:
        raise ProviderTransientError(f"{spec.id} Gemini network/timeout error: {exc}") from exc

    if resp.status_code >= 400:
        _raise_for_status(spec, resp.status_code, resp.text, label="Gemini")

    total_ms = (time.perf_counter() - started) * 1000.0
    data = resp.json()
    cand = (data.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text_chunks = []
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
    completion_tokens = int(usage.get("candidatesTokenCount") or 0)
    tps = (completion_tokens / (total_ms / 1000.0)) if total_ms > 0 and completion_tokens > 0 else 0.0
    return LLMResponse(
        content="\n".join(text_chunks),
        model_id=spec.id,
        provider_id=spec.provider_id,
        tool_calls=tool_calls,
        prompt_tokens=int(usage.get("promptTokenCount") or 0),
        completion_tokens=completion_tokens,
        ttft_ms=round(total_ms, 2),
        total_ms=round(total_ms, 2),
        tokens_per_sec=round(tps, 2),
    )


async def _cloudflare_free_chat(
    *,
    base_url: str,
    api_key: str,
    account_id: str,
    spec: FreeModelSpec,
    messages: list[dict[str, Any]],
    temperature: float,
    stream_callback: StreamCallback | None = None,
    timeout_seconds: float | None = None,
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
        stream_callback=stream_callback,
        timeout_seconds=timeout_seconds,
    )


async def _ollama_local_chat(
    *,
    base_url: str,
    spec: FreeModelSpec,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    temperature: float,
    stream_callback: StreamCallback | None = None,
    timeout_seconds: float | None = None,
) -> LLMResponse:
    assert_model_is_verified_free(spec)
    return await _openai_compatible_chat(
        base_url=f"{base_url.rstrip('/')}/v1",
        api_key=None,
        spec=spec,
        messages=messages,
        tools=tools,
        temperature=temperature,
        stream_callback=stream_callback,
        timeout_seconds=timeout_seconds,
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
    stream_callback: StreamCallback | None = None,
    timeout_seconds: float | None = None,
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
            stream_callback=stream_callback,
            timeout_seconds=timeout_seconds,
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
            stream_callback=stream_callback,
            timeout_seconds=timeout_seconds,
        )

    if spec.provider_id == "ollama":
        return await _ollama_local_chat(
            base_url=base_url,
            spec=spec,
            messages=messages,
            tools=tools,
            temperature=temperature,
            stream_callback=stream_callback,
            timeout_seconds=timeout_seconds,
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
        stream_callback=stream_callback,
        timeout_seconds=timeout_seconds,
    )
