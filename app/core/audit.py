"""Security audit trail: one structured log line per event on the `audit` logger.

Never pass passwords, hashes or tokens in `fields`.
"""

import logging

_log = logging.getLogger("audit")


def audit(event: str, *, actor: str | None = None, **fields: object) -> None:
    parts = [f"event={event}", f"actor={actor or '-'}"]
    parts += [f"{k}={v}" for k, v in fields.items() if v is not None]
    _log.info(" ".join(parts))


def audit_warning(event: str, *, actor: str | None = None, **fields: object) -> None:
    parts = [f"event={event}", f"actor={actor or '-'}"]
    parts += [f"{k}={v}" for k, v in fields.items() if v is not None]
    _log.warning(" ".join(parts))
