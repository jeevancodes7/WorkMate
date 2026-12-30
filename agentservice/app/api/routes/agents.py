"""Introspection endpoint — lists the currently registered agents and their
supported intents (useful for the UI's prompt suggestions feature, SRS §2.11.4)."""
from fastapi import APIRouter

router = APIRouter()
