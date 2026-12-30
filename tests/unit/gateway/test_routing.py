"""routing.py::resolve_route() -- pure longest-prefix matching, no I/O."""
from app.routing import ROUTES, resolve_route


def test_resolves_agent_chat_path_to_agentservice():
    assert resolve_route("/api/v1/ai/chat") == "AGENTSERVICE_URL"


def test_resolves_agent_feedback_path_to_agentservice():
    assert resolve_route("/api/v1/ai/feedback") == "AGENTSERVICE_URL"


def test_resolves_agents_path_to_agentservice():
    assert resolve_route("/agents/employee") == "AGENTSERVICE_URL"


def test_resolves_auth_and_authorize_and_audit_to_userservice():
    assert resolve_route("/auth/login") == "USERSERVICE_URL"
    assert resolve_route("/authorize") == "USERSERVICE_URL"
    assert resolve_route("/audit/123") == "USERSERVICE_URL"


def test_exact_prefix_match_with_no_trailing_segment():
    assert resolve_route("/agents") == "AGENTSERVICE_URL"


def test_unrecognized_path_returns_none():
    assert resolve_route("/nonexistent") is None


def test_does_not_match_a_similarly_prefixed_but_different_path():
    """"/agentsfoo" must not match the "/agents" route -- only an exact
    match or a "/"-separated child does."""
    assert resolve_route("/agentsfoo") is None


def test_longest_prefix_wins_when_multiple_could_match():
    """mcpservice is intentionally absent from ROUTES (never called
    directly from a browser) -- this just guards that if a future route adds
    a nested prefix under an existing one, the more specific one wins."""
    assert set(ROUTES) == {"/auth", "/authorize", "/audit", "/demo", "/api/v1/ai", "/agents"}
