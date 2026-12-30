"""app/api/dependencies.py::get_bearer_token() -- direct unit tests (not
through a real HTTP request, just calling it with the raw Header value
FastAPI would have already resolved)."""
import pytest
from fastapi import HTTPException

from app.api.dependencies import get_bearer_token


def test_missing_header_raises_401():
    with pytest.raises(HTTPException) as exc_info:
        get_bearer_token(None)
    assert exc_info.value.status_code == 401


def test_malformed_header_raises_401():
    with pytest.raises(HTTPException) as exc_info:
        get_bearer_token("NotBearer sometoken")
    assert exc_info.value.status_code == 401


def test_bearer_with_no_token_raises_401():
    with pytest.raises(HTTPException) as exc_info:
        get_bearer_token("Bearer ")
    assert exc_info.value.status_code == 401


def test_well_formed_header_returns_token():
    assert get_bearer_token("Bearer abc123") == "abc123"


def test_bearer_scheme_is_case_insensitive():
    assert get_bearer_token("bearer abc123") == "abc123"
