"""Liveness/readiness endpoint for the gateway container."""
from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
async def health():
    return {"status": "ok", "service": "gatewayservice"}
