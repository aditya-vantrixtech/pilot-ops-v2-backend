"""Generate docs/API.md (human-readable) and docs/openapi.json from the FastAPI app.

Run from the repo root:  python scripts/gen_api_docs.py
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.main import app  # noqa: E402

SPEC = app.openapi()
SCHEMAS = SPEC["components"]["schemas"]
STD_LIST = {"page", "pageSize", "sort", "search"}

TAGS = [
    ("auth", "Auth"),
    ("meta", "Meta & permission catalog"),
    ("users", "Users"),
    ("roles", "Roles"),
    ("org", "Departments & teams"),
    ("holidays", "Holiday calendar"),
    ("appraisals", "Appraisals (cycles, self-assessment, evaluation, rating)"),
    ("goals", "Goals & KPIs"),
    ("me", "Employee self-service (/me)"),
    ("portal", "Directory & celebrations"),
    ("employees", "Employees"),
    ("documents", "Employee documents"),
    ("assets", "Assets"),
    ("helpdesk", "Helpdesk (tickets)"),
    ("skills", "Skills"),
    ("clients", "Clients"),
    ("jobs", "Jobs"),
    ("candidates", "Candidates"),
    ("interviews", "Interviews"),
    ("offers", "Offers"),
    ("dashboard", "Dashboards"),
    ("analytics", "Analytics (client reports)"),
    ("import-export", "Import & export (CSV)"),
    ("files", "Files"),
]


def friendly(name: str) -> str:
    m = re.fullmatch(r"Page_(.+)_", name)
    if m:
        return f"Page<{friendly(m.group(1))}>"
    if name.endswith("Out"):
        return name[:-3]
    if name.endswith("In"):
        return name[:-2] + "Input"
    return name


def ts(s: dict) -> str:
    if "$ref" in s:
        return friendly(s["$ref"].split("/")[-1])
    for key in ("anyOf", "oneOf"):
        if key in s:
            parts: list[str] = []
            for x in s[key]:
                p = ts(x)
                if p not in parts:
                    parts.append(p)
            return " | ".join(parts)
    if "allOf" in s and len(s["allOf"]) == 1:
        return ts(s["allOf"][0])
    if "enum" in s:
        return " | ".join(json.dumps(v) for v in s["enum"])
    if "const" in s:
        return json.dumps(s["const"])
    t = s.get("type")
    if t == "array":
        inner = ts(s.get("items", {}))
        return f"({inner})[]" if "|" in inner else f"{inner}[]"
    if t == "string":
        return {
            "date": "string /* YYYY-MM-DD */",
            "date-time": "string /* ISO 8601 UTC */",
            "binary": "File",
        }.get(s.get("format"), "string")
    if t in ("integer", "number"):
        return "number"
    if t == "boolean":
        return "boolean"
    if t == "null":
        return "null"
    if t == "object":
        ap = s.get("additionalProperties")
        return f"Record<string, {ts(ap)}>" if isinstance(ap, dict) else "object"
    return "unknown"


def constraints(s: dict) -> str:
    notes = []
    for opt in s.get("anyOf", []) or [s]:
        for k, label in (("minimum", ">="), ("exclusiveMinimum", ">"), ("maximum", "<="), ("minLength", "minLength"), ("pattern", "pattern")):
            if k in opt:
                notes.append(f"{label} {opt[k]}")
    if "default" in s and s["default"] not in (None, [], ""):
        notes.append(f"default {json.dumps(s['default'])}")
    return ", ".join(dict.fromkeys(notes))


def interface(name: str, schema: dict) -> str:
    req = set(schema.get("required", []))
    lines = [f"interface {friendly(name)} {{"]
    for prop, ps in schema.get("properties", {}).items():
        note = constraints(ps)
        lines.append(f"  {prop}{'' if prop in req else '?'}: {ts(ps)};" + (f"  // {note}" if note else ""))
    lines.append("}")
    return "\n".join(lines)


def collapse(text: str | None) -> str:
    return " ".join((text or "").split())


def _is_file(op: dict) -> bool:
    return "download" in op["operationId"] or "export" in op["operationId"]


def response_line(op: dict) -> str:
    out = []
    for code, r in op["responses"].items():
        if not code.startswith("2"):
            continue
        content = r.get("content", {})
        if code == "204":
            out.append("`204` No Content")
        elif "application/json" in content and content["application/json"].get("schema"):
            sch = content["application/json"]["schema"]
            if sch == {}:
                out.append(f"`{code}` file download (binary)" if _is_file(op) else f"`{code}` JSON")
            else:
                out.append(f"`{code}` `{ts(sch)}`")
        elif _is_file(op):
            out.append(f"`{code}` file download (binary)")
        else:
            out.append(f"`{code}` JSON")
    return ", ".join(out)


def body_lines(op: dict) -> list[str]:
    rb = op.get("requestBody")
    if not rb:
        return []
    content = rb["content"]
    if "application/json" in content:
        return [f"- **Body** (JSON): `{ts(content['application/json']['schema'])}`"]
    if "multipart/form-data" in content:
        sch = content["multipart/form-data"]["schema"]
        if "$ref" in sch:
            sch = SCHEMAS[sch["$ref"].split("/")[-1]]
        req = set(sch.get("required", []))
        fields = ", ".join(
            f"`{p}{'' if p in req else '?'}`: {ts(ps)}" for p, ps in sch.get("properties", {}).items()
        )
        return [f"- **Body** (multipart/form-data): {fields}"]
    return []


def query_lines(op: dict) -> list[str]:
    q = [p for p in op.get("parameters", []) if p["in"] == "query"]
    if not q:
        return []
    names = {p["name"] for p in q}
    lines = []
    if STD_LIST <= names:
        lines.append("- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)")
        q = [p for p in q if p["name"] not in STD_LIST]
    for p in q:
        sch = p["schema"]
        note = constraints(sch)
        typ = ts(sch).replace(" | null", "")
        lines.append(
            f"- **Query** `{p['name']}`{'' if p.get('required') else '?'}: {typ}"
            + (f" ({note})" if note else "")
        )
    return lines


def main() -> None:
    by_tag: dict[str, list[tuple[str, str, dict]]] = {}
    for path, ops in SPEC["paths"].items():
        for method, op in ops.items():
            tag = (op.get("tags") or ["meta"])[0]
            by_tag.setdefault(tag, []).append((method.upper(), path.removeprefix("/api/v1"), op))

    total = sum(len(v) for v in by_tag.values())
    unknown = set(by_tag) - {t for t, _ in TAGS}
    assert not unknown, f"add these tags to TAGS: {unknown}"
    out: list[str] = []
    out.append("# Ops Pilot API reference\n")
    out.append(
        "Generated from the running app (`python scripts/gen_api_docs.py`). Source of truth for the contract is the\n"
        "OpenAPI schema: live at `/openapi.json` and `/docs`, and saved as `docs/openapi.json` "
        "(feed it to `openapi-typescript` to generate FE types).\n"
    )
    out.append(f"**{total} endpoints.** Base URL `http://localhost:8000/api/v1` (except `/health`).\n")
    out.append(CONVENTIONS)

    out.append("## Endpoints\n")
    for tag, title in TAGS:
        if tag not in by_tag:
            continue
        out.append(f"### {title}\n")
        for method, path, op in by_tag[tag]:
            out.append(f"#### `{method} {path}`\n")
            desc = collapse(op.get("description"))
            if desc:
                out.append(desc + "\n")
            lines = query_lines(op) + body_lines(op)
            lines.append(f"- **Response**: {response_line(op)}")
            out.append("\n".join(lines) + "\n")

    out.append("## Types\n")
    out.append(
        "`Ref` is `{ id: string; name: string }`. Fields marked `?` are optional (request types: omit to use the "
        "default or leave unchanged). `X | null` means the key is always present but may be null. "
        "`*Patch` types are for PATCH: send only the fields you want to change.\n"
    )
    out.append("```ts")
    skip = re.compile(r"^(Page_.+_|HTTPValidationError|ValidationError|Body_.+)$")
    blocks = [interface(n, s) for n, s in sorted(SCHEMAS.items(), key=lambda kv: friendly(kv[0])) if not skip.match(n)]
    out.append("\n\n".join(blocks))
    out.append("```\n")

    docs = ROOT / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "API.md").write_text("\n".join(out), encoding="utf-8")
    (docs / "openapi.json").write_text(json.dumps(SPEC, indent=2), encoding="utf-8")
    print(f"wrote docs/API.md ({total} endpoints, {len(blocks)} types) and docs/openapi.json")


CONVENTIONS = """## Conventions

- **JSON, camelCase.** Ids are strings. Dates are `YYYY-MM-DD`; datetimes are ISO 8601 UTC (`2026-12-11T10:40:53Z`).
- **Auth:** none yet. `GET /me` returns a fixed user. When JWT is added, requests will carry
  `Authorization: Bearer <token>`.
- **Refs:** responses embed `{ id, name }` next to every foreign key (`departmentId` + `department`).
  Requests send only the `…Id` (and `skillIds`); never send embedded refs or `id`.
- **Lists:** `GET` collections return `{ data: T[], meta: { page, pageSize, total } }` and accept
  `page` (default 1), `pageSize` (default 20, max 200), `sort` (field name, `-field` for descending, e.g.
  `-createdAt`, `joinDate`; default `-createdAt`) and `search` (case-insensitive substring over the resource's
  text fields). Other query params are filters, listed per endpoint.
  Exceptions that return a plain array: nested child lists (emergency contacts, employment history,
  employee/candidate documents, candidate notes), `GET /employees/birthdays`, `GET /jobs/{id}/pipeline`,
  and the dashboard endpoints.
- **Errors:** `{ "error": { "code": string, "message": string, "fields"?: { "<field>": "<message>" } } }`.
  - `404 not_found` unknown id · `422 validation_error` bad body/query, or an unknown referenced id
    (`fields` names the request field, e.g. `departmentId`) · `409 conflict` duplicate unique value, or deleting
    something that is still referenced · `413` upload over 25 MB.
- **Files:** upload with `multipart/form-data`; responses carry `url` (use it as-is, it is served by the API).
- **Deleting:** `DELETE` returns `204`. Employees are soft-deleted (status becomes `inactive`).
- **Server-set fields:** `id`, `createdAt`, `updatedAt`, ticket `status` (starts `Open`), `dueAt`, `slaStatus`,
  offer `status` (starts `Draft`), and all counts (`applicantCount`, `jobCount`, `candidateCount`).
- **CORS:** allowed origins come from the `CORS_ORIGINS` env var (default `http://localhost:3000`).

```ts
type Ref = { id: string; name: string };
type Page<T> = { data: T[]; meta: { page: number; pageSize: number; total: number } };
```
"""

if __name__ == "__main__":
    main()
