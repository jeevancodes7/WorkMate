"""Shared circuit breaker for the LLM gateway dependency -- ONE instance, imported by all three of
agents/{employee,leave,attendance}/graph.py's `_call_llm`."""
import os

from libs.resilience.circuit_breaker import CircuitBreaker

LLM_CIRCUIT_FAILURE_THRESHOLD = int(os.getenv("LLM_CIRCUIT_FAILURE_THRESHOLD", "5"))
LLM_CIRCUIT_COOLDOWN_SECONDS = float(os.getenv("LLM_CIRCUIT_COOLDOWN_SECONDS", "20.0"))

llm_circuit_breaker = CircuitBreaker(
    name="llm_gateway",
    failure_threshold=LLM_CIRCUIT_FAILURE_THRESHOLD,
    cooldown_seconds=LLM_CIRCUIT_COOLDOWN_SECONDS,
)
