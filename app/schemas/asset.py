from datetime import date, datetime
from typing import Literal

from app.schemas.common import BaseOut, CamelModel, Ref, partial

AssetStatus = Literal["Assigned", "Available", "In Repair", "Retired"]


class AssetIn(CamelModel):
    name: str
    serial_number: str
    category: str
    brand: str = ""
    model: str = ""
    status: AssetStatus = "Available"
    location: str = ""
    purchase_date: date
    warranty_expiry: date
    assigned_to_id: str | None = None


AssetPatch = partial(AssetIn, "AssetPatch")


class AssetOut(BaseOut):
    name: str
    serial_number: str
    category: str
    brand: str
    model: str
    status: AssetStatus
    assigned_to_id: str | None
    assigned_to: Ref | None
    location: str
    purchase_date: date
    warranty_expiry: date


class AssignIn(CamelModel):
    employee_id: str


class AssetAssignmentOut(CamelModel):
    id: str
    asset_id: str
    employee_id: str
    employee: Ref
    assigned_at: datetime
    returned_at: datetime | None
    assigned_by_id: str
    assigned_by: Ref
