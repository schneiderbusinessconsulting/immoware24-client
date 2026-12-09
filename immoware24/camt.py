"""Convert bank transaction exports into CAMT.053.001.02 XML.

Input is a list of transaction records (JSON list or tab separated "SUPA"
files) that use ISO 20022 style field names such as ``Id``, ``OwnrAcctIBAN``,
``Amt``, ``CdtDbtInd``, ``BookgDt``, ``RmtInf``. The output is one CAMT file per
own account.

The document is a minimal statement: it has entries but no balance elements
and it is not validated against the full ISO 20022 schema. Elements are written
in schema order. Check that your import accepts it before relying on it.

Nothing is dropped silently: every skipped file or record is reported through
the ``warnings`` list, and the command line prints them to stderr.

Command line::

    python -m immoware24.camt --input-dir exports --outdir camt \
        --from 2025-01-01 --to 2025-12-31 [--iban DE...]
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Iterable, Optional
from xml.dom import minidom
from xml.etree.ElementTree import Element, SubElement, tostring

NS = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"

_CREDIT = {"CRDT", "CREDIT", "C", "H"}
_DEBIT = {"DBIT", "DEBIT", "D", "S"}
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


# -- helpers -----------------------------------------------------------------


def clean_text(value, max_length: Optional[int] = 140) -> str:
    """Remove characters that are illegal in XML and cut to ``max_length``."""
    if value is None:
        return ""
    text = _CONTROL_CHARS.sub("", str(value))
    text = text.encode("utf-8", "ignore").decode("utf-8")  # drop lone surrogates
    return text if max_length is None else text[:max_length]


def _field(row: dict, key: str, default: str = "") -> str:
    value = row.get(key)
    if value is None or str(value).strip() == "":
        return default
    return clean_text(value, None).strip()


def parse_iso_date(value) -> Optional[date]:
    """Read ``YYYY-MM-DD`` (a trailing time part is ignored). ``None`` if invalid."""
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def normalize_direction(value) -> Optional[str]:
    """Map credit and debit spellings to ``CRDT`` or ``DBIT``; ``None`` if unknown."""
    text = str(value or "").strip().upper()
    if text in _CREDIT:
        return "CRDT"
    if text in _DEBIT:
        return "DBIT"
    return None


def normalize_amount(value) -> Optional[str]:
    """Return a positive amount with two decimals, or ``None`` if unusable."""
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or amount <= 0:
            return None
        rounded = amount.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    if rounded <= 0:  # e.g. 0.004 rounds to nothing
        return None
    return f"{rounded:f}"


# -- reading -----------------------------------------------------------------


def read_json(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError("JSON file must contain a list of records")
    return data


def read_supa(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
        rows = []
        for row in csv.DictReader(handle, delimiter="\t"):
            rows.append({(key or "").strip(): value for key, value in row.items()})
        return rows


def load_transactions(
    export_dir: str,
    only_iban: Optional[str] = None,
    warnings: Optional[list] = None,
) -> dict[str, list[dict]]:
    """Read every ``.json`` and ``.supa`` file below ``export_dir``.

    Records are de-duplicated per own account by ``Id``. JSON files win over
    SUPA files. Records that cannot be used (no id or IBAN, bad amount, unknown
    credit or debit marker) are skipped and described in ``warnings``.
    Returns ``{own_iban: [records]}``.
    """
    notes = warnings if warnings is not None else []
    seen: set[tuple[str, str]] = set()
    by_iban: dict[str, list[dict]] = {}

    json_files = sorted(glob.glob(os.path.join(export_dir, "**", "*.json"), recursive=True))
    supa_files = sorted(glob.glob(os.path.join(export_dir, "**", "*.supa"), recursive=True))

    for path in json_files + supa_files:
        try:
            rows = read_json(path) if path.endswith(".json") else read_supa(path)
        except (OSError, ValueError, csv.Error) as error:
            notes.append(f"{os.path.basename(path)}: file skipped ({error})")
            continue

        for number, row in enumerate(rows, start=1):
            where = f"{os.path.basename(path)} record {number}"
            if not isinstance(row, dict):
                notes.append(f"{where}: skipped, not a record object")
                continue
            txn_id = _field(row, "Id")
            iban = _field(row, "OwnrAcctIBAN")
            if not txn_id or not iban:
                notes.append(f"{where}: skipped, Id or OwnrAcctIBAN missing")
                continue
            if only_iban and iban != only_iban:
                continue
            if (iban, txn_id) in seen:
                continue
            if normalize_amount(row.get("Amt")) is None:
                notes.append(f"{where}: skipped, unusable amount {row.get('Amt')!r}")
                continue
            if normalize_direction(row.get("CdtDbtInd")) is None:
                notes.append(f"{where}: skipped, unknown CdtDbtInd {row.get('CdtDbtInd')!r}")
                continue
            if parse_iso_date(row.get("BookgDt")) is None:
                notes.append(f"{where}: skipped, unusable BookgDt {row.get('BookgDt')!r}")
                continue

            seen.add((iban, txn_id))
            by_iban.setdefault(iban, []).append(row)

    return by_iban


def filter_by_date(rows: Iterable[dict], date_from: str, date_to: str) -> list[dict]:
    """Keep rows whose ``BookgDt`` lies in the closed range ``date_from..date_to``.

    Dates are compared as dates, not as text. A time part in ``BookgDt`` is
    ignored. Raises ``ValueError`` if a bound is not ``YYYY-MM-DD``.
    """
    start, end = parse_iso_date(date_from), parse_iso_date(date_to)
    if start is None or end is None:
        raise ValueError("date_from and date_to must be YYYY-MM-DD")

    kept = []
    for row in rows:
        booked = parse_iso_date(row.get("BookgDt", ""))
        if booked is not None and start <= booked <= end:
            kept.append(row)
    return kept


# -- building ----------------------------------------------------------------


def _sub(parent: Element, tag: str, text=None) -> Element:
    element = SubElement(parent, tag)
    if text is not None:
        element.text = str(text)
    return element


def build_camt(iban: str, rows: list[dict], date_from: str, date_to: str) -> Element:
    """Build the CAMT.053.001.02 document for one own account.

    Rows must already be usable (see ``load_transactions``).
    """
    rows = sorted(rows, key=lambda row: str(row.get("BookgDt", ""))[:10])
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    message_id = f"IW-{iban[-8:]}-{date_from}-{date_to}".replace("-", "")[:35]

    document = Element("Document", xmlns=NS)
    root = _sub(document, "BkToCstmrStmt")

    header = _sub(root, "GrpHdr")
    _sub(header, "MsgId", message_id)
    _sub(header, "CreDtTm", created)

    statement = _sub(root, "Stmt")
    _sub(statement, "Id", message_id)
    _sub(statement, "ElctrncSeqNb", "1")
    _sub(statement, "CreDtTm", created)

    period = _sub(statement, "FrToDt")
    _sub(period, "FrDtTm", f"{date_from}T00:00:00")
    _sub(period, "ToDtTm", f"{date_to}T23:59:59")

    account = _sub(statement, "Acct")
    _sub(_sub(account, "Id"), "IBAN", clean_text(iban, None))
    _sub(account, "Ccy", _field(rows[0], "OwnrAcctCcy", "EUR") if rows else "EUR")
    own_bic = _field(rows[0], "OwnrAcctBIC") if rows else ""
    if own_bic:
        _sub(_sub(_sub(account, "Svcr"), "FinInstnId"), "BIC", own_bic)

    for row in rows:
        _add_entry(statement, row)

    return document


def _add_entry(statement: Element, row: dict) -> None:
    """Append one ``Ntry``. Child elements follow the camt.053.001.02 order."""
    amount = normalize_amount(row.get("Amt")) or "0.00"
    direction = normalize_direction(row.get("CdtDbtInd")) or "CRDT"
    booking_date = parse_iso_date(row.get("BookgDt"))
    booked = str(booking_date) if booking_date else ""
    value_date = parse_iso_date(row.get("ValDt"))
    valued = str(value_date) if value_date else booked
    remittance = clean_text(row.get("RmtInf", ""), 140)
    booking_text = clean_text(row.get("BookgTxt", ""), 140)
    bank_ref = clean_text(row.get("BankRef", ""), 35)
    gvc = _field(row, "GVC")
    end_to_end = clean_text(_field(row, "EndToEndId", "NOTPROVIDED"), 35) or "NOTPROVIDED"
    other_name = clean_text(row.get("RmtdNm", ""), 140)
    other_iban = _field(row, "RmtdAcctIBAN")
    other_bic = _field(row, "RmtdAcctBIC")
    purpose = _field(row, "PurpCd")

    entry = _sub(statement, "Ntry")
    _sub(entry, "Amt", amount).set("Ccy", _field(row, "AmtCcy", "EUR"))
    _sub(entry, "CdtDbtInd", direction)
    _sub(entry, "Sts", _field(row, "BookgSts", "BOOK"))

    if booked:
        _sub(_sub(entry, "BookgDt"), "Dt", booked)
    if valued:
        _sub(_sub(entry, "ValDt"), "Dt", valued)

    proprietary = _sub(_sub(entry, "BkTxCd"), "Prtry")
    _sub(proprietary, "Cd", _field(row, "BkTxCd", "NTRF"))
    if gvc:
        _sub(proprietary, "Issr", f"GVC{gvc}")

    details = _sub(_sub(entry, "NtryDtls"), "TxDtls")
    references = _sub(details, "Refs")
    if bank_ref:
        _sub(references, "AcctSvcrRef", bank_ref)
    _sub(references, "EndToEndId", end_to_end)

    # The other party is the debtor on incoming and the creditor on outgoing money.
    incoming = direction == "CRDT"
    party_tag, account_tag, agent_tag = (
        ("Dbtr", "DbtrAcct", "DbtrAgt") if incoming else ("Cdtr", "CdtrAcct", "CdtrAgt")
    )
    parties = _sub(details, "RltdPties")
    if other_name:
        _sub(_sub(parties, party_tag), "Nm", other_name)
    if other_iban:
        _sub(_sub(_sub(parties, account_tag), "Id"), "IBAN", other_iban)

    if other_bic:
        agents = _sub(details, "RltdAgts")
        _sub(_sub(_sub(agents, agent_tag), "FinInstnId"), "BIC", other_bic)

    if purpose:
        _sub(_sub(details, "Purp"), "Cd", purpose[:4])

    if remittance:
        _sub(_sub(details, "RmtInf"), "Ustrd", remittance)

    # AddtlNtryInf comes after NtryDtls in the schema.
    if booking_text:
        _sub(entry, "AddtlNtryInf", booking_text)


def pretty_xml(element: Element) -> str:
    raw = tostring(element, encoding="unicode")
    return minidom.parseString(raw.encode("utf-8")).toprettyxml(indent="  ", encoding="UTF-8").decode("utf-8")


# -- command line ------------------------------------------------------------


def _iso_date_arg(value: str) -> str:
    if parse_iso_date(value) is None or len(value.strip()) != 10:
        raise argparse.ArgumentTypeError(f"{value!r} is not a date in YYYY-MM-DD form")
    return value.strip()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Convert bank exports to CAMT.053 XML")
    parser.add_argument("--input-dir", required=True, help="Folder with .json and .supa exports")
    parser.add_argument("--outdir", required=True, help="Folder for the CAMT files")
    parser.add_argument("--from", dest="date_from", required=True, type=_iso_date_arg, help="First booking date, YYYY-MM-DD")
    parser.add_argument("--to", dest="date_to", required=True, type=_iso_date_arg, help="Last booking date, YYYY-MM-DD")
    parser.add_argument("--iban", help="Only this own account")
    args = parser.parse_args(argv)

    warnings: list[str] = []
    by_iban = load_transactions(args.input_dir, only_iban=args.iban, warnings=warnings)
    for note in warnings:
        print(f"warning: {note}", file=sys.stderr)

    if not by_iban:
        print("No usable transactions found.", file=sys.stderr)
        return 1

    os.makedirs(args.outdir, exist_ok=True)
    written = 0
    for iban, rows in sorted(by_iban.items()):
        selected = filter_by_date(rows, args.date_from, args.date_to)
        if not selected:
            print(f"{iban}: nothing in range, skipped")
            continue

        path = os.path.join(args.outdir, f"{iban}_{args.date_from}_{args.date_to}.xml")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(pretty_xml(build_camt(iban, selected, args.date_from, args.date_to)))
        print(f"{iban}: {len(selected)} entries -> {path}")
        written += 1

    print(f"Done, {written} file(s) written, {len(warnings)} warning(s).")
    return 0 if written else 1


if __name__ == "__main__":
    raise SystemExit(main())
