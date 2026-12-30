"""libs/resilience/single_flight.py -- in-flight-only coalescing shared by mcpservice's GreytHR-backed
roster/categories/org-tree/filtered-search fetches."""
import asyncio

import pytest

from libs.resilience.single_flight import SingleFlight


@pytest.mark.asyncio
async def test_concurrent_identical_keys_share_one_underlying_call():
    calls = {"n": 0}
    sf = SingleFlight()

    async def _factory():
        calls["n"] += 1
        await asyncio.sleep(0.02)
        return "result"

    results = await asyncio.gather(*(sf.run("k", _factory) for _ in range(5)))

    assert calls["n"] == 1
    assert results == ["result"] * 5


@pytest.mark.asyncio
async def test_different_keys_never_share():
    calls = {"n": 0}
    sf = SingleFlight()

    async def _factory():
        calls["n"] += 1
        return calls["n"]

    r1 = await sf.run("a", _factory)
    r2 = await sf.run("b", _factory)

    assert calls["n"] == 2
    assert r1 != r2


@pytest.mark.asyncio
async def test_sequential_calls_after_completion_are_fresh_not_cached():
    """No retention after the in-flight window ends -- this is NOT a
    cache. The second call, even immediately after the first completes,
    must trigger its own fresh fetch."""
    calls = {"n": 0}
    sf = SingleFlight()

    async def _factory():
        calls["n"] += 1
        return calls["n"]

    r1 = await sf.run("k", _factory)
    r2 = await sf.run("k", _factory)

    assert calls["n"] == 2
    assert r1 == 1
    assert r2 == 2


@pytest.mark.asyncio
async def test_failed_call_propagates_and_leaves_no_stale_entry():
    calls = {"n": 0}
    sf = SingleFlight()

    async def _flaky_factory():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("downstream unavailable")
        return "recovered"

    with pytest.raises(RuntimeError):
        await sf.run("k", _flaky_factory)

    # Next call for the SAME key must be a fresh attempt, not blocked or
    # replaying the previous failure.
    result = await sf.run("k", _flaky_factory)
    assert result == "recovered"
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_all_concurrent_waiters_see_the_same_failure():
    sf = SingleFlight()
    calls = {"n": 0}

    async def _factory():
        calls["n"] += 1
        await asyncio.sleep(0.02)
        raise RuntimeError("boom")

    results = await asyncio.gather(*(sf.run("k", _factory) for _ in range(3)), return_exceptions=True)

    assert calls["n"] == 1  # only one real attempt, even though it failed
    assert all(isinstance(r, RuntimeError) for r in results)


@pytest.mark.asyncio
async def test_one_waiters_cancellation_does_not_cancel_the_shared_task_for_others():
    """The critical asyncio.shield() fix: caller A's own cancellation
    (e.g. its own timeout) must only detach caller A -- caller B, still
    waiting on the same key, must still get the real result."""
    sf = SingleFlight()
    calls = {"n": 0}

    async def _factory():
        calls["n"] += 1
        await asyncio.sleep(0.1)
        return "completed"

    async def _waiter_a():
        # Cancelled well before the factory's 0.1s completes.
        return await asyncio.wait_for(sf.run("k", _factory), timeout=0.02)

    async def _waiter_b():
        return await sf.run("k", _factory)

    results = await asyncio.gather(_waiter_a(), _waiter_b(), return_exceptions=True)

    assert isinstance(results[0], asyncio.TimeoutError)
    assert results[1] == "completed"  # NOT cancelled/killed by waiter A's own timeout
    assert calls["n"] == 1  # still only one real underlying call


@pytest.mark.asyncio
async def test_sole_waiter_cancelling_does_not_cancel_the_shared_task():
    """asyncio.shield's actual guarantee: an outer await's cancellation (here, the ONLY waiter's own scope)
    never cancels the inner shared task -- it just detaches that waiter."""
    sf = SingleFlight()
    completed = {"flag": False}

    async def _factory():
        await asyncio.sleep(0.05)
        completed["flag"] = True
        return "done"

    async def _sole_waiter():
        return await asyncio.wait_for(sf.run("k", _factory), timeout=0.01)

    with pytest.raises(asyncio.TimeoutError):
        await _sole_waiter()

    # The shared task is still registered and still running -- the sole
    # waiter's own cancellation did not touch it.
    assert "k" in sf._in_flight
    assert completed["flag"] is False

    await asyncio.sleep(0.1)  # let the orphaned shared task actually finish

    assert completed["flag"] is True
    assert "k" not in sf._in_flight  # cleaned up once IT completed, not when the waiter left


@pytest.mark.asyncio
async def test_directly_cancelling_the_shared_task_still_cleans_up_the_registry():
    """If the underlying shared task itself is cancelled directly."""
    sf = SingleFlight()

    async def _slow_factory():
        await asyncio.sleep(5)
        return "should never get here"

    async def _waiter():
        return await sf.run("k", _slow_factory)

    waiter_task = asyncio.create_task(_waiter())
    await asyncio.sleep(0.01)  # let it register in the single-flight map
    shared_task = sf._in_flight["k"]
    shared_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter_task  # shield still propagates the shared task's OWN cancellation to waiters

    assert "k" not in sf._in_flight

    calls = {"n": 0}

    async def _fast_factory():
        calls["n"] += 1
        return "fresh"

    result = await asyncio.wait_for(sf.run("k", _fast_factory), timeout=1.0)
    assert result == "fresh"
    assert calls["n"] == 1
