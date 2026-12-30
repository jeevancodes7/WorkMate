"""Generic, hand-rolled circuit breaker (CLOSED -> OPEN -> HALF_OPEN -> CLOSED)."""
from __future__ import annotations

import logging
import time
from asyncio import Lock
from enum import Enum
from typing import Optional


class CircuitState(Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitOpenError(Exception):
    """Raised by CircuitBreaker.before_call() when the breaker is OPEN, or HALF_OPEN with its one probe slot
    already taken -- callers should treat this exactly like any other clean, fast "dependency unavailable"
    failure."""


class CircuitBreaker:
    """Call before_call() before attempting the guarded operation (raises CircuitOpenError if the call should be
    short-circuited instead), then call exactly one of record_success()/record_failure() afterward based on the
    outcome."""

    def __init__(
        self, *, name: str, failure_threshold: int, cooldown_seconds: float,
        half_open_max_calls: int = 1,
    ) -> None:
        self._name = name
        self._failure_threshold = failure_threshold
        self._cooldown_seconds = cooldown_seconds
        self._half_open_max_calls = half_open_max_calls
        self._logger = logging.getLogger(f"resilience.circuit_breaker.{name}")
        self._lock = Lock()
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._opened_at: Optional[float] = None
        self._half_open_calls_in_flight = 0

    @property
    def state(self) -> CircuitState:
        return self._state

    def reset(self) -> None:
        """Forces the breaker back to a fresh CLOSED state -- not used by any production call site (a breaker
        earns its way back to CLOSED via a successful HALF_OPEN probe, never an external reset)."""
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._opened_at = None
        self._half_open_calls_in_flight = 0

    async def before_call(self) -> None:
        async with self._lock:
            if self._state == CircuitState.OPEN:
                assert self._opened_at is not None
                if time.monotonic() - self._opened_at >= self._cooldown_seconds:
                    self._state = CircuitState.HALF_OPEN
                    self._half_open_calls_in_flight = 0
                    self._logger.warning("circuit %s HALF_OPEN, probing", self._name)
                else:
                    raise CircuitOpenError(f"{self._name} circuit is OPEN")

            if self._state == CircuitState.HALF_OPEN:
                if self._half_open_calls_in_flight >= self._half_open_max_calls:
                    raise CircuitOpenError(f"{self._name} circuit is HALF_OPEN, probe already in flight")
                self._half_open_calls_in_flight += 1

    async def record_success(self) -> None:
        async with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._logger.warning("circuit %s CLOSED, probe succeeded", self._name)
            self._state = CircuitState.CLOSED
            self._consecutive_failures = 0
            self._opened_at = None
            self._half_open_calls_in_flight = 0

    async def record_failure(self) -> None:
        async with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._logger.error("circuit %s re-OPENED, probe failed", self._name)
                self._state = CircuitState.OPEN
                self._opened_at = time.monotonic()
                self._half_open_calls_in_flight = 0
                return

            self._consecutive_failures += 1
            if self._consecutive_failures >= self._failure_threshold:
                self._state = CircuitState.OPEN
                self._opened_at = time.monotonic()
                self._logger.error(
                    "circuit %s OPEN after %d consecutive failures, cooling down %.0fs",
                    self._name, self._consecutive_failures, self._cooldown_seconds,
                )
