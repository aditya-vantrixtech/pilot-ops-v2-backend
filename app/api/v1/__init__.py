from fastapi import APIRouter, Depends

from app.api.deps import require_module
from app.api.v1 import (
    analytics,
    appraisal_cycles,
    appraisals,
    assets,
    auth,
    candidates,
    clients,
    dashboard,
    data_transfer,
    directory,
    documents,
    employees,
    files,
    goals,
    holidays,
    interviews,
    jobs,
    me,
    meta,
    offers,
    org,
    roles,
    skills,
    tickets,
    users,
)

api_router = APIRouter()


def _guard(module: str, *more: str):
    """Authenticate + map HTTP method to `<module>:<action>` for a whole router."""
    return [Depends(require_module(module, *more))]


# public / self-service
api_router.include_router(auth.router)
api_router.include_router(meta.router)
# Users & Access (each route declares its own users:* / roles:* permission)
api_router.include_router(roles.router)
api_router.include_router(users.router)
# before the resource routers: /employees/export must win over /employees/{employeeId}
# (data_transfer declares export/import permissions per route)
api_router.include_router(data_transfer.router)
# Holiday calendar: GET open to any authenticated user, writes declare holidays:create|update|delete
api_router.include_router(holidays.router)
# Appraisals: cycles are HR-only (per-route appraisals:*); goals are scoped self / manager / HR
api_router.include_router(appraisal_cycles.router)
api_router.include_router(appraisals.router)
# Employee self-service (`/me/...`): no module permission, every query is scoped to the caller's employee
api_router.include_router(me.router)
api_router.include_router(directory.router)  # directory + celebrations: any logged-in user
api_router.include_router(goals.router)
api_router.include_router(org.router, dependencies=_guard("organization"))
api_router.include_router(employees.router, dependencies=_guard("employees"))
api_router.include_router(documents.router, dependencies=_guard("documents"))
api_router.include_router(files.router, dependencies=_guard("documents", "recruitment", "helpdesk"))
api_router.include_router(assets.router, dependencies=_guard("assets"))
api_router.include_router(tickets.router, dependencies=_guard("helpdesk"))
api_router.include_router(skills.router, dependencies=_guard("employees", "recruitment"))
api_router.include_router(clients.router, dependencies=_guard("recruitment"))
api_router.include_router(jobs.router, dependencies=_guard("recruitment"))
api_router.include_router(candidates.router, dependencies=_guard("recruitment"))
api_router.include_router(interviews.router, dependencies=_guard("recruitment"))
api_router.include_router(offers.router, dependencies=_guard("recruitment"))
api_router.include_router(dashboard.router, dependencies=_guard("analytics"))
api_router.include_router(analytics.router, dependencies=_guard("analytics"))
