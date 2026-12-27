"""Streaming chat with tool calling, trying several models in order.

Gemini and Groq both speak the OpenAI chat format, so one client covers both. Free plans
have small daily limits, so a model that answers 429 is rested and the next one is used.
"""
import json
import logging
import time
from collections.abc import AsyncIterator

import httpx

from . import config

log = logging.getLogger("twiggy.llm")

PROVIDERS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", config.GEMINI_API_KEY),
    "groq": ("https://api.groq.com/openai/v1", config.GROQ_API_KEY),
}
# USD per million tokens (input, output), from the providers' pricing pages on 27 Dec 2026.
# Free-plan calls cost nothing; evals report what the same tokens would cost on a paid plan.
# Google's page says both 3.x Flash prices below double on 1 January 2027.
PRICES = {
    "gemini-3.8-flash": (0.75, 3.75), "gemini-3.6-flash": (0.75, 3.75),
    "gemini-3.5-flash-lite": (0.30, 2.50), "gemini-3.1-flash-lite": (0.25, 1.50),
    "openai/gpt-oss-120b": (0.33, 0.71), "openai/gpt-oss-20b": (0.17, 0.36),
}
_resting: dict[str, float] = {}  # model -> time when it may be tried again


class LLMUnavailable(Exception):
    pass


def available_models() -> list[tuple[str, str]]:
    models = []
    for entry in config.LLM_CHAIN.split(","):
        provider, _, model = entry.strip().partition(":")
        if provider in PROVIDERS and PROVIDERS[provider][1] and _resting.get(entry.strip(), 0) < time.time():
            models.append((provider, model))
    return models


def cost_usd(model: str, usage: dict) -> float:
    price_in, price_out = PRICES.get(model, (0, 0))
    return (usage.get("prompt_tokens", 0) * price_in + usage.get("completion_tokens", 0) * price_out) / 1e6


def _for_provider(messages: list[dict], provider: str) -> list[dict]:
    """Gemini 3+ signs its tool calls and rejects them if the signature is missing. Other
    providers reject the extra field. So: strip it for Groq, and fill gaps for Gemini."""
    result = []
    for message in messages:
        if message.get("tool_calls"):
            calls = []
            for index, call in enumerate(message["tool_calls"]):
                clean = {k: call[k] for k in ("id", "type", "function")}
                if provider == "gemini":
                    if call.get("extra_content"):
                        clean["extra_content"] = call["extra_content"]
                    elif index == 0:  # Google's documented value for calls made elsewhere
                        clean["extra_content"] = {"google": {"thought_signature": "skip_thought_signature_validator"}}
                calls.append(clean)
            message = {**message, "tool_calls": calls}
        result.append(message)
    return result


def _merge_tool_call(calls: list[dict], delta: dict) -> None:
    """Tool calls arrive in pieces. A new id starts a new call; otherwise append to one."""
    index = delta.get("index", len(calls) - 1 if not delta.get("id") else len(calls))
    call = next((c for c in reversed(calls) if c["index"] == index), None)
    if call is None or (delta.get("id") and call["id"] and delta["id"] != call["id"]):
        call = {"index": index, "id": "", "type": "function", "function": {"name": "", "arguments": ""}}
        calls.append(call)
    call["id"] = delta.get("id") or call["id"] or f"call_{len(calls)}"
    function = delta.get("function") or {}
    call["function"]["name"] += function.get("name") or ""
    call["function"]["arguments"] += function.get("arguments") or ""
    if delta.get("extra_content"):
        call["extra_content"] = delta["extra_content"]


async def _stream_one(provider: str, model: str, messages: list[dict], tools: list[dict]) -> AsyncIterator[dict]:
    base_url, key = PROVIDERS[provider]
    body = {"model": model, "messages": _for_provider(messages, provider), "tools": tools, "stream": True,
            "stream_options": {"include_usage": True}}
    if provider == "gemini" or "gpt-oss" in model:
        body["reasoning_effort"] = "low"
    text, calls, usage = "", [], {}
    timeout = httpx.Timeout(40, connect=8)
    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream("POST", f"{base_url}/chat/completions", json=body,
                                 headers={"Authorization": f"Bearer {key}"}) as response:
            if response.status_code != 200:
                await response.aread()
                response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                    continue
                chunk = json.loads(line[5:])
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        text += delta["content"]
                        yield {"text": delta["content"]}
                    for piece in delta.get("tool_calls") or []:
                        _merge_tool_call(calls, piece)
    message: dict = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = [{k: v for k, v in call.items() if k != "index"} for call in calls]
    if not text and not calls:
        raise httpx.RemoteProtocolError("the model returned nothing")
    yield {"message": message, "usage": usage, "model": model}


def _rest(entry: str, error: Exception) -> None:
    seconds = 30.0
    if isinstance(error, httpx.HTTPStatusError):
        code, body = error.response.status_code, error.response.text
        log.warning("%s answered %s: %s", entry, code, body[:300])
        if code == 429:
            daily = "perday" in body.lower().replace(" ", "").replace("_", "")
            try:
                seconds = float(error.response.headers.get("retry-after", 60))
            except ValueError:
                seconds = 60.0
            seconds = max(seconds, 3600.0) if daily else seconds
        elif code in (401, 403, 404):
            seconds = 3600.0  # a bad key or model name will not fix itself
    else:
        log.warning("%s failed: %r", entry, error)
    _resting[entry] = time.time() + seconds


async def stream_chat(messages: list[dict], tools: list[dict]) -> AsyncIterator[dict]:
    """Yields {'text'} pieces, then one {'message', 'usage', 'model'}. Yields {'reset': True} if a
    model failed halfway and its partial text must be thrown away."""
    for provider, model in available_models():
        started = False
        try:
            async for event in _stream_one(provider, model, messages, tools):
                started = started or "text" in event
                yield event
            return
        except (httpx.HTTPError, json.JSONDecodeError) as error:
            _rest(f"{provider}:{model}", error)
            if started:
                yield {"reset": True}
    raise LLMUnavailable("No LLM is available right now")
