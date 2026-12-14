# SEC EDGAR 8-K & Material Filings Monitor

Track SEC disclosures for a watchlist. Schedule runs in Apify and export the default dataset as JSON or CSV. To identify new filings across runs, store `accessionNumber` in your downstream system and skip previously seen values.

```json
{
  "tickers": ["AAPL", "MSFT", "NVDA"],
  "formTypes": ["8-K", "10-Q", "10-K"],
  "daysBack": 180,
  "maxItems": 50
}
```

Provide 1–100 identifiers in `tickers` and/or `ciks` (e.g. `["0000320193"]`). Use SEC ticker spellings such as `BRK-B`. Unknown symbols fail the run. Multiple symbols for one issuer collapse to a single CIK. The last requested symbol wins. CIK-only results use the first listed ticker or null.

- `formTypes` matches exact forms, ignoring case. Include amendments separately, e.g. `8-K/A`. Other examples include `4`, `S-1` and `13F-HR`. Omit or clear to include all forms.
- `daysBack` defaults to 30 calendar days including today UTC (1–3650). Results are limited to `filings.recent` in the SEC current submissions file. Older filings may be absent even inside the requested window.
- `keyword` optionally matches a case-insensitive substring of filing metadata, including decoded item labels. Try `Results of Operations` or `5.02`. Document bodies are not searched.
- `maxItems` caps unique accessions across issuers (default 100, maximum 10,000). Rows sort by filing date then accession, descending.

Each row includes `cik`, `ticker`, `companyName`, `form`, `filingDate`, `reportDate`, `accessionNumber`, `description`, `primaryDocument`, `filingUrl`, `indexUrl` and `items`. A missing primary document falls back to the index. For 8-K and 8-K/A, `items` contains code and short label pairs. Unknown codes are preserved. Other forms have an empty list. Verify material events against the linked original filings.

## Operation

Uses only the SEC company ticker mapping and data.sec.gov submissions API. Requests are sequential with a 250 ms pause, bounded retries and backoff. Avoid overlapping runs. A rejected request stops the run. For a fork, replace the contact in `UA` with your own before accessing EDGAR.

For local use with Python 3.12, install `pip install -r requirements.txt pytest`, put the example in `storage/key_value_stores/default/INPUT.json`, then run `python monitor.py`. Run `python -m pytest -q` for offline tests.

Local and non-PPE runs bypass event charging. The dormant `filing-monitored` hook is designed for $0.003 per filing if configured separately on Apify. It checks the event limit before charging, uses an accession-based idempotency key and writes only after charge confirmation in PPE mode. Charging and dataset writes are separate operations. Review write failures before retrying a paid run.

MIT licensed. Independent tool, unaffiliated with the SEC. For research only.

[RannyX on Apify](https://apify.com/rannyx) · [Live data monitors](https://rxlee123.github.io/#apify) · [7-in-1 Developer Suite ($49)](https://rxlee3.gumroad.com/l/memccg)
