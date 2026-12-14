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
]
BASE_ACTIONS = ["view", "create", "edit", "delete"]
EXPORTABLE = {"employees", "assets", "recruitment"}


def actions_for(module: str) -> list[str]:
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
