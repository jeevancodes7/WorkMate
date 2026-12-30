"""libs/resilience/circuit_breaker.py -- the generic CLOSED/OPEN/HALF_OPEN state machine shared by mcpservice's
GreytHR client and agentservice's LLM gateway integration."""
import pytest

from libs.resilience.circuit_breaker import CircuitBreaker, CircuitOpenError, CircuitState


class _FakeClock:
    def __init__(self, start: float = 0.0):
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _breaker(monkeypatch, clock: _FakeClock, **kwargs) -> CircuitBreaker:
    import libs.resilience.circuit_breaker as module
    monkeypatch.setattr(module.time, "monotonic", clock.monotonic)
    defaults = {"name": "test", "failure_threshold": 3, "cooldown_seconds": 10.0}
    defaults.update(kwargs)
    return CircuitBreaker(**defaults)


@pytest.mark.asyncio
async def test_closed_to_open_after_consecutive_failure_threshold(monkeypatch):
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=3)

    for _ in range(2):
        await breaker.before_call()
        await breaker.record_failure()
    assert breaker.state == CircuitState.CLOSED

    await breaker.before_call()
    await breaker.record_failure()
    assert breaker.state == CircuitState.OPEN


@pytest.mark.asyncio
async def test_open_fails_fast_without_calling_dependency(monkeypatch):
    """OPEN must reject before_call() immediately -- no HTTP call, no
    rate-limiter wait, zero attempt at the guarded dependency."""
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=1, cooldown_seconds=100.0)

    await breaker.before_call()
    await breaker.record_failure()
    assert breaker.state == CircuitState.OPEN

    dependency_called = False

    async def _guarded_call():
        nonlocal dependency_called
        try:
            await breaker.before_call()
        except CircuitOpenError:
            return "short-circuited"
        dependency_called = True
        return "should not reach here"

    result = await _guarded_call()
    assert result == "short-circuited"
    assert dependency_called is False


@pytest.mark.asyncio
async def test_stays_open_during_cooldown(monkeypatch):
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=1, cooldown_seconds=10.0)
    await breaker.before_call()
    await breaker.record_failure()
    assert breaker.state == CircuitState.OPEN

    clock.advance(5.0)
    with pytest.raises(CircuitOpenError):
        await breaker.before_call()
    assert breaker.state == CircuitState.OPEN


@pytest.mark.asyncio
async def test_half_opens_after_cooldown_elapses(monkeypatch):
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=1, cooldown_seconds=10.0)
    await breaker.before_call()
    await breaker.record_failure()

    clock.advance(10.0)
    await breaker.before_call()  # does not raise -- this is the probe
    assert breaker.state == CircuitState.HALF_OPEN


@pytest.mark.asyncio
async def test_successful_probe_closes_the_circuit(monkeypatch):
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=1, cooldown_seconds=10.0)
    await breaker.before_call()
    await breaker.record_failure()
    clock.advance(10.0)
    await breaker.before_call()

    await breaker.record_success()

    assert breaker.state == CircuitState.CLOSED
    # A fresh failure afterward must take the FULL threshold again -- the
    # probe's success genuinely reset the consecutive-failure count.
    await breaker.before_call()
    await breaker.record_failure()
    assert breaker.state == CircuitState.OPEN  # threshold=1, so this alone reopens -- expected


@pytest.mark.asyncio
async def test_failed_probe_reopens_and_restarts_cooldown(monkeypatch):
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=1, cooldown_seconds=10.0)
    await breaker.before_call()
    await breaker.record_failure()
    clock.advance(10.0)
    await breaker.before_call()  # HALF_OPEN probe

    await breaker.record_failure()
    assert breaker.state == CircuitState.OPEN

    # Cooldown restarted from THIS failure, not the original one -- still
    # OPEN just after, must wait the full cooldown again.
    with pytest.raises(CircuitOpenError):
        await breaker.before_call()


@pytest.mark.asyncio
async def test_success_between_failures_resets_consecutive_count(monkeypatch):
    """An intermittent single blip must never strand the breaker one
    failure away from OPEN indefinitely."""
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=3)

    await breaker.before_call()
    await breaker.record_failure()
    await breaker.before_call()
    await breaker.record_failure()
    await breaker.before_call()
    await breaker.record_success()  # resets the count
    assert breaker.state == CircuitState.CLOSED

    await breaker.before_call()
    await breaker.record_failure()
    assert breaker.state == CircuitState.CLOSED  # only 1 consecutive failure since the reset


@pytest.mark.asyncio
async def test_concurrent_calls_during_half_open_only_probe_once(monkeypatch):
    """Multiple callers arriving once the cooldown has elapsed must not
    ALL be let through as probes -- only one at a time, per
    half_open_max_calls=1."""
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=1, cooldown_seconds=10.0, half_open_max_calls=1)
    await breaker.before_call()
    await breaker.record_failure()
    clock.advance(10.0)

    allowed = 0
    rejected = 0
    for _ in range(5):
        try:
            await breaker.before_call()
            allowed += 1
        except CircuitOpenError:
            rejected += 1

    assert allowed == 1
    assert rejected == 4


@pytest.mark.asyncio
async def test_before_call_is_noop_while_closed(monkeypatch):
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=5)
    for _ in range(10):
        await breaker.before_call()  # never raises while CLOSED
    assert breaker.state == CircuitState.CLOSED


@pytest.mark.asyncio
async def test_reset_forces_fresh_closed_state(monkeypatch):
    clock = _FakeClock()
    breaker = _breaker(monkeypatch, clock, failure_threshold=1)
    await breaker.before_call()
    await breaker.record_failure()
    assert breaker.state == CircuitState.OPEN

    breaker.reset()

    assert breaker.state == CircuitState.CLOSED
    await breaker.before_call()  # does not raise -- fully reset
