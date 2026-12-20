"""Helpers for bulk-creating user accounts from employee records."""

import re
import secrets

# No look-alike characters (0/O, 1/l/I). Letters and digits only, so the password survives CSV
# (a leading = + - @ would be neutralised by the export's injection guard) and copy-paste.
_PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
PASSWORD_LENGTH = 14
MAX_USERNAME = 50
MIN_USERNAME = 3
MAX_PER_CALL = 200


def generate_password() -> str:
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(PASSWORD_LENGTH))


def sanitize_username(source: str) -> str:
    """Lowercase; anything outside [a-z0-9._-] becomes '.'; no leading/trailing separators."""
    return re.sub(r"[^a-z0-9._-]+", ".", source.lower()).strip("._-")[:MAX_USERNAME]


def pick_username(email_local_part: str, employee_code: str, taken: set[str]) -> str:
    """A valid, unused username (valid = `app.core.security.valid_username`).

    Starts from the email's local part, falls back to the employee code, and appends a number
    on collision. `taken` holds lowercase usernames and is not modified.
    """
    base = sanitize_username(email_local_part)
    if len(base) < MIN_USERNAME:
        base = sanitize_username(employee_code)
    if len(base) < MIN_USERNAME:
        base = sanitize_username(f"user.{base}")
    candidate, n = base, 1
    while candidate in taken:
        n += 1
        suffix = str(n)
        candidate = base[: MAX_USERNAME - len(suffix)] + suffix
    return candidate
