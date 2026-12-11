from app.schemas.common import CamelModel


class RowError(CamelModel):
    row: int  # spreadsheet row number: the header is row 1, the first data row is row 2
    field: str | None = None  # CSV column header, when the problem is in one column
    message: str


class ImportReport(CamelModel):
    dry_run: bool
    total: int  # data rows read
    valid: int  # rows with no problems
    created: int  # 0 for a dry run, and 0 whenever any row has an error (all-or-nothing)
    errors: list[RowError]
