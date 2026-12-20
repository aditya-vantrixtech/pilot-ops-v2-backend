"""Permission catalog. Keys are "<module>:<action>"."""

MODULES: list[str] = [
    "employees",
    "assets",
    "documents",
    "recruitment",
    "helpdesk",
    "organization",
    "analytics",
    "users",
    "roles",
    "holidays",
    "appraisals",
]
BASE_ACTIONS = ["view", "create", "edit", "delete"]
EXPORTABLE = {"employees", "assets", "recruitment"}
# Modules with their own action set. `holidays` has no `view`: reading the calendar is open to any
# authenticated user (employees look at it), only writes are gated. Its write action is `update`
# (not `edit`), and its routes declare `require_permission(...)` themselves because
# METHOD_ACTION maps PATCH to `edit`.
CUSTOM_ACTIONS: dict[str, list[str]] = {"holidays": ["create", "update", "delete"]}


def actions_for(module: str) -> list[str]:
    if module in CUSTOM_ACTIONS:
        return CUSTOM_ACTIONS[module]
    return BASE_ACTIONS + (["export"] if module in EXPORTABLE else [])


CATALOG: dict[str, list[str]] = {
    m: [f"{m}:{a}" for a in actions_for(m)] for m in MODULES
}
ALL_PERMISSIONS: list[str] = [p for perms in CATALOG.values() for p in perms]
ALL_PERMISSION_SET: frozenset[str] = frozenset(ALL_PERMISSIONS)

METHOD_ACTION = {
    "GET": "view",
    "HEAD": "view",
    "OPTIONS": "view",
    "POST": "create",
    "PUT": "edit",
    "PATCH": "edit",
    "DELETE": "delete",
}

SUPER_ADMIN_ROLE_ID = "role_super_admin"
SUPER_ADMIN_ROLE_NAME = "Super Admin"

# Seeded system role for ordinary employees. It holds no permission keys: self-service routes
# (`/me/...`) check ownership, not permissions.
EMPLOYEE_ROLE_ID = "role_employee"
EMPLOYEE_ROLE_NAME = "Employee"
# used when an admin already created a role called "Employee" (role names are unique)
EMPLOYEE_ROLE_FALLBACK_NAME = "Employee (self-service)"
