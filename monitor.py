"""Read EDGAR recent submissions, without crawling documents."""

import asyncio
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

UA = "RannyX-EDGAR-Monitor/1.0 (rxlee2017@gmail.com)"
TICKERS = "https://www.sec.gov/files/company_tickers.json"
EVENT = "filing-monitored"
ITEMS = {
    "1.01": "Entry into a Material Definitive Agreement",
    "1.02": "Termination of a Material Definitive Agreement",
    "1.03": "Bankruptcy or Receivership",
    "1.04": "Mine Safety",
    "1.05": "Material Cybersecurity Incidents",
    "2.01": "Completion of Acquisition or Disposition of Assets",
    "2.02": "Results of Operations and Financial Condition",
    "2.03": "Creation of a Financial Obligation",
    "2.04": "Triggering Events Accelerating or Increasing a Financial Obligation",
    "2.05": "Exit or Disposal Costs",
    "2.06": "Material Impairments",
    "3.01": "Delisting or Listing Rule Noncompliance",
    "3.02": "Unregistered Sales of Equity Securities",
    "3.03": "Material Modification to Rights of Security Holders",
    "4.01": "Changes in Certifying Accountant",
    "4.02": "Non-Reliance on Financial Statements or Audit Reports",
    "5.01": "Change in Control",
    "5.02": "Officer/Director Departure, Election, Appointment or Compensation",
    "5.03": "Charter or Bylaw Amendments or Fiscal Year Change",
    "5.04": "Employee Benefit Plan Blackout",
    "5.05": "Code of Ethics Changes or Waivers",
    "5.06": "Change in Shell Company Status",
    "5.07": "Shareholder Vote",
    "5.08": "Shareholder Director Nominations",
    "7.01": "Regulation FD Disclosure",
    "8.01": "Other Events",
    "9.01": "Financial Statements and Exhibits",
}


def cik(value):
    match = re.fullmatch(r"(?:CIK)?([0-9]{1,10})", str(value).strip(), re.I)
    if not match or not int(match[1]):
        raise ValueError("Invalid CIK")
    return match[1].zfill(10)


def decode(form, raw):
    if form not in ("8-K", "8-K/A"):
        return []
    return [
        {"code": code, "label": ITEMS.get(code, "Unknown item")}
        for code in dict.fromkeys(re.findall(r"\b[0-9]\.\d{2}\b", raw))
    ]


def retry_delay(header, attempt):
    delay = 2**attempt
    if header:
        try:
            delay = max(delay, int(header))
        except ValueError:
            try:
                delay = max(
                    delay,
                    (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds(),
                )
            except (TypeError, ValueError, OverflowError):
                pass
    if delay > 120:
        raise RuntimeError("SEC requested a longer pause. Retry later.")
    return delay


def request(url):
    with urlopen(
        Request(url, headers={"User-Agent": UA, "Accept": "application/json"}),
        timeout=25,
    ) as response:
        return json.load(response)


async def fetch(url):
    for attempt in range(4):
        await asyncio.sleep(0.25)
        try:
            return await asyncio.to_thread(request, url)
        except (URLError, TimeoutError, ConnectionError) as exc:
            if attempt == 3:
                raise
            header = None
            if isinstance(exc, HTTPError):
                exc.close()
                if exc.code not in (429, 500, 502, 503, 504):
                    raise
                header = exc.headers.get("Retry-After")
            await asyncio.sleep(retry_delay(header, attempt))


def strings(data, key):
    values = data.get(key, [])
    if not isinstance(values, list) or any(
        not isinstance(v, str) or not v.strip() for v in values
    ):
        raise ValueError(f"{key} must contain nonempty strings")
    return [v.strip().upper() for v in values]


async def resolve(data):
    symbols = strings(data, "tickers")
    ids = data.get("ciks", [])
    if not isinstance(ids, list) or not 1 <= len(symbols) + len(ids) <= 100:
        raise ValueError("Supply 1–100 tickers and/or CIKs")
    companies = dict.fromkeys(map(cik, ids))
    if symbols:
        lookup = {
            r["ticker"].upper(): r["cik_str"] for r in (await fetch(TICKERS)).values()
        }
        for symbol in symbols:
            if symbol not in lookup:
                raise ValueError(f"Unknown SEC ticker: {symbol}")
            companies[cik(lookup[symbol])] = symbol
    return companies


def filings(company, identifier, symbol, forms, start, end, keyword):
    recent = company["filings"]["recent"]
    for i, accession in enumerate(recent["accessionNumber"]):
        form = recent["form"][i]
        filed = recent["filingDate"][i]
        if (forms and form not in forms) or not start <= filed <= end:
            continue
        doc = recent["primaryDocument"][i]
        if not re.fullmatch(
            r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession
        ) or ".." in doc.split("/"):
            raise ValueError("Malformed SEC filing")
        base = f"https://www.sec.gov/Archives/edgar/data/{int(identifier)}/{accession.replace('-', '')}/"
        index = base + accession + "-index.html"
        row = dict(
            cik=identifier,
            ticker=symbol or (company.get("tickers") or [None])[0],
            companyName=company["name"],
            form=form,
            filingDate=filed,
            reportDate=recent["reportDate"][i],
            accessionNumber=accession,
            primaryDocument=doc,
            description=recent["primaryDocDescription"][i],
            items=decode(form, recent["items"][i]),
            filingUrl=base + quote(doc.lstrip("/")) if doc else index,
            indexUrl=index,
        )
        if (
            keyword
            in json.dumps([*list(row.values())[:-2]], ensure_ascii=False).casefold()
        ):
            yield row


def limit(data, key, default, maximum):
    n = data.get(key, default)
    if type(n) is not int or not 1 <= n <= maximum:
        raise ValueError(f"{key} must be 1–{maximum}")
    return n


async def monitor(data, actor):
    days = limit(data, "daysBack", 30, 3650)
    count = limit(data, "maxItems", 100, 10000)
    forms = set(strings(data, "formTypes"))
    keyword = data.get("keyword", "")
    if not isinstance(keyword, str):
        raise ValueError("Expected keyword string")
    today = datetime.now(UTC).date()
    start = (today - timedelta(days=days - 1)).isoformat()
    matches = {}
    for identifier, symbol in (await resolve(data)).items():
        company = await fetch(f"https://data.sec.gov/submissions/CIK{identifier}.json")
        for row in filings(
            company,
            identifier,
            symbol,
            forms,
            start,
            today.isoformat(),
            keyword.strip().casefold(),
        ):
            matches.setdefault(row["accessionNumber"], row)
    manager = actor.get_charging_manager() if actor.is_at_home() else None
    paid = manager and manager.get_pricing_info().is_pay_per_event
    for row in sorted(
        matches.values(),
        key=lambda r: (r["filingDate"], r["accessionNumber"]),
        reverse=True,
    )[:count]:
        if paid:
            if manager.is_event_charge_limit_reached(EVENT):
                break
            result = await actor.charge(
                EVENT, count=1, idempotency_key=f"filing-{row['accessionNumber']}"
            )
            if result.charged_count != 1:
                break
        await actor.push_data(row)


async def main():
    from apify import Actor

    async with Actor:
        await monitor(await Actor.get_input() or {}, Actor)


if __name__ == "__main__":
    asyncio.run(main())
