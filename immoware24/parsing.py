"""Parsers that turn Immoware24 HTML pages into plain Python data.

All functions are pure: HTML string in, dicts and lists out. They never touch
the network, which keeps them easy to test with small synthetic pages.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime
from typing import Optional

from bs4 import BeautifulSoup

_MONTH_NAMES = {
    "januar": "01",
    "februar": "02",
    "maerz": "03",
    "märz": "03",
    "april": "04",
    "mai": "05",
    "juni": "06",
    "juli": "07",
    "august": "08",
    "september": "09",
    "oktober": "10",
    "november": "11",
    "dezember": "12",
}


# -- scalar helpers ----------------------------------------------------------


_GERMAN_AMOUNT = re.compile(r"^-?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?$")


def parse_amount(text: Optional[str]) -> float:
    """Parse a German amount such as ``'1.470,00 €'`` into ``1470.0``.

    Understands a leading or trailing minus (``'-35,10'``, ``'35,10-'``).
    Returns ``0.0`` for empty input and for anything that is not written in
    German number format, for example ``'1,470.00'`` or ``'nan'``.
    """
    if not text:
        return 0.0
    cleaned = text.replace("€", "").replace("\xa0", "").replace(" ", "").strip()
    cleaned = cleaned.replace("−", "-")  # typographic minus
    negative = cleaned.endswith("-")
    if negative:
        cleaned = cleaned[:-1]
        if cleaned.startswith("-"):  # minus on both sides is ambiguous
            return 0.0
    if not _GERMAN_AMOUNT.match(cleaned):
        return 0.0
    value = float(cleaned.replace(".", "").replace(",", "."))
    return -value if negative else value


def parse_date(text: Optional[str]) -> Optional[datetime]:
    """Parse ``DD.MM.YYYY``. Returns ``None`` if the text is not a date."""
    if not text or not text.strip():
        return None
    try:
        return datetime.strptime(text.strip(), "%d.%m.%Y")
    except ValueError:
        return None


def extract_month_from_text(text: Optional[str]) -> Optional[str]:
    """Find the month a booking refers to in its free text.

    Understands ``'Miete 10/2025'`` and month names (``'Miete Oktober 2025'``).
    Returns ``'MM/YYYY'``, ``'MM/?'`` when only a month name is present, or
    ``None``.
    """
    if not text:
        return None

    numeric = re.search(r"(?<!\d)(0[1-9]|1[0-2])/(20\d{2})(?!\d)", text)
    if numeric:
        return f"{numeric.group(1)}/{numeric.group(2)}"

    lowered = text.lower()
    for name, number in _MONTH_NAMES.items():
        # Whole words only: "Maier" and "email" must not read as May.
        if re.search(rf"(?<![a-zäöüß]){name}(?![a-zäöüß])", lowered):
            year = re.search(r"(?<!\d)20\d{2}(?!\d)", text)
            return f"{number}/{year.group(0)}" if year else f"{number}/?"

    return None


# -- account lists -----------------------------------------------------------


def parse_account_list(html: str) -> list[dict]:
    """Parse an account list page into ``{'id', 'nr', 'name', 'type'}`` rows."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", class_="bookings") or soup

    accounts = []
    for row in table.find_all("tr"):
        cells = row.find_all("td")
        if len(cells) < 2:
            continue

        account_id = None
        for link in row.find_all("a"):
            href = link.get("href", "")
            match = re.search(r"/id/(\d+)", href)
            if match and "/account/" in href:
                account_id = int(match.group(1))
                break
        if account_id is None:
            continue

        first = cells[0].get_text(strip=True)
        number = re.match(r"(\d{6})", first)
        accounts.append(
            {
                "id": account_id,
                "nr": number.group(1) if number else first[:10],
                "name": cells[1].get_text(strip=True),
                "type": cells[2].get_text(strip=True) if len(cells) > 2 else "",
            }
        )
    return accounts


def get_page_count(html: str) -> int:
    """Highest page number found in the pagination links (at least 1)."""
    soup = BeautifulSoup(html, "html.parser")
    highest = 1
    for link in soup.find_all("a", href=re.compile(r"/page/\d+")):
        match = re.search(r"/page/(\d+)", link.get("href", ""))
        if match:
            highest = max(highest, int(match.group(1)))
    return highest


# -- bookings ----------------------------------------------------------------


def parse_bookings_page(html: str) -> list[dict]:
    """Parse the booking table of an account page.

    Rows whose first cell is not a booking number like ``2026-123`` are
    ignored. Amounts are floats, dates are kept as text and as ``datetime``.
    """
    soup = BeautifulSoup(html, "html.parser")
    bookings = []

    for row in soup.find_all("tr"):
        cells = row.find_all("td")
        # Both the debit and the credit column are required, otherwise the
        # amount could land in the wrong one.
        if len(cells) < 9:
            continue

        texts = [cell.get_text(strip=True) for cell in cells]
        link = cells[0].find("a")
        number = link.get_text(strip=True) if link else texts[0]
        if not re.fullmatch(r"20\d{2}-\d+", number):
            continue

        booking_id = None
        if link:
            match = re.search(r"/id/(\d+)", link.get("href", ""))
            if match:
                booking_id = int(match.group(1))

        booking = {
            "nr": number,
            "id": booking_id,
            "text": texts[1],
            "typ": texts[2],
            "buchungsdatum": texts[3],
            "wertstellung": texts[4],
            "abgrenzung": texts[5],
            "gegenkonto": texts[6],
            "soll": parse_amount(texts[7]),
            "haben": parse_amount(texts[8]),
        }
        booking["month_ref"] = extract_month_from_text(booking["text"])
        booking["buchungsdatum_dt"] = parse_date(booking["buchungsdatum"])
        booking["wertstellung_dt"] = parse_date(booking["wertstellung"])
        bookings.append(booking)

    return bookings


# -- booking edit form -------------------------------------------------------

_OPEN_ITEM = re.compile(
    r"\[SF_OPENITEMS\]\[(\d+)\]\[(\d+)\]"
    r"\[(oiAmountTotal|offsetAmount|oiAmountLeft|referenceDate)\]"
)


def parse_edit_form(html: str) -> Optional[dict]:
    """Parse a booking edit form, including how a payment is allocated.

    Returns ``None`` when the page holds no booking form. Otherwise a dict with
    the form action, dates, text, payment sum, every raw field and the list of
    open items (one per charge position) with ``total``, ``offset``, ``left``
    and ``allocated``.
    """
    soup = BeautifulSoup(html, "html.parser")
    form = soup.find("form", id=re.compile(r"Accounting_Form_Booking_AddEdit"))
    if form is None:
        return None

    result = {
        "action": form.get("action", ""),
        "value_date": None,
        "booking_date": None,
        "text": None,
        "pay_sum": None,
        "open_items": [],
        "overpay": None,
        "all_fields": {},
    }

    for field in form.find_all(["input", "select", "textarea"]):
        name = field.get("name", "")
        if not name:
            continue

        value = field.get("value", "")
        if field.name == "input" and (field.get("type") or "").lower() in ("checkbox", "radio"):
            # Only ticked boxes and the chosen radio button are submitted.
            if not field.has_attr("checked"):
                continue
            value = field.get("value", "on")
        elif field.name == "select":
            option = field.find("option", selected=True) or field.find("option")
            value = option.get("value", option.get_text(strip=True)) if option else ""
        elif field.name == "textarea":
            value = field.get_text()

        result["all_fields"][name] = value

        if "[SF_HEAD][valueDate]" in name:
            result["value_date"] = value
        elif "[SF_HEAD][bookingDate]" in name:
            result["booking_date"] = value
        elif "[SF_HEAD][text]" in name:
            result["text"] = value
        elif "[SF_MAINDETAIL][paySumGross]" in name:
            result["pay_sum"] = parse_amount(value)
        elif "[SF_OVERPAY][overpay_sumGross]" in name:
            result["overpay"] = parse_amount(value)

    grouped: dict = defaultdict(lambda: defaultdict(dict))
    for name, value in result["all_fields"].items():
        match = _OPEN_ITEM.search(name)
        if match:
            charge_id, position_id, key = match.groups()
            grouped[charge_id][position_id][key] = value

    for charge_id, positions in grouped.items():
        for position_id, fields in positions.items():
            offset = parse_amount(fields.get("offsetAmount", "0"))
            result["open_items"].append(
                {
                    "soll_id": int(charge_id),
                    "pos_id": int(position_id),
                    "total": parse_amount(fields.get("oiAmountTotal", "0")),
                    "offset": offset,
                    "left": parse_amount(fields.get("oiAmountLeft", "0")),
                    "ref_date": fields.get("referenceDate", ""),
                    "allocated": offset > 0,
                }
            )

    return result


# -- bank rules --------------------------------------------------------------

_IBAN_CANDIDATE = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b")


def is_valid_iban(iban: str) -> bool:
    """Check length and the ISO 13616 mod 97 checksum of an IBAN."""
    compact = re.sub(r"\s", "", iban).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact):
        return False
    rearranged = compact[4:] + compact[:4]
    digits = "".join(str(int(char, 36)) for char in rearranged)
    return int(digits) % 97 == 1


def find_iban(text: str) -> Optional[str]:
    """Return the first valid IBAN in ``text`` without spaces, or ``None``."""
    for match in _IBAN_CANDIDATE.finditer(text):
        compact = re.sub(r"\s", "", match.group(0))
        # A trailing word such as "EUR" may have been swallowed: try shorter ones.
        for length in range(min(len(compact), 34), 14, -1):
            if is_valid_iban(compact[:length]):
                return compact[:length]
    return None


def parse_bank_rules(html: str, account_prefix: str = r"\d{6}") -> list[dict]:
    """Parse the bank rule list.

    Each cell is searched on its own, so an IBAN in one cell is never glued to
    an account number in the next one. Only IBANs with a valid checksum count.

    Args:
        html: The rule list page.
        account_prefix: Regex that matches the tenant account numbers of your
            chart of accounts (default: any six digits).
    """
    soup = BeautifulSoup(html, "html.parser")
    account_pattern = re.compile(rf"(?<!\d)({account_prefix})(?!\d)")
    rules = []

    for row in soup.find_all("tr"):
        cells = row.find_all("td")
        if len(cells) < 4:
            continue

        texts = [cell.get_text(strip=True) for cell in cells]
        iban = None
        remaining = []
        for text in texts:
            found = find_iban(text)
            if found:
                iban = iban or found
            else:
                remaining.append(text)

        account = account_pattern.search(" ".join(remaining))
        if not account:
            continue

        raw = " ".join(texts)
        rules.append(
            {
                "account": account.group(1),
                "iban": iban,
                "is_debitor": "Zahlung Debitor" in raw,
                "raw_text": raw[:200],
            }
        )
    return rules
