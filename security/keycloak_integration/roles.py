"""Role taxonomy Keycloak is configured to issue for this platform. This is an allowlist, not an RBAC permission
model — verify_jwt_signature() uses it only to fail closed on an unrecognized/mistyped role."""
from enum import Enum


class Role(str, Enum):
    EMPLOYEE = "employee"
    MANAGER = "manager"
    HOD = "hod"
    HR = "hr"
    EXECUTIVE = "executive"

    @classmethod
    def values(cls) -> set[str]:
        return {member.value for member in cls}
