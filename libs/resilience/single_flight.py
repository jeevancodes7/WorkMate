"""Generic in-flight-only single-flight coalescing -- concurrent callers asking for the IDENTICAL underlying
work share ONE shared coroutine/Task; the moment it finishes."""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Hashable


class SingleFlight:
    """One instance per resource/dependency (e.g. one per GreytHRClient), mirroring the same
    per-process-singleton convention as CircuitBreaker/ _RateLimiter in this codebase."""

    def __init__(self) -> None:
        self._in_flight: dict[Hashable, asyncio.Task] = {}

    async def run(self, key: Hashable, factory: Callable[[], Awaitable[Any]]) -> Any:
        """If a call for `key` is already in flight, await its result
        (shielded from this caller's own cancellation) instead of starting
        a new one. Otherwise, start `factory()` as the shared task."""
        task = self._in_flight.get(key)
        if task is None:
            task = asyncio.create_task(factory())
            self._in_flight[key] = task
            task.add_done_callback(self._make_cleanup(key, task))
        return await asyncio.shield(task)

    def _make_cleanup(self, key: Hashable, task: asyncio.Task) -> Callable[[asyncio.Task], None]:
        def _cleanup(finished_task: asyncio.Task) -> None:
            # Only remove OUR OWN entry -- guards against a (shouldn't-
            # happen, but defensive) case where a newer task was already
            # registered under the same key by the time this fires.
            if self._in_flight.get(key) is task:
                del self._in_flight[key]
            # Touch the exception (if any) so a real failure that every external waiter happened to detach from
            # (all cancelled before the shared task finished) doesn't trigger asyncio's "Task exception was
            # never retrieved" warning.
            if not finished_task.cancelled():
                finished_task.exception()
        return _cleanup
