"""verify_jwt_signature() — signed-JWT fixtures generated in-test via `cryptography`, no real Keycloak needed."""
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwk, jwt

from security.keycloak_integration import authorization

ISSUER = "https://sso.example.internal/realms/hrms"
KID = "test-key-1"


def _generate_keypair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


def _jwks_for(public_pem: bytes) -> dict:
    key_dict = jwk.construct(public_pem, algorithm="RS256").to_dict()
    key_dict["kid"] = KID
    key_dict["use"] = "sig"
    return {"keys": [key_dict]}


def _make_token(private_pem: bytes, **claim_overrides) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        # Lowercase Keycloak REALM roles, not a custom "role" claim -- see
        # roles.py's Role docstring. A real token also carries Keycloak's
        # own boilerplate roles alongside the one that matters here.
        "realm_access": {"roles": ["default-roles-workmate", "offline_access", "manager"]},
        "employee_id": "E123",
        "department": "Engineering",
        "cost_centre": "CC-42",
        "reporting_manager_id": "E999",
        "iat": now,
        "exp": now + 300,
    }
    claims.update(claim_overrides)
    return jwt.encode(claims, private_pem, algorithm="RS256", headers={"kid": KID})


@pytest.fixture
def keypair():
    return _generate_keypair()


@pytest.fixture(autouse=True)
def _reset_jwks_cache():
    authorization._jwks_cache = None
    authorization._jwks_fetched_at = 0.0
    yield
    authorization._jwks_cache = None
    authorization._jwks_fetched_at = 0.0


@pytest.fixture(autouse=True)
def _issuer(monkeypatch):
    monkeypatch.setattr(authorization, "KEYCLOAK_ISSUER", ISSUER)


@pytest.mark.asyncio
async def test_valid_token_returns_expected_claims(monkeypatch, keypair):
    private_pem, public_pem = keypair
    token = _make_token(private_pem)

    async def _fake_get_jwks():
        return _jwks_for(public_pem)

    monkeypatch.setattr(authorization, "_get_jwks", _fake_get_jwks)

    claims = await authorization.verify_jwt_signature(token)
    assert claims == {
        "role": "manager",
        "employee_id": "E123",
        "department": "Engineering",
        "cost_centre": "CC-42",
        "reporting_manager_id": "E999",
    }


@pytest.mark.asyncio
async def test_expired_token_raises(monkeypatch, keypair):
    private_pem, public_pem = keypair
    now = int(time.time())
    token = _make_token(private_pem, iat=now - 600, exp=now - 300)

    async def _fake_get_jwks():
        return _jwks_for(public_pem)

    monkeypatch.setattr(authorization, "_get_jwks", _fake_get_jwks)

    with pytest.raises(authorization.TokenValidationError):
        await authorization.verify_jwt_signature(token)


@pytest.mark.asyncio
async def test_tampered_signature_raises(monkeypatch, keypair):
    private_pem, _ = keypair
    _, other_public_pem = _generate_keypair()  # JWKS built from a DIFFERENT keypair
    token = _make_token(private_pem)

    async def _fake_get_jwks():
        return _jwks_for(other_public_pem)

    monkeypatch.setattr(authorization, "_get_jwks", _fake_get_jwks)

    with pytest.raises(authorization.TokenValidationError):
        await authorization.verify_jwt_signature(token)


@pytest.mark.asyncio
async def test_disallowed_role_raises(monkeypatch, keypair):
    """No recognized role among the token's realm roles -- e.g. Keycloak's
    own boilerplate roles only, or a mistyped/unrecognized one."""
    private_pem, public_pem = keypair
    token = _make_token(private_pem, realm_access={"roles": ["default-roles-workmate", "SuperAdmin"]})

    async def _fake_get_jwks():
        return _jwks_for(public_pem)

    monkeypatch.setattr(authorization, "_get_jwks", _fake_get_jwks)

    with pytest.raises(authorization.TokenValidationError):
        await authorization.verify_jwt_signature(token)


@pytest.mark.asyncio
async def test_ambiguous_multiple_matched_roles_raises(monkeypatch, keypair):
    """Fails closed if a token somehow carries more than one recognized
    role -- verify_jwt_signature() must pick exactly one, never guess."""
    private_pem, public_pem = keypair
    token = _make_token(private_pem, realm_access={"roles": ["manager", "hod"]})

    async def _fake_get_jwks():
        return _jwks_for(public_pem)

    monkeypatch.setattr(authorization, "_get_jwks", _fake_get_jwks)

    with pytest.raises(authorization.TokenValidationError):
        await authorization.verify_jwt_signature(token)


@pytest.mark.asyncio
async def test_jwks_ttl_cache_avoids_refetch(monkeypatch, keypair):
    _, public_pem = keypair
    jwks = _jwks_for(public_pem)
    call_count = 0

    class _FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return jwks

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            nonlocal call_count
            call_count += 1
            return _FakeResponse()

    monkeypatch.setattr(authorization.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(authorization, "JWKS_CACHE_TTL_SECONDS", 300)

    await authorization._get_jwks()
    await authorization._get_jwks()

    assert call_count == 1
