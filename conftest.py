"""Anchors pytest's rootdir at the repo root so `agentservice.app...`,
`services.user_service.app...`, `services.leave_service...`,
`services.attendance_service...`, `security.keycloak_integration...`, and
`mcpservice.app...` imports resolve deterministically regardless of
invocation style or cwd."""
