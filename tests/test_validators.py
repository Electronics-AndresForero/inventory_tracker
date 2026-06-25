"""Unit tests for email-prefix normalisation."""

from __future__ import annotations

import pytest

from validators import PrefixError, normalize_email_prefix

DOMAIN = "@marymount.edu.co"


@pytest.mark.parametrize(
    "raw, expected_prefix",
    [
        ("jane.doe", "jane.doe"),
        ("  Jane.Doe  ", "jane.doe"),           # trimmed + lower-cased
        ("JANE.DOE@MARYMOUNT.EDU.CO", "jane.doe"),  # whole address, any case
        ("john_smith-2", "john_smith-2"),       # underscores / hyphens / digits
    ],
)
def test_valid_prefixes(raw: str, expected_prefix: str) -> None:
    email, prefix = normalize_email_prefix(raw, DOMAIN)
    assert prefix == expected_prefix
    assert email == f"{expected_prefix}{DOMAIN}"


@pytest.mark.parametrize("raw", ["", "   ", "@marymount.edu.co"])
def test_empty_prefix_rejected(raw: str) -> None:
    with pytest.raises(PrefixError):
        normalize_email_prefix(raw, DOMAIN)


@pytest.mark.parametrize("raw", ["jane doe", "jane;drop", "señor", "a/b"])
def test_illegal_characters_rejected(raw: str) -> None:
    with pytest.raises(PrefixError):
        normalize_email_prefix(raw, DOMAIN)


def test_default_domain_from_config() -> None:
    email, _ = normalize_email_prefix("jane.doe")
    assert email.endswith("@marymount.edu.co")
