"""POST /api/v1/ai/chat -- the real HTTP front door."""
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.agents.employee import agent as employee_agent
from app.agents.shared import access

CLAIMS = {
    "role": "Employee", "employee_id": "EMP1002", "department": "Leadership",
    "cost_centre": "CC-LDR-001", "reporting_manager_id": None,
}


class _FakeStateSnapshot:
    def __init__(self, values):
        self.values = values


class _FakeCompiledGraph:
    """existing_snapshots maps thread_id -> state dict (empty/absent means no real checkpoint for that thread
    yet). ainvoke_result is returned verbatim from every ainvoke() call; ainvoke_calls records each call's args
    for assertions."""
    def __init__(self, ainvoke_result, existing_snapshots=None):
        self.ainvoke_result = ainvoke_result
        self.existing_snapshots = existing_snapshots or {}
        self.ainvoke_calls = []

    async def aget_state(self, config):
        thread_id = config["configurable"]["thread_id"]
        return _FakeStateSnapshot(self.existing_snapshots.get(thread_id, {}))

    async def ainvoke(self, state_update, config):
        self.ainvoke_calls.append((state_update, config))
        return self.ainvoke_result


@pytest.fixture
def client():
    return TestClient(main_module.app)


def _install_fake_graph(result, existing_snapshots=None):
    fake = _FakeCompiledGraph(result, existing_snapshots)
    main_module.app.state.compiled_graph = fake
    return fake


@pytest.fixture(autouse=True)
def _mock_authorize(monkeypatch):
    async def _authorize(target, hierarchy, token):
        return {"claims": CLAIMS, "allowed": True, "allowed_fields": [], "record": None}
    monkeypatch.setattr(access, "authorize", _authorize)
    return _authorize


def test_missing_authorization_header_returns_401(client):
    _install_fake_graph({"messages": [], "response_category": "A"})

    resp = client.post("/api/v1/ai/chat", json={"prompt": "hi"})

    assert resp.status_code == 401


def test_category_a_without_final_blocks_falls_back_to_text_block(client):
    """Regression guard for a real bug confirmed via live testing through the real HTTP path with a real
    Keycloak token: off_topic_response_node."""
    _install_fake_graph({
        "messages": [{"role": "assistant", "content": "I'm the Employee Information Agent..."}],
        "response_category": "A",
        # deliberately no final_blocks/final_provenance -- matches
        # off_topic_response_node's/clarify_response_node's actual shape
    })

    resp = client.post(
        "/api/v1/ai/chat", json={"prompt": "what's the weather today?", "conversationId": None},
        headers={"Authorization": "Bearer tok123"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["blocks"] == [{"type": "text", "content": "I'm the Employee Information Agent..."}]


def test_new_conversation_bootstraps_identity_and_populates_state(client):
    fake = _install_fake_graph({
        "messages": [{"role": "assistant", "content": "hi"}],
        "response_category": "A",
        "final_blocks": [{"type": "text", "content": "hi"}],
        "final_provenance": {"source": "HRMS", "synced_at": "12 Aug 2026, 03:15 PM", "stale": False},
    })

    resp = client.post(
        "/api/v1/ai/chat", json={"prompt": "What's my department?", "conversationId": None},
        headers={"Authorization": "Bearer tok123"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["blocks"] == [{"type": "text", "content": "hi"}]
    assert body["provenance"] == {"source": "HRMS", "syncedAt": "12 Aug 2026, 03:15 PM", "stale": False}
    assert "conversationId" in body and "messageId" in body

    state_update, config = fake.ainvoke_calls[0]
    assert state_update["employee_id"] == "EMP1002"
    assert state_update["user_role"] == "Employee"
    assert config["configurable"]["token"] == "tok123"
    assert config["configurable"]["thread_id"] == body["conversationId"]


def test_unknown_conversation_id_still_bootstraps_identity(client, monkeypatch):
    """Security-relevant case: a client-supplied conversationId with no real
    checkpointed snapshot must NOT skip identity verification, even though
    the client claims it's a continuing conversation."""
    calls = []

    async def _authorize(target, hierarchy, token):
        calls.append(True)
        return {"claims": CLAIMS, "allowed": True, "allowed_fields": [], "record": None}

    monkeypatch.setattr(access, "authorize", _authorize)

    fake = _install_fake_graph(
        {"messages": [{"role": "assistant", "content": "hi"}], "response_category": "A"},
        existing_snapshots={},  # "some-foreign-id" has no real snapshot
    )

    resp = client.post(
        "/api/v1/ai/chat", json={"prompt": "hi", "conversationId": "some-foreign-id"},
        headers={"Authorization": "Bearer tok123"},
    )

    assert resp.status_code == 200
    assert calls  # _authorize (bootstrap) WAS called despite a supplied conversationId
    state_update, _ = fake.ainvoke_calls[0]
    assert state_update.get("employee_id") == "EMP1002"  # real new_state(), not a partial update


def test_continuing_conversation_rechecks_identity_and_resets_turn_state(client):
    fake = _install_fake_graph(
        {"messages": [{"role": "assistant", "content": "hi"}], "response_category": "A"},
        existing_snapshots={"real-thread": {"employee_id": "EMP1002", "user_role": "HR"}},
    )

    resp = client.post(
        "/api/v1/ai/chat", json={"prompt": "and my cost centre?", "conversationId": "real-thread"},
        headers={"Authorization": "Bearer tok123"},
    )

    assert resp.status_code == 200
    state_update, _ = fake.ainvoke_calls[0]
    assert state_update["messages"] == [{"role": "user", "content": "and my cost centre?"}]
    # The role comes from this turn's check, not from the stored conversation.
    assert state_update["user_role"] == "Employee"
    # Per-turn: a stale audit_id would re-complete an immutable audit row (409).
    assert state_update["audit_id"] is None


@pytest.mark.parametrize("auth,status", [
    ({"claims": {}, "allowed": False}, 401),  # invalid token
    ({"claims": {}, "allowed": False, "verification_failed": True}, 503),  # could not be checked
    ({"claims": {**CLAIMS, "employee_id": "EMP9999"}, "allowed": True}, 404),  # valid, but someone else
])
def test_only_the_owner_can_continue_a_conversation(client, monkeypatch, auth, status):
    async def _authorize(target, hierarchy, token):
        return auth

    monkeypatch.setattr(access, "authorize", _authorize)
    fake = _install_fake_graph(
        {"messages": [{"role": "assistant", "content": "secret"}], "response_category": "A"},
        existing_snapshots={"real-thread": {"employee_id": "EMP1002"}},
    )

    resp = client.post(
        "/api/v1/ai/chat", json={"prompt": "my leave balance", "conversationId": "real-thread"},
        headers={"Authorization": "Bearer other"},
    )

    assert resp.status_code == status
    assert not fake.ainvoke_calls


def test_bootstrap_denied_returns_401_before_ainvoke(client, monkeypatch):
    async def _authorize(target, hierarchy, token):
        return {"claims": {}, "allowed": False, "allowed_fields": None, "record": None}

    monkeypatch.setattr(access, "authorize", _authorize)

    def _ainvoke_should_not_be_called(*a, **kw):
        raise AssertionError("ainvoke must never be reached when bootstrap denies")

    fake = _install_fake_graph({"messages": []})
    fake.ainvoke = _ainvoke_should_not_be_called

    resp = client.post(
        "/api/v1/ai/chat", json={"prompt": "hi"}, headers={"Authorization": "Bearer expired-or-invalid"},
    )

    assert resp.status_code == 401


def test_category_c_returns_403_forbidden(client):
    _install_fake_graph({
        "messages": [{"role": "assistant", "content": "You are not authorized to access the requested employee information."}],
        "response_category": "C",
    })

    resp = client.post("/api/v1/ai/chat", json={"prompt": "hi"}, headers={"Authorization": "Bearer tok123"})

    assert resp.status_code == 403
    assert resp.json()["detail"]["error"]["code"] == "FORBIDDEN"


def test_category_d_returns_503_data_unavailable(client):
    _install_fake_graph({
        "messages": [{"role": "assistant", "content": "data unavailable"}],
        "response_category": "D",
    })

    resp = client.post("/api/v1/ai/chat", json={"prompt": "hi"}, headers={"Authorization": "Bearer tok123"})

    assert resp.status_code == 503
    assert resp.json()["detail"]["error"]["code"] == "DATA_UNAVAILABLE"


def test_category_b_still_clarifying_returns_clarification_field(client):
    _install_fake_graph({
        "messages": [{"role": "assistant", "content": "Which one did you mean?"}],
        "response_category": "B",
        "is_clarification": True,
    })

    resp = client.post("/api/v1/ai/chat", json={"prompt": "show Rahul"}, headers={"Authorization": "Bearer tok123"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["clarification"] == {"question": "Which one did you mean?"}
    assert body["blocks"] == []


def test_category_b_escalated_returns_plain_text_block(client):
    _install_fake_graph({
        "messages": [{"role": "assistant", "content": "I've been unable to identify..."}],
        "response_category": "B",
        "is_clarification": False,
    })

    resp = client.post("/api/v1/ai/chat", json={"prompt": "show Rahul"}, headers={"Authorization": "Bearer tok123"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["clarification"] is None
    assert body["blocks"] == [{"type": "text", "content": "I've been unable to identify..."}]


def test_category_e_returns_plain_text_block_not_an_error(client):
    _install_fake_graph({
        "messages": [{"role": "assistant", "content": "This action is not available in the current version."}],
        "response_category": "E",
    })

    resp = client.post("/api/v1/ai/chat", json={"prompt": "delete E123"}, headers={"Authorization": "Bearer tok123"})

    assert resp.status_code == 200
    assert resp.json()["blocks"][0]["type"] == "text"


@pytest.mark.parametrize("intent,expected", [
    ("employee_information", "employee"),
    ("leave", "leave"),
    ("attendance", "attendance"),
    ("multi_domain", "unknown"),
    ("greeting", "unknown"),
    ("meta_question", "unknown"),
    ("off_topic", "unknown"),
    ("unclear", "unknown"),
])
def test_agent_source_reflects_the_domain_that_actually_answered(client, intent, expected):
    """agent_source was previously hardcoded "employee" regardless of which domain (or none -- a greeting/meta-
    question/off-topic/multi-domain turn isn't really any single domain) actually produced the response."""
    _install_fake_graph({
        "messages": [{"role": "assistant", "content": "answer"}],
        "response_category": "A",
        "final_blocks": [{"type": "text", "content": "answer"}],
        "intent": intent,
    })

    resp = client.post("/api/v1/ai/chat", json={"prompt": "hi"}, headers={"Authorization": "Bearer tok123"})

    assert resp.status_code == 200
    assert resp.json()["agentSource"] == expected


def test_agent_source_defaults_to_unknown_when_intent_is_missing(client):
    _install_fake_graph({
        "messages": [{"role": "assistant", "content": "answer"}],
        "response_category": "A",
        "final_blocks": [{"type": "text", "content": "answer"}],
    })

    resp = client.post("/api/v1/ai/chat", json={"prompt": "hi"}, headers={"Authorization": "Bearer tok123"})

    assert resp.json()["agentSource"] == "unknown"


def test_clarification_agent_source_reflects_the_clarifying_domain(client):
    _install_fake_graph({
        "messages": [{"role": "assistant", "content": "Which one did you mean?"}],
        "response_category": "B",
        "is_clarification": True,
        "intent": "leave",
    })

    resp = client.post("/api/v1/ai/chat", json={"prompt": "show Rahul"}, headers={"Authorization": "Bearer tok123"})

    assert resp.json()["agentSource"] == "leave"


def test_feedback_accepted_returns_204(client):
    """Regression: uiservice's sendFeedback() has been POSTing here since it was built, 404ing every time
    (silently -- its own catch block swallows the error)."""
    resp = client.post(
        "/api/v1/ai/feedback",
        json={"messageId": "m1", "rating": "helpful"},
        headers={"Authorization": "Bearer tok123"},
    )
    assert resp.status_code == 204
    assert resp.content == b""


def test_feedback_accepts_not_helpful_rating(client):
    resp = client.post(
        "/api/v1/ai/feedback",
        json={"messageId": "m1", "rating": "not_helpful"},
        headers={"Authorization": "Bearer tok123"},
    )
    assert resp.status_code == 204


def test_feedback_rejects_invalid_rating(client):
    resp = client.post(
        "/api/v1/ai/feedback",
        json={"messageId": "m1", "rating": "amazing"},
        headers={"Authorization": "Bearer tok123"},
    )
    assert resp.status_code == 422


def test_feedback_missing_auth_header_returns_401(client):
    resp = client.post("/api/v1/ai/feedback", json={"messageId": "m1", "rating": "helpful"})
    assert resp.status_code == 401
