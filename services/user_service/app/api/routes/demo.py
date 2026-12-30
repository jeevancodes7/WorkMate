"""GET /demo/people: who the UI can "view as" when there is no login."""
from dataclasses import asdict

from fastapi import APIRouter, HTTPException

from libs import synthetic_org
from security.keycloak_integration import authorization

router = APIRouter()


@router.get("/people")
async def people() -> list[dict]:
    if not authorization.DEMO_MODE:
        raise HTTPException(status_code=404, detail="Not Found")
    return [asdict(p) for p in synthetic_org.demo_people()]
