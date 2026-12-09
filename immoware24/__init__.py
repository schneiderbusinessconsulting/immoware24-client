"""Unofficial client tools for Immoware24 property management software."""

from .parsing import (
    extract_month_from_text,
    find_iban,
    get_page_count,
    is_valid_iban,
    parse_account_list,
    parse_amount,
    parse_bank_rules,
    parse_bookings_page,
    parse_date,
    parse_edit_form,
)
from .session import ImmowareSession, LoginError

__all__ = [
    "ImmowareSession",
    "LoginError",
    "extract_month_from_text",
    "find_iban",
    "get_page_count",
    "is_valid_iban",
    "parse_account_list",
    "parse_amount",
    "parse_bank_rules",
    "parse_bookings_page",
    "parse_date",
    "parse_edit_form",
]

__version__ = "0.1.0"
