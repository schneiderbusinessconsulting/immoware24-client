"""Tests for the HTML parsers. All pages here are invented."""

from datetime import datetime

import pytest

from immoware24.parsing import (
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

# Well-known documentation IBANs, not real accounts.
DE_IBAN = "DE89370400440532013000"
NL_IBAN = "NL91ABNA0417164300"
GB_IBAN = "GB82WEST12345698765432"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1.470,00 €", 1470.0),
        ("1.470,00\xa0€", 1470.0),
        ("0,50", 0.5),
        ("12", 12.0),
        ("-35,10", -35.1),
        ("35,10-", -35.1),
        ("-35,10-", 0.0),
        ("−35,10", -35.1),
        ("1.234.567,89", 1234567.89),
        ("", 0.0),
        (None, 0.0),
        ("abc", 0.0),
        ("nan", 0.0),
        ("inf", 0.0),
        ("1,470.00", 0.0),
        ("1_000,5", 0.0),
    ],
)
def test_parse_amount(text, expected):
    assert parse_amount(text) == pytest.approx(expected)


def test_parse_date():
    assert parse_date("31.12.2025") == datetime(2025, 12, 31)
    assert parse_date(" 01.02.2024 ") == datetime(2024, 2, 1)
    assert parse_date("2025-12-31") is None
    assert parse_date("") is None
    assert parse_date(None) is None


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Miete 10/2025", "10/2025"),
        ("Miete in 03/2024 Mustermann", "03/2024"),
        ("Miete Oktober 2025", "10/2025"),
        ("Miete Oktober2025", "10/2025"),
        ("Miete Maerz", "03/?"),
        ("Miete März 2026", "03/2026"),
        ("Mai 2025", "05/2025"),
        ("Dezember Ref 2024001", "12/?"),
        ("Zahlung Mieter Maier", None),
        ("Rechnung per email", None),
        ("Rechnung 13/2025", None),
        ("Kaution", None),
        ("", None),
        (None, None),
    ],
)
def test_extract_month_from_text(text, expected):
    assert extract_month_from_text(text) == expected


ACCOUNT_LIST = """
<table class="bookings">
  <tr><th>Konto</th><th>Name</th><th>Typ</th></tr>
  <tr>
    <td>100001 Konto</td><td>Mustermann, Erika</td><td>aktiv</td>
    <td><a href="/accounting/account/show/o/1/id/4711">öffnen</a></td>
  </tr>
  <tr>
    <td>100002</td><td>Beispiel, Max</td><td>inaktiv</td>
    <td><a href="/accounting/account/show/o/1/id/4712">öffnen</a></td>
  </tr>
  <tr><td>ohne</td><td>Link</td></tr>
</table>
"""


def test_parse_account_list():
    assert parse_account_list(ACCOUNT_LIST) == [
        {"id": 4711, "nr": "100001", "name": "Mustermann, Erika", "type": "aktiv"},
        {"id": 4712, "nr": "100002", "name": "Beispiel, Max", "type": "inaktiv"},
    ]


def test_parse_account_list_empty():
    assert parse_account_list("<html></html>") == []


def _booking_row(number, booking_id, text, soll="", haben="", cells=9):
    columns = [
        f'<td><a href="/booking/show/id/{booking_id}">{number}</a></td>',
        f"<td>{text}</td>",
        "<td>Zahlung</td>",
        "<td>05.10.2025</td>",
        "<td>03.10.2025</td>",
        "<td></td>",
        "<td>100001</td>",
        f"<td>{soll}</td>",
        f"<td>{haben}</td>",
    ]
    return "<tr>" + "".join(columns[:cells]) + "</tr>"


def test_parse_bookings_page():
    html = (
        "<table>"
        + _booking_row("2025-101", 9001, "Miete 10/2025", soll="1.200,00 €")
        + _booking_row("2025-102", 9002, "Zahlung Oktober 2025", haben="1.200,00 €")
        + "<tr><td>Summe</td>" + "<td></td>" * 8 + "</tr>"
        + "</table>"
    )
    bookings = parse_bookings_page(html)

    assert [b["nr"] for b in bookings] == ["2025-101", "2025-102"]
    assert bookings[0]["id"] == 9001
    assert bookings[0]["soll"] == pytest.approx(1200.0)
    assert bookings[0]["haben"] == 0.0
    assert bookings[0]["month_ref"] == "10/2025"
    assert bookings[0]["buchungsdatum_dt"] == datetime(2025, 10, 5)
    assert bookings[0]["wertstellung_dt"] == datetime(2025, 10, 3)
    assert bookings[1]["soll"] == 0.0
    assert bookings[1]["haben"] == pytest.approx(1200.0)


def test_bookings_with_a_missing_column_are_ignored():
    # With only 8 cells the credit column is missing; the amount must not be
    # guessed into the debit column.
    html = "<table>" + _booking_row("2025-101", 9001, "Miete", haben="5,00", cells=8) + "</table>"
    assert parse_bookings_page(html) == []


def test_booking_number_must_match_completely():
    html = "<table>" + _booking_row("2025-12abc", 1, "x", soll="1,00") + "</table>"
    assert parse_bookings_page(html) == []


def test_get_page_count():
    html = '<a href="/list/page/1">1</a><a href="/list/page/7">7</a><a href="/list/page/3">3</a>'
    assert get_page_count(html) == 7
    assert get_page_count("<p>no paging</p>") == 1


EDIT_FORM = """
<form id="Accounting_Form_Booking_AddEdit_1" action="/booking/save/id/9002">
  <input name="b[SF_HEAD][valueDate]" value="03.10.2025">
  <input name="b[SF_HEAD][bookingDate]" value="05.10.2025">
  <input name="b[SF_HEAD][text]" value="Miete Oktober">
  <input name="b[SF_MAINDETAIL][paySumGross]" value="1.200,00">
  <input name="b[SF_OPENITEMS][55][1][oiAmountTotal]" value="1.000,00">
  <input name="b[SF_OPENITEMS][55][1][offsetAmount]" value="1.000,00">
  <input name="b[SF_OPENITEMS][55][1][oiAmountLeft]" value="0,00">
  <input name="b[SF_OPENITEMS][55][1][referenceDate]" value="01.10.2025">
  <input name="b[SF_OPENITEMS][55][2][oiAmountTotal]" value="200,00">
  <input name="b[SF_OPENITEMS][55][2][offsetAmount]" value="0,00">
  <input name="b[SF_OPENITEMS][55][2][oiAmountLeft]" value="200,00">
  <input name="b[SF_OVERPAY][overpay_sumGross]" value="0,00">
  <select name="b[kind]">
    <option value="a">A</option>
    <option value="b" selected>B</option>
  </select>
  <select name="b[first]">
    <option value="x">X</option>
    <option value="y">Y</option>
  </select>
  <textarea name="b[note]">hello</textarea>
  <input type="radio" name="b[choice]" value="1" checked>
  <input type="radio" name="b[choice]" value="2">
  <input type="checkbox" name="b[ticked]" value="yes" checked>
  <input type="checkbox" name="b[unticked]" value="yes">
</form>
"""


def test_parse_edit_form():
    form = parse_edit_form(EDIT_FORM)

    assert form["action"] == "/booking/save/id/9002"
    assert form["value_date"] == "03.10.2025"
    assert form["booking_date"] == "05.10.2025"
    assert form["text"] == "Miete Oktober"
    assert form["pay_sum"] == pytest.approx(1200.0)
    assert form["overpay"] == 0.0
    assert form["all_fields"]["b[kind]"] == "b"
    assert form["all_fields"]["b[note]"] == "hello"

    items = sorted(form["open_items"], key=lambda item: item["pos_id"])
    assert len(items) == 2
    assert items[0] == {
        "soll_id": 55,
        "pos_id": 1,
        "total": pytest.approx(1000.0),
        "offset": pytest.approx(1000.0),
        "left": 0.0,
        "ref_date": "01.10.2025",
        "allocated": True,
    }
    assert items[1]["allocated"] is False
    assert items[1]["left"] == pytest.approx(200.0)


def test_edit_form_submits_only_chosen_radio_and_ticked_boxes():
    fields = parse_edit_form(EDIT_FORM)["all_fields"]

    assert fields["b[choice]"] == "1"
    assert fields["b[ticked]"] == "yes"
    assert "b[unticked]" not in fields
    # A select without a selected option submits its first option.
    assert fields["b[first]"] == "x"


def test_parse_edit_form_without_form():
    assert parse_edit_form("<html><body>nothing</body></html>") is None


def test_iban_validation():
    assert is_valid_iban(DE_IBAN)
    assert is_valid_iban("DE89 3704 0044 0532 0130 00")
    assert is_valid_iban(NL_IBAN)
    assert is_valid_iban(GB_IBAN)
    assert not is_valid_iban("DE00000000000000000000")  # wrong checksum
    assert not is_valid_iban("DE8937040044053201300")  # too short for its checksum
    assert not is_valid_iban("not an iban")


def test_find_iban():
    assert find_iban("Konto DE89 3704 0044 0532 0130 00 bei der Bank") == DE_IBAN
    assert find_iban("kein IBAN hier 123456") is None
    # A trailing capitalised word must not make the IBAN disappear.
    assert find_iban("DE89 3704 0044 0532 0130 00 EUR") == DE_IBAN
    assert find_iban(f"{NL_IBAN} SEPA") == NL_IBAN


def _rules_page(*rows):
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table>{body}</table>"


def test_parse_bank_rules_basic():
    html = _rules_page(
        ["1", "Zahlung Debitor", "100001", "DE89 3704 0044 0532 0130 00"],
        ["2", "Sonstiges", "kein Konto", "x"],
        ["3", "Andere Regel", "100002", "ohne IBAN"],
        ["zu", "kurz"],
    )
    rules = parse_bank_rules(html)

    assert [r["account"] for r in rules] == ["100001", "100002"]
    assert rules[0]["is_debitor"] is True
    assert rules[0]["iban"] == DE_IBAN
    assert rules[1]["is_debitor"] is False
    assert rules[1]["iban"] is None


def test_bank_rule_iban_is_not_glued_to_the_next_cell():
    html = _rules_page(["1", "Regel", DE_IBAN, "100002"])
    rule = parse_bank_rules(html)[0]

    assert rule["iban"] == DE_IBAN
    assert rule["account"] == "100002"


def test_bank_rule_digits_inside_an_iban_are_not_an_account():
    html = _rules_page(["1", "Regel", DE_IBAN, "kein Konto"])
    assert parse_bank_rules(html) == []


def test_bank_rule_accepts_foreign_iban_with_letters():
    html = _rules_page(["1", "Regel", "NL91 ABNA 0417 1643 00", "100003"])
    rule = parse_bank_rules(html)[0]

    assert rule["iban"] == NL_IBAN
    assert rule["account"] == "100003"


def test_bank_rule_ignores_iban_with_bad_checksum():
    html = _rules_page(["1", "Regel", "DE00000000000000000000", "100004"])
    rule = parse_bank_rules(html)[0]

    assert rule["iban"] is None
    assert rule["account"] == "100004"


def test_parse_bank_rules_custom_prefix():
    html = _rules_page(["1", "x", "990001 und 100001", "y"])
    assert parse_bank_rules(html, account_prefix=r"99\d{4}")[0]["account"] == "990001"
