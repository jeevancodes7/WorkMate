"""proxy.py -- the reverse-proxy handler. wrap_success_body() is tested directly (pure function, no I/O)."""
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.proxy import router, wrap_success_body


# ---- wrap_success_body() ----

def test_wraps_json_body_in_data_envelope():
    body = json.dumps({"conversationId": "c1", "blocks": []}).encode("utf-8")
    result = wrap_success_body(body, "application/json")
    assert json.loads(result) == {"data": {"conversationId": "c1", "blocks": []}}


def test_leaves_non_json_content_type_untouched():
    body = b"plain text response"
    assert wrap_success_body(body, "text/plain") == body


def test_leaves_body_untouched_if_not_actually_valid_json():
    body = b"not actually json despite the header"
    assert wrap_success_body(body, "application/json") == body


# ---- full proxy route, via TestClient + mocked upstream transport ----

@pytest.fixture
def client(monkeypatch):
    captured = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["headers"] = request.headers
        if request.url.path == "/api/v1/ai/chat":
            return httpx.Response(200, json={"conversationId": "c1", "blocks": [{"type": "text", "content": "hi"}]})
        if request.url.path == "/authorize":
            return httpx.Response(401, json={"error": {"code": "UNAUTHORIZED", "message": "bad token"}})
        return httpx.Response(404)

    transport = httpx.MockTransport(_handler)
    real_async_client = httpx.AsyncClient

    def _client_with_mock_transport(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _client_with_mock_transport)

    app = FastAPI()
    app.include_router(router)
    test_client = TestClient(app)
    test_client.captured = captured  # type: ignore[attr-defined]
    return test_client


def test_successful_json_response_gets_wrapped_in_data(client):
    resp = client.post("/api/v1/ai/chat", json={"prompt": "hi", "conversationId": None})
    assert resp.status_code == 200
    assert resp.json() == {"data": {"conversationId": "c1", "blocks": [{"type": "text", "content": "hi"}]}}


def test_error_response_passes_through_unwrapped(client):
    resp = client.post("/authorize", json={}, headers={"Authorization": "Bearer tok"})
    assert resp.status_code == 401
    assert resp.json() == {"error": {"code": "UNAUTHORIZED", "message": "bad token"}}


def test_authorization_header_is_forwarded_to_upstream(client):
    client.post("/api/v1/ai/chat", json={"prompt": "hi"}, headers={"Authorization": "Bearer real-token"})
    assert client.captured["headers"]["authorization"] == "Bearer real-token"


def test_method_and_path_are_forwarded_unchanged(client):
    client.post("/api/v1/ai/chat", json={"prompt": "hi"})
    assert client.captured["method"] == "POST"
    assert "/api/v1/ai/chat" in client.captured["url"]


def test_unrecognized_path_returns_404_before_any_upstream_call(client):
    resp = client.get("/nonexistent")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
    assert "url" not in client.captured  # confirms no upstream call was attempted


def test_upstream_unreachable_returns_503(monkeypatch):
    def _raise(*args, **kwargs):
        raise httpx.ConnectError("connection refused")

    class _FailingAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def request(self, *args, **kwargs):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "AsyncClient", _FailingAsyncClient)

    app = FastAPI()
    app.include_router(router)
    test_client = TestClient(app)

    resp = test_client.post("/api/v1/ai/chat", json={"prompt": "hi"})
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "DATA_UNAVAILABLE"
