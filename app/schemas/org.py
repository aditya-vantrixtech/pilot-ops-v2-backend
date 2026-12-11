from app.schemas.common import BaseOut, CamelModel, Ref


class DepartmentIn(CamelModel):
    name: str
    head_id: str | None = None


class DepartmentOut(BaseOut):
    name: str
    head_id: str | None
    head: Ref | None


class TeamIn(CamelModel):
    name: str
    department_id: str
    lead_id: str | None = None


class TeamOut(BaseOut):
    name: str
    department_id: str
    department: Ref
    lead_id: str | None
    lead: Ref | None
