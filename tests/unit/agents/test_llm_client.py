"""Amazon Bedrock: the agents' OpenAI-style calls, translated both ways."""
import json

import httpx
import pytest

import app.config as config
from app.llm_client import BedrockTransport, RateLimitTransport, from_converse, llm_client, to_converse

BEDROCK = {"provider": "bedrock", "base_url": "https://bedrock-runtime.ap-south-1.amazonaws.com"}
TOOL = {"type": "function", "function": {"name": "t", "description": "d", "parameters": {"type": "object"}}}


def _reply(*blocks, stop="end_turn"):
    return {"output": {"message": {"role": "assistant", "content": list(blocks)}}, "stopReason": stop}


def _call(id_):
    return {"toolUse": {"toolUseId": id_, "name": "t", "input": {"n": 1}}}


def test_a_tool_turn_goes_back_exactly_as_bedrock_sent_it():
    thinking = {"reasoningContent": {"reasoningText": {"text": "", "signature": "s"}}}
    message = from_converse(_reply(thinking, _call("a"), _call("b"), stop="tool_use"))["choices"][0]["message"]
    assert [json.loads(c["function"]["arguments"]) for c in message["tool_calls"]] == [{"n": 1}, {"n": 1}]

    body = to_converse({"tools": [TOOL], "messages": [
        {"role": "system", "content": "one"}, {"role": "system", "content": "two"},
        {"role": "assistant", "content": "left over from an earlier turn"},
        {"role": "user", "content": "q"}, message,
        {"role": "tool", "tool_call_id": "a", "content": "1"}, {"role": "tool", "tool_call_id": "b", "content": "2"}]})

    assert body["system"] == [{"text": "one"}, {"text": "two"}]
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][1]["content"] == [thinking, _call("a"), _call("b")]
    assert [b["toolResult"]["toolUseId"] for b in body["messages"][2]["content"]] == ["a", "b"]
    assert body["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"] == {"json": {"type": "object"}}


def test_a_tool_call_that_was_cut_off_is_not_run():
    message = from_converse(_reply(_call("a"), stop="max_tokens"))["choices"][0]["message"]
    assert not message.get("tool_calls") and message["content"] is None


def test_json_is_taken_out_of_a_code_fence():
    reply = from_converse(_reply({"text": 'Here:\n```json\n{"a": {"b": 1}}\n```'}), want_json=True)
    assert json.loads(reply["choices"][0]["message"]["content"]) == {"a": {"b": 1}}


@pytest.mark.asyncio
@pytest.mark.parametrize("sent,seen", [(200, 200), (403, 403), (408, 503), (424, 503), (429, 429)])
async def test_the_request_bedrock_receives_and_the_status_callers_see(sent, seen):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(sent, json=_reply({"text": "hi"}))

    async with httpx.AsyncClient(base_url=BEDROCK["base_url"], transport=BedrockTransport(httpx.MockTransport(handler))) as client:
        response = await client.post("/chat/completions", headers={"Authorization": "Bearer k"}, json={
            "model": "in.some.model-v1:0", "temperature": 0, "messages": [{"role": "user", "content": "q"}]})

    assert response.status_code == seen
    assert requests[0].url.raw_path == b"/model/in.some.model-v1%3A0/converse"
    assert requests[0].headers["Authorization"] == "Bearer k"
    assert "temperature" not in json.loads(requests[0].content)["inferenceConfig"]


@pytest.mark.asyncio
async def test_only_bedrock_is_translated():
    async with llm_client(BEDROCK) as bedrock, llm_client({"base_url": "http://gateway"}) as gateway:
        assert isinstance(bedrock._transport, BedrockTransport)
        assert not isinstance(gateway._transport, BedrockTransport)


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_after,models,slept,status", [
    ({"a": "9"}, ["a", "b"], [], 200),  # the next model has room
    ({"a": "9", "b": "7"}, ["a", "b", "b"], [7.0], 200),  # both full: wait for the first to clear
    ({"a": "900", "b": "700"}, ["a", "b"], [], 429),  # too long to wait
])
async def test_a_used_up_model_hands_over_to_the_next(monkeypatch, retry_after, models, slept, status):
    asked, waited = [], []

    def handler(request):
        model = json.loads(request.content)["model"]
        asked.append(model)
        if model in retry_after and not waited:
            return httpx.Response(429, headers={"retry-after": retry_after[model]})
        return httpx.Response(200)

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr("app.llm_client.asyncio.sleep", sleep)
    async with httpx.AsyncClient(transport=RateLimitTransport(httpx.MockTransport(handler), ("a", "b"))) as client:
        response = await client.post("http://groq/chat/completions", headers={"Authorization": "Bearer k"},
                                     json={"model": "a", "messages": []})
    assert (asked, waited, response.status_code) == (models, slept, status)


def test_groq_is_used_when_chosen_even_with_a_bedrock_key(monkeypatch):
    for name, value in {"LLM_PROVIDER": "groq", "GROQ_API_KEY": "g", "AWS_BEARER_TOKEN_BEDROCK": "k"}.items():
        monkeypatch.setenv(name, value)
    config.get_toolcalling_llm_config.cache_clear()
    try:
        chosen = config.get_toolcalling_llm_config()
        assert (chosen["provider"], chosen["api_key"], chosen["model"]) == ("groq", "g", "openai/gpt-oss-120b")
    finally:
        config.get_toolcalling_llm_config.cache_clear()


def test_bedrock_settings_need_no_vault(monkeypatch):
    def _no_vault(path, key):
        raise AssertionError("Vault was asked")

    monkeypatch.setattr(config, "get_secret", _no_vault)
    for name, value in {"AWS_BEARER_TOKEN_BEDROCK": "k", "AWS_REGION": "ap-south-1", "BEDROCK_MODEL_ID": "m"}.items():
        monkeypatch.setenv(name, value)
    config.get_toolcalling_llm_config.cache_clear()
    try:
        assert config.get_toolcalling_llm_config() == {**BEDROCK, "api_key": "k", "model": "m"}
        assert config.get_toolcalling_llm_config("other")["model"] == "other"
        monkeypatch.setenv("BEDROCK_MODEL_ID", "")
        config.get_toolcalling_llm_config.cache_clear()
        with pytest.raises(RuntimeError, match="BEDROCK_MODEL_ID"):
            config.get_toolcalling_llm_config()
    finally:
        config.get_toolcalling_llm_config.cache_clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("b_status,expected", [(200, 200), (413, 413)])
async def test_a_request_too_large_for_one_model_is_tried_on_the_next(b_status, expected):
    def handler(request):
        return httpx.Response(413 if json.loads(request.content)["model"] == "a" else b_status)

    async with httpx.AsyncClient(transport=RateLimitTransport(httpx.MockTransport(handler), ("b",))) as client:
        response = await client.post("http://groq/chat/completions", headers={"Authorization": "Bearer k"},
                                     json={"model": "a", "messages": []})
    assert response.status_code == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("generation,status", [
    ('{"name": "analyze_hr_data", "arguments": {"metrics": ["average(days)"]}}', 200),
    ("not json", 400), ('{"name": "x", "arguments": [1]}', 400), (None, 400),
])
async def test_a_tool_call_groq_rejects_still_reaches_our_own_checks(generation, status):
    def handler(_):
        return httpx.Response(400, json={"error": {"code": "tool_use_failed", "failed_generation": generation}})

    async with httpx.AsyncClient(transport=RateLimitTransport(httpx.MockTransport(handler))) as client:
        response = await client.post("http://groq/chat/completions", headers={"Authorization": "Bearer k"},
                                     json={"model": "a", "messages": []})
    assert response.status_code == status
    if status == 200:
        call = response.json()["choices"][0]["message"]["tool_calls"][0]["function"]
        assert (call["name"], json.loads(call["arguments"])) == ("analyze_hr_data", {"metrics": ["average(days)"]})
