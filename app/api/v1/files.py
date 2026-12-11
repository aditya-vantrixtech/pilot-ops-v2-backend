from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.api.deps import CurrentUserDep
from app.core.errors import not_found
from app.storage.local import path_for

router = APIRouter(tags=["files"])


@router.get("/files/{stored_name}")
async def download_file(stored_name: str, _u: CurrentUserDep):
    p = path_for(stored_name)
    if p is None:
        raise not_found("File")
    return FileResponse(p)
