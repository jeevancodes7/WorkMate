"""The actual reverse-proxy handler -- forwards any request routing.py's ROUTES recognizes to its owning backend
service unchanged (method, headers, body, query params, same path with no rewriting), and streams the response
back."""
import json

import httpx
from fastapi import APIRouter, Request, Response

from app.config import AGENTSERVICE_URL, MCPSERVICE_URL, USERSERVICE_URL
from app.routing import resolve_route

router = APIRouter()

_UPSTREAM_BY_ENV_NAME = {
    "AGENTSERVICE_URL": AGENTSERVICE_URL,
    "USERSERVICE_URL": USERSERVICE_URL,
    "MCPSERVICE_URL": MCPSERVICE_URL,
}

# Hop-by-hop / length headers that must never be forwarded verbatim in either direction -- the request's own
# Host doesn't apply to the upstream, and content-length is wrong once a body is re-serialized.
_STRIP_REQUEST_HEADERS = {"host", "content-length"}
_STRIP_RESPONSE_HEADERS = {"content-length", "transfer-encoding", "content-encoding", "connection"}


def wrap_success_body(raw_body: bytes, content_type: str) -> bytes:
    """Wraps a successful JSON response in {"data": ...}; anything else (non-JSON, or a body that isn't valid
    JSON despite the content-type) passes through untouched."""
    if "application/json" not in content_type:
        return raw_body
    try:
        parsed = json.loads(raw_body)
    except ValueError:
        return raw_body
    return json.dumps({"data": parsed}).encode("utf-8")


@router.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(full_path: str, request: Request) -> Response:
    path = "/" + full_path
    env_name = resolve_route(path)
    if env_name is None:
        return Response(
            content=json.dumps({"error": {"code": "NOT_FOUND", "message": "no route configured for this path"}}),
            status_code=404,
            media_type="application/json",
        )

    target_base = _UPSTREAM_BY_ENV_NAME[env_name]
    body = await request.body()
    forward_headers = {k: v for k, v in request.headers.items() if k.lower() not in _STRIP_REQUEST_HEADERS}

    try:
        # 120s, not the original 30s -- a chat turn against the Employee Information agent can now involve
        # multiple live GreytHR-backed tool calls.
        async with httpx.AsyncClient(base_url=target_base, timeout=120.0) as client:
            upstream = await client.request(
                request.method, path, params=request.query_params, headers=forward_headers, content=body,
            )
    except httpx.HTTPError:
        return Response(
            content=json.dumps({"error": {"code": "DATA_UNAVAILABLE", "message": "upstream service unreachable"}}),
            status_code=503,
            media_type="application/json",
        )

    content_type = upstream.headers.get("content-type", "")
    if 200 <= upstream.status_code < 300:
        response_body = wrap_success_body(upstream.content, content_type)
    else:
        response_body = upstream.content

    response_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in _STRIP_RESPONSE_HEADERS}
    return Response(
        content=response_body, status_code=upstream.status_code,
        headers=response_headers, media_type=content_type or None,
    )
