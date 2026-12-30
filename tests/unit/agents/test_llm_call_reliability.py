"""Coverage for the bounded, backed-off LLM-call retry policy AND the turn-wide LLM time budget layered on top
of it, in each domain agent's graph.py (_call_llm/think) -- fixes two real, confirmed production bugs:"""
import httpx
import pytest

from app.agents.employee import graph as employee_graph
from app.agents.shared import tool_loop

CALLER = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}


class _FakeClock:
    """Deterministic stand-in for time.monotonic() -- advanced explicitly
    by test handlers/backoff to simulate elapsed time, without any real
    wall-clock waiting."""

    def __init__(self, start: float = 0.0):
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _install_fake_clock(monkeypatch, start: float = 0.0) -> _FakeClock:
    clock = _FakeClock(start)
    monkeypatch.setattr(tool_loop.time, "monotonic", clock.monotonic)
    return clock


def _install_clock_advancing_sleep(monkeypatch, clock: _FakeClock) -> list:
    """Backoff sleeps are real (asyncio.sleep) in production -- tests don't wait for them, but DO need the fake
    clock to reflect that time passed."""
    sleep_calls: list = []

    async def _fake_sleep(seconds):
        sleep_calls.append(seconds)
        clock.advance(seconds)

    monkeypatch.setattr(tool_loop.asyncio, "sleep", _fake_sleep)
    return sleep_calls


def _mock_llm_config(monkeypatch):
    monkeypatch.setattr(
        employee_graph.AGENT, "get_toolcalling_llm_config",
        lambda model_override=None: {"base_url": "http://llm.test", "api_key": "test-key", "model": model_override or "cerebro-llm"},
    )


@pytest.fixture(autouse=True)
def _reset_shared_http_client():
    """The shared, lazily-created LLM httpx client (this task's connection- reuse fix --
    _get_http_client()/close_http_client() in graph.py) is a MODULE-LEVEL singleton, constructed once and
    reused, by design, in production."""
    employee_graph.AGENT._http_client = None
    tool_loop.llm_circuit_breaker.reset()
    yield
    employee_graph.AGENT._http_client = None
    tool_loop.llm_circuit_breaker.reset()


def _install_transport(monkeypatch, handler) -> None:
    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def _client_with_mock_transport(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _client_with_mock_transport)


def _completion_response(*, content=None, tool_calls=None) -> httpx.Response:
    message = {"role": "assistant", "content": content, "tool_calls": tool_calls}
    return httpx.Response(200, json={"choices": [{"message": message}]})


# ---- _bounded_attempt_timeout: pure, no clock/transport needed -----------

def test_bounded_attempt_timeout_unaffected_when_ample_budget_remains():
    """Successful/normal-latitude requests must not be unnecessarily
    shrunk -- when plenty of turn budget remains, each component stays at
    its configured ceiling."""
    timeout = tool_loop._bounded_timeout(90.0)
    assert timeout.connect == tool_loop._LLM_HTTP_TIMEOUT.connect
    assert timeout.read == tool_loop._LLM_HTTP_TIMEOUT.read
    assert timeout.write == tool_loop._LLM_HTTP_TIMEOUT.write
    assert timeout.pool == tool_loop._LLM_HTTP_TIMEOUT.pool


def test_bounded_attempt_timeout_capped_when_budget_is_tight():
    timeout = tool_loop._bounded_timeout(3.0)
    assert timeout.connect == 3.0
    assert timeout.read == 3.0
    assert timeout.write == 3.0
    assert timeout.pool == 3.0


# ---- normal / per-call retry behavior (turn budget present but ample) ----

@pytest.mark.asyncio
async def test_successful_normal_completion_returns_immediately(monkeypatch):
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _completion_response(content="Your designation is Engineer.")

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "what is my designation?"}], clock.now + 90.0)

    assert msg["content"] == "Your designation is Engineer."
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_empty_completion_then_success_retries_once(monkeypatch):
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)
    call_count = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] == 1:
            return _completion_response(content=None, tool_calls=None)
        return _completion_response(content="Recovered on retry.")

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)

    assert msg["content"] == "Recovered on retry."
    assert call_count["n"] == 2
    assert "_llm_call_failed" not in msg


@pytest.mark.asyncio
async def test_read_timeout_then_success_retries(monkeypatch):
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)
    call_count = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise httpx.ReadTimeout("simulated read timeout", request=request)
        return _completion_response(content="Recovered after timeout.")

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)

    assert msg["content"] == "Recovered after timeout."
    assert call_count["n"] == 2


@pytest.mark.asyncio
async def test_non_retryable_http_error_is_not_retried(monkeypatch):
    """A 400 Bad Request (malformed request/message history, not a
    transient issue) must fail immediately -- retrying a deterministic
    application error wastes the retry budget for no benefit."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, json={"error": "bad request"})

    _install_transport(monkeypatch, _handler)

    with pytest.raises(httpx.HTTPStatusError):
        await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)

    assert len(calls) == 1  # no retry at all


@pytest.mark.asyncio
async def test_tool_call_response_passes_through_unchanged(monkeypatch):
    """A real tool-call completion must be returned exactly as received --
    neither the per-call retry fix nor the turn-budget fix alter tool-call
    handling at all."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    tool_calls = [{"id": "call_1", "type": "function", "function": {"name": "get_current_date", "arguments": "{}"}}]

    def _handler(request: httpx.Request) -> httpx.Response:
        return _completion_response(content=None, tool_calls=tool_calls)

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "what's today's date?"}], clock.now + 90.0)

    assert msg["tool_calls"] == tool_calls


# ---- turn budget: think()-level checks -----------------------------------

@pytest.mark.asyncio
async def test_multiple_think_iterations_share_one_deadline_and_succeed(monkeypatch):
    """Several successful THINK iterations, sharing the SAME
    llm_turn_deadline (never refreshed per-iteration) -- confirms ordinary
    multi-iteration turns are unaffected by the budget mechanism."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)

    def _handler(request: httpx.Request) -> httpx.Response:
        clock.advance(1.0)  # each call takes a little real time
        return _completion_response(content="ok")

    _install_transport(monkeypatch, _handler)

    deadline = clock.now + 90.0
    state = {"messages": [{"role": "user", "content": "hi"}], "iterations": 0, "llm_turn_deadline": deadline}

    for _ in range(3):
        state = {**state, **await employee_graph.AGENT.think(state)}
        assert "final_answer" not in state

    assert state["iterations"] == 3
    assert state["llm_turn_deadline"] == deadline  # never refreshed


@pytest.mark.asyncio
async def test_think_preserves_conversation_history(monkeypatch):
    """think() must append the new message to the EXISTING history, never
    replace/drop prior turns -- unaffected by either reliability fix."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)

    def _handler(request: httpx.Request) -> httpx.Response:
        return _completion_response(content="final answer")

    _install_transport(monkeypatch, _handler)

    prior = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
    state = {"messages": list(prior), "iterations": 2, "llm_turn_deadline": clock.now + 90.0}
    result = await employee_graph.AGENT.think(state)

    assert result["messages"][:2] == prior
    assert result["messages"][2]["content"] == "final answer"
    assert result["iterations"] == 3
    assert "final_answer" not in result


def test_existing_iteration_limit_still_enforced():
    """MAX_TOOL_CALL_ITERATIONS routing is completely independent of the
    new time budget -- both limits apply, whichever triggers first."""
    at_limit = {"iterations": employee_graph.MAX_TOOL_CALL_ITERATIONS}
    under_limit = {"iterations": employee_graph.MAX_TOOL_CALL_ITERATIONS - 1}
    assert employee_graph.AGENT.route_after_observe(at_limit) == "budget_exhausted"
    assert employee_graph.AGENT.route_after_observe(under_limit) == "think"


@pytest.mark.asyncio
async def test_turn_budget_exhausted_before_another_think_iteration(monkeypatch):
    """Requirement 6: if the turn budget is ALREADY exhausted before a new
    THINK iteration would start, the LLM is never called at all -- the
    reasoning loop stops immediately with the deterministic fallback."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _completion_response(content="should never be reached")

    _install_transport(monkeypatch, _handler)

    state = {
        "messages": [{"role": "user", "content": "hi"}], "iterations": 5,
        "llm_turn_deadline": clock.now - 1.0,  # already in the past
    }
    result = await employee_graph.AGENT.think(state)

    assert calls == []  # LLM never invoked
    assert result["final_answer"] == employee_graph.ZERO_HALLUCINATION_RESPONSE
    assert result["iterations"] == 6


@pytest.mark.asyncio
async def test_repeated_llm_failures_consume_the_turn_budget_and_stop_early(monkeypatch):
    """Requirement: repeated failures across attempts must be bounded by the turn budget, not just the per-call
    attempt count."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)
    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        clock.advance(40.0)  # simulate a slow, failing attempt
        raise httpx.ReadTimeout("simulated", request=request)

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 45.0)

    assert msg["_llm_call_failed"] is True
    assert len(calls) < tool_loop._MAX_LLM_CALL_ATTEMPTS


@pytest.mark.asyncio
async def test_turn_budget_exhausted_during_retry_skips_the_next_attempt(monkeypatch):
    """A single failing attempt that itself consumes nearly the whole
    remaining budget must prevent a second attempt from ever starting --
    the budget check happens before EVERY attempt, not just the first."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)
    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        clock.advance(29.5)  # leaves under _MIN_LLM_ATTEMPT_BUDGET_SECONDS
        raise httpx.ReadTimeout("simulated", request=request)

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 30.0)

    assert msg["_llm_call_failed"] is True
    assert len(calls) == 1  # no second attempt -- budget too tight to bother


@pytest.mark.asyncio
async def test_backoff_never_exceeds_remaining_budget(monkeypatch):
    """Requirement 15: backoff itself must never sleep longer than what remains of the turn budget."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    sleep_calls = _install_clock_advancing_sleep(monkeypatch, clock)

    def _handler(request: httpx.Request) -> httpx.Response:
        clock.advance(1.1)  # leaves only 0.2s of the 1.3s budget
        raise httpx.ReadTimeout("simulated", request=request)

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 1.3)

    assert msg["_llm_call_failed"] is True
    assert len(sleep_calls) == 1
    assert sleep_calls[0] == pytest.approx(0.2)
    assert sleep_calls[0] < tool_loop._LLM_RETRY_BACKOFF_SECONDS


@pytest.mark.asyncio
async def test_no_empty_response_reaches_think_after_budget_exhaustion(monkeypatch):
    """Requirement: never return an empty response. Whether _call_llm's
    OWN retries are exhausted, or the shared turn budget runs out first,
    think() must still produce a real, non-empty final_answer."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)

    def _handler(request: httpx.Request) -> httpx.Response:
        clock.advance(50.0)
        return _completion_response(content=None, tool_calls=None)

    _install_transport(monkeypatch, _handler)

    state = {
        "messages": [{"role": "user", "content": "hi"}], "iterations": 0,
        "llm_turn_deadline": clock.now + 45.0,
    }
    result = await employee_graph.AGENT.think(state)

    assert result["final_answer"] == employee_graph.ZERO_HALLUCINATION_RESPONSE
    assert result["final_answer"]  # truthy -- never None/empty string


@pytest.mark.asyncio
async def test_full_graph_run_falls_back_cleanly_when_turn_budget_never_allows_a_call(monkeypatch):
    """End-to-end through run_employee_agent_graph: a turn budget that's effectively zero from the start must
    still produce a normal, non-raising (answer, tool_results) result -- the fallback, with no LLM call ever
    attempted."""
    _mock_llm_config(monkeypatch)
    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _completion_response(content="should never be reached")

    _install_transport(monkeypatch, _handler)
    monkeypatch.setattr(tool_loop, "LLM_TURN_BUDGET_SECONDS", 0.0)

    answer, tool_results = await employee_graph.run_employee_agent_graph(
        CALLER, [{"role": "user", "content": "hi"}], token="tok",
    )

    assert answer == employee_graph.ZERO_HALLUCINATION_RESPONSE
    assert tool_results == []
    assert calls == []


# ---- LLM circuit breaker integration (shared llm_circuit_breaker, wired into _call_llm's attempt loop)
# -----------------------------------------

from libs.resilience.circuit_breaker import CircuitBreaker, CircuitOpenError, CircuitState  # noqa: E402


@pytest.fixture
def _test_breaker(monkeypatch):
    breaker = CircuitBreaker(name="test_llm", failure_threshold=2, cooldown_seconds=5.0)
    monkeypatch.setattr(tool_loop, "llm_circuit_breaker", breaker)
    return breaker


@pytest.mark.asyncio
async def test_llm_breaker_closed_to_open_after_repeated_failures(monkeypatch, _test_breaker):
    """CLOSED -> OPEN: only genuine upstream failures (retryable HTTP
    status here) count -- threshold=2 trips partway through one
    _call_llm's own 3-attempt retry loop."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)
    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500)

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)

    assert msg["_llm_call_failed"] is True
    assert _test_breaker.state == CircuitState.OPEN
    # 2 real HTTP attempts (reaching the threshold), the 3rd short-circuits
    # via the breaker instead of making another call.
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_llm_breaker_open_fails_fast_without_calling_llm(monkeypatch, _test_breaker):
    """OPEN: the very next _call_llm invocation must make ZERO HTTP calls
    and return the failure sentinel immediately."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)

    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    assert _test_breaker.state == CircuitState.OPEN

    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _completion_response(content="should never be reached")

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)

    assert msg["_llm_call_failed"] is True
    assert calls == []


@pytest.mark.asyncio
async def test_llm_breaker_half_opens_after_cooldown_and_closes_on_successful_probe(monkeypatch, _test_breaker):
    """cooldown elapsed -> HALF_OPEN -> successful probe -> CLOSED."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)

    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    assert _test_breaker.state == CircuitState.OPEN

    clock.advance(5.0)  # past cooldown_seconds=5.0

    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _completion_response(content="recovered")

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)

    assert msg["content"] == "recovered"
    assert len(calls) == 1  # exactly the one probe call
    assert _test_breaker.state == CircuitState.CLOSED


@pytest.mark.asyncio
async def test_llm_breaker_failed_probe_reopens(monkeypatch, _test_breaker):
    """cooldown elapsed -> HALF_OPEN -> probe fails -> OPEN again."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)

    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    clock.advance(5.0)

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)

    assert msg["_llm_call_failed"] is True
    assert _test_breaker.state == CircuitState.OPEN

    # Still OPEN immediately after -- cooldown restarted from the failed
    # probe, not still counting down from the original trip.
    with pytest.raises(CircuitOpenError):
        await _test_breaker.before_call()


@pytest.mark.asyncio
async def test_llm_breaker_concurrent_calls_only_one_probes(monkeypatch, _test_breaker):
    """Several concurrent _call_llm invocations arriving right as the cooldown elapses must not all attempt the
    LLM as "the probe" -- only one real call goes out, the rest short-circuit."""
    import asyncio as real_asyncio

    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)

    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    clock.advance(5.0)

    calls = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await real_asyncio.sleep(0)
        return _completion_response(content="recovered")

    _install_transport(monkeypatch, _handler)

    results = await real_asyncio.gather(*(
        employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)
        for _ in range(5)
    ))

    succeeded = [r for r in results if r.get("content") == "recovered"]
    failed = [r for r in results if r.get("_llm_call_failed")]
    assert len(succeeded) == 1
    assert len(failed) == 4
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_llm_breaker_records_failure_then_success_stays_closed_below_threshold(monkeypatch, _test_breaker):
    """Interaction with the existing retry policy: a transient failure that then succeeds on retry (within one
    _call_llm call, threshold=2) must NOT trip the breaker."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)
    call_count = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] == 1:
            return httpx.Response(500)
        return _completion_response(content="ok after one retry")

    _install_transport(monkeypatch, _handler)

    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)

    assert msg["content"] == "ok after one retry"
    assert _test_breaker.state == CircuitState.CLOSED


@pytest.mark.asyncio
async def test_llm_breaker_open_short_circuits_regardless_of_remaining_turn_budget(monkeypatch, _test_breaker):
    """The breaker check happens BEFORE the turn-budget check in the attempt loop -- an OPEN breaker must fail
    fast even with abundant turn budget remaining, never confused with (or masked by) a turn_budget_exhausted
    outcome."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)

    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    await _test_breaker.before_call()
    await _test_breaker.record_failure()
    assert _test_breaker.state == CircuitState.OPEN

    calls = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _completion_response(content="should never be reached")

    _install_transport(monkeypatch, _handler)

    # Ample remaining budget (90s) -- if the breaker check were skipped or
    # ordered after the budget check, this would behave identically to a
    # normal attempt and actually call the handler.
    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now + 90.0)

    assert msg["_llm_call_failed"] is True
    assert calls == []


@pytest.mark.asyncio
async def test_llm_breaker_turn_budget_exhaustion_without_breaker_tripping_is_reported_separately(monkeypatch):
    """The REAL shared breaker (untouched, still CLOSED from the autouse
    reset) must not be blamed for a plain turn-budget exhaustion -- these
    are two independent stop conditions."""
    _mock_llm_config(monkeypatch)
    clock = _install_fake_clock(monkeypatch)
    _install_clock_advancing_sleep(monkeypatch, clock)

    def _handler(request: httpx.Request) -> httpx.Response:
        return _completion_response(content="should never be reached")

    _install_transport(monkeypatch, _handler)

    # Deadline already in the past -- think()'s own pre-check would catch
    # this too, but calling _call_llm directly exercises the loop's own
    # first-attempt budget check.
    msg = await employee_graph.AGENT._call_llm([{"role": "user", "content": "hi"}], clock.now - 1.0)

    assert msg["_llm_call_failed"] is True
    assert tool_loop.llm_circuit_breaker.state == CircuitState.CLOSED
