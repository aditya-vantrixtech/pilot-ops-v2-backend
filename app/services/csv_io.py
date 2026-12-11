"""CSV helpers shared by import and export."""

import csv
import io

from fastapi import UploadFile
from fastapi.responses import Response

from app.core.errors import AppError

MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
MAX_EXPORT_ROWS = 50_000
_FORMULA_PREFIX = ("=", "+", "-", "@", "\t", "\r")


def cell(value) -> str:
    """Render a value for CSV. Neutralises spreadsheet formulas (CSV injection) with a leading '."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple, set)):
        value = "; ".join(str(v) for v in value)
    if hasattr(value, "isoformat"):
        value = value.isoformat()
    text = str(value)
    return "'" + text if text.startswith(_FORMULA_PREFIX) else text


def unescape(text: str) -> str:
    """Inverse of cell()'s formula guard, so an exported file can be re-imported."""
    text = text.strip()
    if len(text) > 1 and text[0] == "'" and text[1] in "=+-@":
        return text[1:]
    return text


def csv_response(headers: list[str], rows: list[list], filename: str) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    for r in rows:
        w.writerow([cell(v) for v in r])
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),  # BOM so Excel reads UTF-8 correctly
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def norm(header: str) -> str:
    return " ".join(header.strip().lower().split())


def split_list(text: str | None) -> list[str]:
    return [p.strip() for p in (text or "").split(";") if p.strip()]


async def read_csv(file: UploadFile, required: list[str]) -> list[tuple[int, dict[str, str]]]:
    """Parse an uploaded CSV into [(row_number, {normalised header: value})].

    Row numbers match a spreadsheet (header = 1). Blank lines are skipped. Delimiter is detected
    from the header line (`,` `;` or tab). Unknown columns are ignored.
    """
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise AppError(413, f"File too large (max {MAX_IMPORT_BYTES // (1024 * 1024)} MB)", code="file_too_large")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AppError(422, "File must be a UTF-8 encoded CSV", fields={"file": "not valid UTF-8"}) from None
    first = text.split("\n", 1)[0]
    delimiter = max([",", ";", "\t"], key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    header = next(reader, None)
    if not header or not any(h.strip() for h in header):
        raise AppError(422, "The file is empty", fields={"file": "no header row"})
    cols = [norm(h) for h in header]
    missing = [r for r in required if norm(r) not in cols]
    if missing:
        raise AppError(
            422, "Missing required columns", fields={"file": "missing columns: " + ", ".join(missing)}
        )
    rows: list[tuple[int, dict[str, str]]] = []
    try:
        for n, values in enumerate(reader, start=2):
            if not any(v.strip() for v in values):
                continue
            if len(rows) >= MAX_IMPORT_ROWS:
                raise AppError(422, f"Too many rows (max {MAX_IMPORT_ROWS})", fields={"file": "too many rows"})
            rows.append((n, {c: unescape(v) for c, v in zip(cols, values, strict=False) if c}))
    except csv.Error as exc:
        raise AppError(422, f"Malformed CSV: {exc}", fields={"file": "malformed CSV"}) from None
    return rows
