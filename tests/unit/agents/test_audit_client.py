"""audit_client._complete() -- must never raise, regardless of what the real /audit/{id} PATCH call does."""
import httpx
import pytest

from agentservice.app.audit import audit_client


def _mock_client(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def _client_with_mock_transport(*args, **kwargs):
        kwargs["transport"] = transport
        kwargs["base_url"] = "http://userservice.test"
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _client_with_mock_transport)


@pytest.mark.asyncio
async def test_complete_swallows_409_from_immutability_trigger(monkeypatch, caplog):
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"detail": "audit_log record 1 is COMPLETE and immutable"})

    _mock_client(monkeypatch, _handler)

    # Must not raise.
    await audit_client._complete(1, response_category="A")

    assert "failed to complete audit record" in caplog.text


@pytest.mark.asyncio
async def test_complete_swallows_generic_server_error(monkeypatch):
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "internal error"})

    _mock_client(monkeypatch, _handler)

    await audit_client._complete(1, response_category="A")  # must not raise


@pytest.mark.asyncio
async def test_complete_still_sends_the_real_patch_on_success(monkeypatch):
    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={})

    _mock_client(monkeypatch, _handler)

    await audit_client._complete(7, response_category="A")

    assert calls == [("PATCH", "/audit/7")]


@pytest.mark.asyncio
async def test_completing_audit_finally_block_does_not_mask_a_real_application_error(monkeypatch):
    """The wrapped block's own exception (a real application bug) must still
    propagate -- _complete() being best-effort only changes what happens to
    the AUDIT WRITE itself, never the caller's actual control flow."""
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"detail": "immutable"})

    _mock_client(monkeypatch, _handler)

    with pytest.raises(RuntimeError, match="boom"):
        async with audit_client.completing_audit(1) as audit:
            audit.response_category = "A"
            raise RuntimeError("boom")
