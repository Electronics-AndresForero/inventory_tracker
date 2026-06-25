"""Pure input-validation helpers.

Kept free of heavy dependencies (no OpenCV / Gmail imports) so it can be reused
by the CLI prompt, the Tkinter GUI prompt, and the test suite alike.
"""

from __future__ import annotations

import re
from typing import Tuple

import config

# A school email prefix: letters, digits, dots, hyphens, underscores.
_PREFIX_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class PrefixError(ValueError):
    """Raised when a typed email prefix is empty or malformed."""


def normalize_email_prefix(
    raw: str, domain: str = config.EMAIL_DOMAIN
) -> Tuple[str, str]:
    """Validate a typed prefix and return ``(full_email, prefix)``.

    Lower-cases and trims the input, tolerates a student typing their whole
    address (the domain is stripped back off), and enforces a safe charset.

    Raises
    ------
    PrefixError
        If the prefix is empty or contains illegal characters.
    """
    prefix = raw.strip().lower()

    # Be forgiving if a student types their whole address.
    if prefix.endswith(domain.lower()):
        prefix = prefix[: -len(domain)]

    if not prefix:
        raise PrefixError("Email prefix cannot be empty.")
    if not _PREFIX_RE.match(prefix):
        raise PrefixError("Prefix may only contain letters, numbers, and . _ -")

    return f"{prefix}{domain}", prefix
