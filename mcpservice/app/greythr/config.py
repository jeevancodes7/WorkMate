"""greytHR endpoint paths and query settings. The paths are now answered by the
synthetic database (client.py), not over the network. Add new paths here
rather than building them inline."""
DEFAULT_PAGE_SIZE = 200

# Employee endpoints (verified live this session -- see the approved plan for the full verification trail).
EMPLOYEES_PATH = "/employee/v2/employees"
EMPLOYEE_CATEGORIES_PATH = "/employee/v2/employees/{employee_id}/categories"
EMPLOYEE_ORG_TREE_PATH = "/employee/v2/employees/{employee_id}/org-tree"
BULK_CATEGORIES_PATH = "/employee/v2/employees/categories"
BULK_ORG_TREE_PATH = "/employee/v2/employees/org-tree"

# Exact-identifier lookup, distinct from EMPLOYEES_PATH's list/roster endpoint -- per user-supplied GreytHR V2
# API documentation.
EMPLOYEES_LOOKUP_PATH = "/employee/v2/employees/lookup"

# Self-only fields (verified live): not on the Highly Confidential list, but PF/ESI/UAN, visa, and family-member
# details are only ever exposed for the caller's OWN record.
EMPLOYEE_PF_PATH = "/employee/v2/employees/{employee_id}/pf"
EMPLOYEE_VISA_PATH = "/employee/v2/employees/{employee_id}/visa"
EMPLOYEE_FAMILY_PATH = "/employee/v2/employees/{employee_id}/families"

# Leave/Attendance endpoints (verified live this session; `{employee_id}` is GreytHR's numeric employeeId, same
# rule as above -- resolved via the roster, see leave_query.py/attendance_query.py's `_resolve_gid`).
LEAVE_BALANCE_PATH = "/leave/v2/employee/{employee_id}/years/{year}/balance"
LEAVE_TRANSACTIONS_PATH = "/leave/v2/employee/{employee_id}/transactions"
ATTENDANCE_MUSTER_PATH = "/attendance/v2/employee/{employee_id}/muster"

# "All employees" bulk variants -- same resource family as the per-employee paths above, just without the
# {employee_id} path segment.
LEAVE_BALANCE_ALL_PATH = "/leave/v2/employee/years/{year}/balance"
LEAVE_TRANSACTIONS_ALL_PATH = "/leave/v2/employee/transactions"
ATTENDANCE_MUSTER_ALL_PATH = "/attendance/v2/employee/muster"

# CONFIRMED LIVE 2026-10-01. Backs get_attendance_summary.
ATTENDANCE_INSIGHTS_PATH = "/attendance/v2/employee/{employee_id}/insights"
