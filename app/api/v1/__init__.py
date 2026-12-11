from fastapi import APIRouter

from app.api.v1 import (
    assets,
    candidates,
    clients,
    dashboard,
    data_transfer,
    documents,
    employees,
    files,
    interviews,
    jobs,
    meta,
    offers,
    org,
    skills,
    tickets,
)

api_router = APIRouter()
api_router.include_router(meta.router)
# before the resource routers: /employees/export must win over /employees/{employeeId}
api_router.include_router(data_transfer.router)
api_router.include_router(org.router)
api_router.include_router(employees.router)
api_router.include_router(documents.router)
api_router.include_router(files.router)
api_router.include_router(assets.router)
api_router.include_router(tickets.router)
api_router.include_router(skills.router)
api_router.include_router(clients.router)
api_router.include_router(jobs.router)
api_router.include_router(candidates.router)
api_router.include_router(interviews.router)
api_router.include_router(offers.router)
api_router.include_router(dashboard.router)
