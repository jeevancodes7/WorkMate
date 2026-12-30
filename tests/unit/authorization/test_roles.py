from security.keycloak_integration.roles import Role


def test_role_values_match_expected_taxonomy():
    """Lowercase Keycloak realm-role vocabulary -- CEO/Chairman collapsed into EXECUTIVE, agreed with whoever
    owns Keycloak since realm roles were already live/driving the real frontend before this backend asked for a
    separate role."""
    assert Role.values() == {"employee", "manager", "hod", "hr", "executive"}


def test_role_enum_members_are_string_valued():
    assert Role.EMPLOYEE == "employee"
    assert Role.HOD.value == "hod"
