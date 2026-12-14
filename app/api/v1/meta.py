from fastapi import APIRouter, Depends

from app.api.deps import AuthenticatedUserDep, require_permission
from app.schemas.common import CurrentUser
from app.schemas.user import PermissionGroup, catalog_groups

router = APIRouter(tags=["meta"])


@router.get("/me", response_model=CurrentUser)
async def me(user: AuthenticatedUserDep):
    """Allowed while a password change is pending (so the UI can read `mustChangePassword`)."""
    return user


@router.get(
    "/permissions",
    response_model=list[PermissionGroup],
    dependencies=[Depends(require_permission("roles:view"))],
)
async def permission_catalog():
    """Permission catalog grouped by module, for the role matrix."""
    return catalog_groups()
