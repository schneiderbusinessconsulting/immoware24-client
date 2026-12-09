# immoware24-client

Unofficial Python tools for **Immoware24**, a property management system used by many German Hausverwaltungen.

Immoware24 has no public REST API. This library fills that gap the way a browser would: it logs in with a session cookie, reads pages, and turns the HTML into plain Python data. It also converts bank exports into minimal CAMT.053.001.02 files for the bank import.

It grew out of automating the accounting of a German property manager (rent reconciliation, bank rules, utility cost statements). Only the generic, data free parts live here.

> **Not affiliated.** This project is independent and not endorsed by the makers of Immoware24. Use it only with your own account and check your contract and the terms of your Immoware24 provider first. Writing to the system (`post_form`) changes your real books, so test on a copy and keep a backup.

## What is inside

| Module | What it does |
|---|---|
| `immoware24.session` | `ImmowareSession`: login, automatic re-login when the session expires, keepalive, request throttling |
| `immoware24.parsing` | Pure parsers: German amounts and dates, month references in booking texts, account lists, booking tables, booking edit forms with payment allocation, bank rules, IBAN checks |
| `immoware24.camt` | Converts JSON or tab separated bank exports into CAMT.053.001.02 XML, one file per own account |

Errors are loud on purpose. A request that times out, an HTTP error status or a session that cannot be restored raises an exception, and the CAMT converter reports every file or record it skips instead of dropping it silently.

## Install

```bash
git clone https://github.com/schneiderbusinessconsulting/immoware24-client.git
cd immoware24-client
pip install .
```

Python 3.9 or newer. For development use `pip install -e ".[dev]"`.

## Use

Credentials come from the environment, never from code:

```bash
export IMMOWARE_BASE="https://your-app-host"
export IMMOWARE_WWW="https://your-login-host"
export IMMOWARE_MANDATOR="your-mandator"
export IMMOWARE_USER="your-user"
export IMMOWARE_PASSWORD="your-password"
```

```python
from immoware24 import ImmowareSession, parse_account_list, parse_bookings_page

session = ImmowareSession.from_env()

html = session.get_html("/accounting/account/list/o/1/go/1")
for account in parse_account_list(html):
    print(account["nr"], account["name"])

page = session.get_html("/accounting/account/show/o/1/id/4711")
for booking in parse_bookings_page(page):
    print(booking["nr"], booking["month_ref"], booking["soll"], booking["haben"])
```

The URL paths differ between installations. Open the page in your browser, copy the path, and pass it to `get_html`.

### Parsers on their own

The parsers never touch the network, so you can feed them saved HTML:

```python
from immoware24 import parse_amount, extract_month_from_text

parse_amount("1.470,00 €")            # 1470.0
extract_month_from_text("Miete 10/2025")        # "10/2025"
extract_month_from_text("Miete Oktober 2025")   # "10/2025"
```

### Bank exports to CAMT.053

```bash
python -m immoware24.camt --input-dir exports --outdir camt --from 2025-01-01 --to 2025-12-31
python -m immoware24.camt --input-dir exports --outdir camt --from 2025-01-01 --to 2025-12-31 --iban DE02120300000000202051
```

Input files are JSON lists or tab separated files with ISO 20022 style columns (`Id`, `OwnrAcctIBAN`, `Amt`, `CdtDbtInd`, `BookgDt`, `RmtInf` and so on). Records are de-duplicated per own account by `Id`. Amounts use a dot (`900.00`), `CdtDbtInd` is `CRDT` or `DBIT`, dates are `YYYY-MM-DD`. Warnings go to stderr.

The output is a minimal statement: entries without balance elements, written in schema order but not validated against the full ISO 20022 schema. Try it on a test account first.

## Tests

```bash
pip install pytest
pytest
```

All test data is invented. Please keep it that way: never commit real names, IBANs, account numbers, credentials or exports from a live system.

## Contributing

Issues and pull requests are welcome, especially parsers for more Immoware24 pages and notes on what differs between installations. See `.github/workflows/test.yml` for the checks that run on every change.

## License

AGPL-3.0-or-later, see `LICENSE`.
