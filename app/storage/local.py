import os
import re
import uuid
from pathlib import Path

from fastapi import UploadFile

from app.core.config import get_settings

_NAME_RE = re.compile(r"^[a-f0-9]{32}(\.[A-Za-z0-9]{1,10})?$")
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


def _root() -> Path:
    root = Path(get_settings().upload_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root


async def save_upload(file: UploadFile) -> tuple[str, int]:
    """Persist an upload under a random name. Returns (stored_name, size_bytes)."""
    ext = os.path.splitext(file.filename or "")[1][:11]
    if ext and not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", ext):
        ext = ""
    stored = f"{uuid.uuid4().hex}{ext}"
    size = 0
    with open(_root() / stored, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                out.close()
                (_root() / stored).unlink(missing_ok=True)
                from app.core.errors import AppError

                raise AppError(413, "File too large (max 25 MB)", code="file_too_large")
            out.write(chunk)
    return stored, size


def path_for(stored_name: str) -> Path | None:
    """Resolve a stored name to a path; None if the name is malformed or the file is missing."""
    if not _NAME_RE.fullmatch(stored_name):
        return None
    p = _root() / stored_name
    return p if p.is_file() else None


def delete_file(stored_name: str) -> None:
    p = path_for(stored_name)
    if p:
        p.unlink(missing_ok=True)
