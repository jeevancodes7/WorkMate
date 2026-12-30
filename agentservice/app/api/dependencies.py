"""Shared dependencies: extracts the bearer token from the incoming request."""
from fastapi import Header, HTTPException


def get_bearer_token(authorization_header: str | None = Header(default=None, alias="Authorization")) -> str:
    if not authorization_header:
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    scheme, _, token = authorization_header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Malformed Authorization header, expected: Bearer <token>")
    return token
