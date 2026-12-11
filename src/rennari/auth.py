"""App token helpers shared by the server and the generated projects."""

import hashlib
import hmac
import re
from typing import Optional

APP_TOKEN_HEADER = "X-Rennari-App-Token"

_TOKEN_RE = re.compile(r"[A-Za-z0-9._~-]{32,256}")


def valid_token_format(token: object) -> bool:
    """True for 32-256 characters from A-Za-z0-9._~- (and not CHANGE_ME)."""
    return (
        isinstance(token, str)
        and bool(_TOKEN_RE.fullmatch(token))
        and token != "CHANGE_ME"
    )


def tokens_match(given: object, expected: object) -> bool:
    """Compare two app tokens in constant time."""
    if not valid_token_format(given) or not valid_token_format(expected):
        return False
    a = hashlib.sha256(given.encode("utf-8")).digest()
    b = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(a, b)


def parse_bearer(header: Optional[str]) -> Optional[str]:
    """Return the token of an 'Authorization: Bearer <token>' header."""
    if not header:
        return None
    parts = header.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    return None
