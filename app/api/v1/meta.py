from fastapi import APIRouter

from app.api.deps import CurrentUserDep
from app.schemas.common import CurrentUser

router = APIRouter(tags=["meta"])


@router.get("/me", response_model=CurrentUser)
async def me(user: CurrentUserDep):
    return user
