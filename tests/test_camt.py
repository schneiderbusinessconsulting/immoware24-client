"""Tests for the CAMT.053 converter. All records here are invented."""

import json
from xml.etree import ElementTree as ET

import pytest

from immoware24 import camt

NS = {"c": camt.NS}
OWN_IBAN = "DE02120300000000202051"  # documentation IBAN
OTHER_IBAN = "DE89370400440532013000"  # documentation IBAN
THIRD_IBAN = "NL91ABNA0417164300"  # documentation IBAN


def _row(txn_id, **overrides):
    row = {
        "Id": txn_id,
        "OwnrAcctIBAN": OWN_IBAN,
        "OwnrAcctBIC": "TESTDEFFXXX",
        "Amt": "900.00",
        "AmtCcy": "EUR",
        "CdtDbtInd": "CRDT",
        "BookgSts": "BOOK",
        "BookgDt": "2025-03-04",
        "ValDt": "2025-03-03",
        "RmtdNm": "Erika Mustermann",
        "RmtdAcctIBAN": OTHER_IBAN,
        "RmtdAcctBIC": "TESTDE33XXX",
        "RmtInf": "Miete 03/2025",
        "BookgTxt": "Dauerauftrag",
        "GVC": "166",
        "EndToEndId": "E2E-1",
        "BankRef": "REF-1",
    }
    row.update(overrides)
    return row


def _parse(rows):
    document = camt.build_camt(OWN_IBAN, rows, "2025-01-01", "2025-12-31")
    return ET.fromstring(camt.pretty_xml(document).encode("utf-8"))


def _tags(element):
    return [child.tag.split("}")[1] for child in element]


# -- building ---------------------------------------------------------------


def test_incoming_entry_has_debtor():
    root = _parse([_row("1")])

    amount = root.find(".//c:Ntry/c:Amt", NS)
    assert amount.text == "900.00"
    assert amount.get("Ccy") == "EUR"
    assert root.find(".//c:Acct/c:Id/c:IBAN", NS).text == OWN_IBAN
    assert root.find(".//c:RltdPties/c:Dbtr/c:Nm", NS).text == "Erika Mustermann"
    assert root.find(".//c:RltdPties/c:DbtrAcct/c:Id/c:IBAN", NS).text == OTHER_IBAN
    assert root.find(".//c:RltdPties/c:Cdtr", NS) is None
    assert root.find(".//c:RmtInf/c:Ustrd", NS).text == "Miete 03/2025"
    assert root.find(".//c:BkTxCd/c:Prtry/c:Issr", NS).text == "GVC166"


def test_outgoing_entry_has_creditor():
    root = _parse([_row("1", CdtDbtInd="DBIT")])

    assert root.find(".//c:RltdPties/c:Cdtr/c:Nm", NS).text == "Erika Mustermann"
    assert root.find(".//c:RltdPties/c:CdtrAcct/c:Id/c:IBAN", NS).text == OTHER_IBAN
    assert root.find(".//c:RltdPties/c:Dbtr", NS) is None
    assert root.find(".//c:RltdAgts/c:CdtrAgt", NS) is not None


def test_element_order_follows_the_schema():
    root = _parse([_row("1")])
    entry = root.find(".//c:Ntry", NS)

    assert _tags(entry) == [
        "Amt", "CdtDbtInd", "Sts", "BookgDt", "ValDt", "BkTxCd", "NtryDtls", "AddtlNtryInf",
    ]
    assert _tags(root.find(".//c:Refs", NS)) == ["AcctSvcrRef", "EndToEndId"]
    assert _tags(root.find(".//c:TxDtls", NS)) == ["Refs", "RltdPties", "RltdAgts", "RmtInf"]


def test_entries_are_sorted_by_booking_date():
    root = _parse([_row("2", BookgDt="2025-05-01"), _row("1", BookgDt="2025-02-01")])
    dates = [el.text for el in root.findall(".//c:Ntry/c:BookgDt/c:Dt", NS)]
    assert dates == ["2025-02-01", "2025-05-01"]


def test_empty_statement_does_not_crash():
    root = _parse([])
    assert root.findall(".//c:Ntry", NS) == []
    assert root.find(".//c:Acct/c:Ccy", NS).text == "EUR"


def test_control_characters_do_not_break_the_xml():
    root = _parse([_row("1", RmtdAcctIBAN="DE89\x0037040044", RmtInf="a\x1fb")])
    assert root.find(".//c:RmtInf/c:Ustrd", NS).text == "ab"
    assert root.find(".//c:DbtrAcct/c:Id/c:IBAN", NS).text == "DE8937040044"


def test_clean_text_strips_control_characters_and_truncates():
    assert camt.clean_text("a\x00b\x1fc") == "abc"
    assert camt.clean_text("x" * 200, 10) == "x" * 10
    assert camt.clean_text(None) == ""
    assert camt.clean_text("ok\ud800") == "ok"  # lone surrogate


# -- normalising ------------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [("CRDT", "CRDT"), ("crdt", "CRDT"), ("Credit", "CRDT"), ("H", "CRDT"),
     ("DBIT", "DBIT"), ("debit", "DBIT"), ("S", "DBIT"), ("", None), (None, None), ("xyz", None)],
)
def test_normalize_direction(value, expected):
    assert camt.normalize_direction(value) == expected


@pytest.mark.parametrize(
    "value, expected",
    [("900", "900.00"), ("900.5", "900.50"), (0.1 + 0.2, "0.30"), ("1000.005", "1000.00"),
     ("0", None), ("-5", None), ("nan", None), ("inf", None), ("900,00", None), ("", None), (None, None),
     ("1e30", None), ("0.004", None)],
)
def test_normalize_amount(value, expected):
    assert camt.normalize_amount(value) == expected


def test_parse_iso_date():
    assert str(camt.parse_iso_date("2025-12-31")) == "2025-12-31"
    assert str(camt.parse_iso_date("2025-12-31T23:59:59")) == "2025-12-31"
    assert camt.parse_iso_date("2025-13-01") is None
    assert camt.parse_iso_date("31.12.2025") is None
    assert camt.parse_iso_date(None) is None


# -- filtering --------------------------------------------------------------


def test_filter_by_date_is_inclusive_and_ignores_time_parts():
    rows = [
        _row("1", BookgDt="2024-12-31"),
        _row("2", BookgDt="2025-01-01"),
        _row("3", BookgDt="2025-12-31"),
        _row("4", BookgDt="2025-12-31T00:00:00"),
        _row("5", BookgDt="2026-01-01"),
        _row("6", BookgDt=""),
    ]
    kept = camt.filter_by_date(rows, "2025-01-01", "2025-12-31")
    assert [r["Id"] for r in kept] == ["2", "3", "4"]


def test_filter_by_date_rejects_bad_bounds():
    with pytest.raises(ValueError):
        camt.filter_by_date([], "2025-1-1x", "2025-12-31")


# -- loading ----------------------------------------------------------------


def test_load_transactions_dedupes_and_reports_skipped_rows(tmp_path):
    (tmp_path / "a.json").write_text(
        json.dumps([
            _row("1"),
            _row("2", Amt="0.00"),
            _row("3", Id=""),
            _row("5", CdtDbtInd="weird"),
            _row("6", BookgDt="soon"),
            "not a record",
        ]),
        encoding="utf-8",
    )
    header = "Id\tOwnrAcctIBAN\tAmt\tCdtDbtInd\tBookgDt\tRmtInf"
    (tmp_path / "b.supa").write_text(
        f"{header}\n1\t{OWN_IBAN}\t900.00\tCRDT\t2025-03-04\tduplicate\n"
        f"4\t{OWN_IBAN}\t10.00\tCRDT\t2025-03-05\tfrom supa\n",
        encoding="utf-8",
    )
    warnings = []

    result = camt.load_transactions(str(tmp_path), warnings=warnings)

    assert sorted(r["Id"] for r in result[OWN_IBAN]) == ["1", "4"]
    # The JSON record wins over the SUPA duplicate.
    assert next(r for r in result[OWN_IBAN] if r["Id"] == "1")["RmtInf"] == "Miete 03/2025"
    text = "\n".join(warnings)
    assert "unusable amount" in text
    assert "Id or OwnrAcctIBAN missing" in text
    assert "unknown CdtDbtInd" in text
    assert "unusable BookgDt" in text
    assert "not a record object" in text


def test_same_id_on_two_accounts_is_kept_for_both(tmp_path):
    (tmp_path / "a.json").write_text(
        json.dumps([_row("1"), _row("1", OwnrAcctIBAN=THIRD_IBAN)]), encoding="utf-8"
    )
    result = camt.load_transactions(str(tmp_path))
    assert sorted(result) == sorted([OWN_IBAN, THIRD_IBAN])


def test_files_with_a_byte_order_mark_are_read(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps([_row("1")]), encoding="utf-8-sig")
    header = "Id\tOwnrAcctIBAN\tAmt\tCdtDbtInd\tBookgDt"
    (tmp_path / "b.supa").write_text(
        f"{header}\n2\t{OWN_IBAN}\t5.00\tCRDT\t2025-03-05\n", encoding="utf-8-sig"
    )

    result = camt.load_transactions(str(tmp_path))

    assert sorted(r["Id"] for r in result[OWN_IBAN]) == ["1", "2"]


def test_unreadable_files_are_reported_not_hidden(tmp_path):
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "object.json").write_text(json.dumps({"a": 1}), encoding="utf-8")
    warnings = []

    assert camt.load_transactions(str(tmp_path), warnings=warnings) == {}
    assert sum("file skipped" in w for w in warnings) == 2


def test_short_supa_rows_do_not_create_none_keys(tmp_path):
    (tmp_path / "a.supa").write_text(
        f"Id\tAmt\tOwnrAcctIBAN\n1\t5.00\n", encoding="utf-8"
    )
    warnings = []

    assert camt.load_transactions(str(tmp_path), warnings=warnings) == {}
    assert any("missing" in w for w in warnings)


def test_load_transactions_iban_filter(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps([_row("1")]), encoding="utf-8")
    assert camt.load_transactions(str(tmp_path), only_iban="DE00000000000000000000") == {}


# -- command line -----------------------------------------------------------


def _run(tmp_path, *extra):
    return camt.main(
        ["--input-dir", str(tmp_path / "in"), "--outdir", str(tmp_path / "out"),
         "--from", "2025-01-01", "--to", "2025-12-31", *extra]
    )


def test_main_writes_one_file_per_account(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.json").write_text(
        json.dumps([_row("1"), _row("2", BookgDt="2024-01-01"), _row("3", OwnrAcctIBAN=THIRD_IBAN)]),
        encoding="utf-8",
    )

    assert _run(tmp_path) == 0

    names = sorted(f.name for f in (tmp_path / "out").glob("*.xml"))
    assert names == sorted([
        f"{OWN_IBAN}_2025-01-01_2025-12-31.xml",
        f"{THIRD_IBAN}_2025-01-01_2025-12-31.xml",
    ])
    root = ET.parse(tmp_path / "out" / f"{OWN_IBAN}_2025-01-01_2025-12-31.xml").getroot()
    assert len(root.findall(".//c:Ntry", NS)) == 1


def test_main_iban_filter(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.json").write_text(
        json.dumps([_row("1"), _row("3", OwnrAcctIBAN=THIRD_IBAN)]), encoding="utf-8"
    )

    assert _run(tmp_path, "--iban", THIRD_IBAN) == 0
    assert [f.name for f in (tmp_path / "out").glob("*.xml")] == [
        f"{THIRD_IBAN}_2025-01-01_2025-12-31.xml"
    ]


def test_main_prints_warnings_to_stderr(tmp_path, capsys):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.json").write_text(json.dumps([_row("1"), _row("2", Amt="oops")]), encoding="utf-8")

    assert _run(tmp_path) == 0
    assert "unusable amount" in capsys.readouterr().err


def test_main_without_data_returns_error(tmp_path):
    (tmp_path / "in").mkdir()
    assert _run(tmp_path) == 1


def test_main_with_nothing_in_range_returns_error(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.json").write_text(json.dumps([_row("1", BookgDt="2020-01-01")]), encoding="utf-8")
    assert _run(tmp_path) == 1


def test_main_rejects_bad_dates():
    with pytest.raises(SystemExit):
        camt.main(["--input-dir", ".", "--outdir", ".", "--from", "2025-1-1", "--to", "2025-12-31"])
