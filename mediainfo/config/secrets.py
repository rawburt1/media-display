"""Which config fields hold secrets, going by their names.

Shared by the config form (which masks them) and /health (which leaves them
out). Deliberately cautious: a harmless field such as `adb_key_path` counts
as secret too.
"""

from __future__ import annotations

_SECRET_HINTS = ("password", "token", "secret", "api_key", "key", "credentials", "pin")


def is_secret_field(name: str) -> bool:
    lname = name.lower()
    return any(hint in lname for hint in _SECRET_HINTS)
