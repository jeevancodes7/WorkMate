"""The HTTP client every LLM call goes through."""
import asyncio
import json
import logging
import uuid
import re
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

# Enough for any answer here, and within every Bedrock chat model's limit.
_MAX_TOKENS = 4096
_LONGEST_WAIT_SECONDS = 30
# Bedrock's own codes for "try again" (model timeout, model error), given the
# standard code that callers already retry.
_RETRYABLE = {408: 503, 424: 503}
# Bedrock's reply, kept on the message so the next step of the same turn sends
# it back unchanged: some models reject a tool result without their reasoning.
_RAW = "_bedrock_content"


def llm_client(config: dict, **kwargs: Any) -> httpx.AsyncClient:
    if config.get("provider") == "bedrock":
        kwargs["transport"] = BedrockTransport(httpx.AsyncHTTPTransport(limits=kwargs.pop("limits", httpx.Limits())))
    elif config.get("provider") == "groq":
        kwargs["transport"] = RateLimitTransport(
            httpx.AsyncHTTPTransport(limits=kwargs.pop("limits", httpx.Limits())), tuple(config.get("fallbacks", ())))
    return httpx.AsyncClient(base_url=config["base_url"], **kwargs)


def _assistant_content(message: dict) -> list[dict]:
    if message.get(_RAW):
        return message[_RAW]
    blocks = [{"text": message["content"]}] if (message.get("content") or "").strip() else []
    for call in message.get("tool_calls") or []:
        blocks.append({"toolUse": {"toolUseId": call["id"], "name": call["function"]["name"],
                                   "input": json.loads(call["function"].get("arguments") or "{}")}})
    return blocks


def to_converse(payload: dict) -> dict:
    system, messages = [], []
    for message in payload["messages"]:
        role, text = message["role"], message.get("content") or ""
        if role == "system":
            if text.strip():
                system.append({"text": text})
            continue
        if role == "assistant":
            blocks = _assistant_content(message)
        elif role == "tool":
            role = "user"
            blocks = [{"toolResult": {"toolUseId": message["tool_call_id"], "content": [{"text": text or "null"}]}}]
        else:
            blocks = [{"text": text}] if text.strip() else []
        if not blocks or (role == "assistant" and not messages):
            continue  # a conversation has to start with the user
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] = messages[-1]["content"] + blocks
        else:
            messages.append({"role": role, "content": blocks})

    # No temperature: newer models reject it.
    body: dict = {"messages": messages, "inferenceConfig": {"maxTokens": _MAX_TOKENS}}
    if system:
        body["system"] = system
    if payload.get("tools"):
        body["toolConfig"] = {"toolChoice": {"auto": {}}, "tools": [
            {"toolSpec": {"name": t["function"]["name"], "description": t["function"]["description"],
                          "inputSchema": {"json": t["function"]["parameters"]}}}
            for t in payload["tools"]]}
    return body


def from_converse(reply: dict, *, want_json: bool = False) -> dict:
    blocks, stop = reply["output"]["message"]["content"], reply.get("stopReason")
    text = "\n".join(b["text"] for b in blocks if b.get("text")).strip()
    if want_json:  # Models may wrap the JSON in a code fence or a sentence.
        found = re.search(r"\{.*\}", text, re.DOTALL)
        text = found.group() if found else text
    # A call cut off part-way must not run.
    calls = [b["toolUse"] for b in blocks if "toolUse" in b] if stop == "tool_use" else []
    message: dict = {"role": "assistant", "content": text or None}
    if calls:
        message[_RAW] = blocks
        message["tool_calls"] = [
            {"id": c["toolUseId"], "type": "function",
             "function": {"name": c["name"], "arguments": json.dumps(c["input"])}} for c in calls]
    elif stop not in ("end_turn", "stop_sequence"):
        logger.warning("Bedrock reply ended early: %s", stop)
    return {"choices": [{"message": message, "finish_reason": "tool_calls" if calls else stop}],
            "usage": reply.get("usage")}


def _rejected_tool_call(body: bytes) -> dict | None:
    """Groq refuses the whole reply when a tool call doesn't match its schema, but
    says what the model wrote. Hand that on as a normal call: our own tools check
    it again, and their error tells the model how to fix it."""
    try:
        call = json.loads(json.loads(body)["error"]["failed_generation"])
        name, arguments = call["name"], call.get("arguments") or {}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(name, str) or not isinstance(arguments, dict):
        return None
    return {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
         "function": {"name": name, "arguments": json.dumps(arguments)}}]}}]}


class RateLimitTransport(httpx.AsyncBaseTransport):
    """Groq limits each model separately. When one is used up, the same request
    goes to the next; when all are, wait for the first to free up, once."""

    def __init__(self, inner: httpx.AsyncBaseTransport, fallbacks: tuple[str, ...] = ()) -> None:
        self._inner, self._fallbacks = inner, fallbacks

    async def _send(self, request: httpx.Request, payload: dict, model: str) -> httpx.Response:
        payload = {**payload, "model": model}
        if model.startswith("openai/gpt-oss"):
            payload.setdefault("reasoning_effort", "low")  # hidden reasoning counts towards the limit
        return await self._inner.handle_async_request(httpx.Request(
            request.method, request.url, headers={"Authorization": request.headers["Authorization"]},
            json=payload, extensions=request.extensions))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        waits: dict[str, float] = {}
        refused: httpx.Response | None = None
        for model in dict.fromkeys((payload["model"], *self._fallbacks)):
            response = await self._send(request, payload, model)
            if response.status_code == 429:
                waits[model] = float(response.headers.get("retry-after") or 0)
                logger.warning("LLM rate limit reached for %s; free again in %.0f s", model, waits[model])
                continue
            if response.status_code not in (400, 413):
                return response
            # 413: more than this model's limit allows. 400: usually a tool call
            # the model wrote badly. Another model may manage either.
            body = await response.aread()
            logger.warning("%s returned %d: %s", model, response.status_code, body[:300].decode(errors="replace"))
            recovered = _rejected_tool_call(body) if response.status_code == 400 else None
            if recovered is not None:
                return httpx.Response(200, json=recovered)
            refused = response
        if waits:
            model = min(waits, key=waits.__getitem__)
            if 0 < waits[model] <= _LONGEST_WAIT_SECONDS:
                await asyncio.sleep(waits[model])
                return await self._send(request, payload, model)
        return refused or response

    async def aclose(self) -> None:
        await self._inner.aclose()


class BedrockTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        response = await self._inner.handle_async_request(httpx.Request(
            "POST", request.url.copy_with(raw_path=f"/model/{quote(payload['model'], safe='')}/converse".encode()),
            headers={"Authorization": request.headers["Authorization"]}, json=to_converse(payload),
            extensions=request.extensions))
        try:
            body = await response.aread()
        finally:
            await response.aclose()
        if response.status_code != 200:
            logger.warning("Bedrock returned %d: %s", response.status_code, body[:500].decode(errors="replace"))
            return httpx.Response(_RETRYABLE.get(response.status_code, response.status_code), content=body)
        return httpx.Response(200, json=from_converse(json.loads(body), want_json="response_format" in payload))

    async def aclose(self) -> None:
        await self._inner.aclose()
