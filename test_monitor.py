import asyncio
from datetime import datetime, UTC, timedelta
from unittest.mock import Mock, AsyncMock, call
from io import BytesIO
from pathlib import Path
import json
import pytest
import monitor as m

run = asyncio.run
param = pytest.mark.parametrize


@param("value", [1, "1", "CIK1", " 01 ", "cik0000000001", "0000000001"])
def test_cik(value):
    assert m.cik(value) == "0000000001"


@param(
    "value",
    [
        None,
        False,
        1.2,
        0,
        "0000",
        "-1",
        "+1",
        "1x",
        "12345678901",
        "CIK",
        "１２",
        "1_1",
        "",
    ],
)
def test_bad_cik(value):
    with pytest.raises(ValueError):
        m.cik(value)


@param(
    "code,text",
    [
        ("1.01", "Agreement"),
        ("2.02", "Results"),
        ("5.02", "Departure"),
        ("1.05", "Cybersecurity"),
        ("4.01", "Accountant"),
        ("7.01", "Disclosure"),
        ("9.01", "Exhibits"),
        ("6.99", "Unknown"),
    ],
)
def test_decode(code, text):
    assert text in m.decode("8-K/A", code)[0]["label"]


@param("form", ["4", "S-1", "13F-HR", "10-Q", "10-K"])
def test_non_current(form):
    assert not m.decode(form, "2.02")


def test_multiple():
    assert [x["code"] for x in m.decode("8-K", "2.02, 1.01,2.02")] == ["2.02", "1.01"]


@pytest.fixture
def actor():
    a = Mock()
    a.is_at_home.return_value = False
    a.push_data = AsyncMock()
    a.charge = AsyncMock()
    a.charge.return_value.charged_count = 1
    return a


@pytest.fixture
def sec(monkeypatch):
    dates = [
        (datetime.now(UTC).date() - timedelta(days=n)).isoformat()
        for n in [4, 0, 1, 0, -1]
    ]
    recent = dict(
        form=["10-Q", "8-K", "4", "8-K", "S-1"],
        filingDate=dates,
        reportDate=dates,
        accessionNumber=[f"0000000001-26-{n:06d}" for n in [1, 2, 3, 2, 4]],
        items=["", "2.02", "", "2.02", ""],
        primaryDocument=["x.htm"] * 5,
        primaryDocDescription=[
            "Quarterly",
            "Earnings",
            "Ownership",
            "Earnings",
            "Registration",
        ],
    )

    async def fetch(url):
        if url == m.TICKERS:
            return {"0": {"ticker": "ABC", "cik_str": 1}}
        assert url == "https://data.sec.gov/submissions/CIK0000000001.json"
        return dict(name="Example", tickers=["ABC"], filings=dict(recent=recent))

    monkeypatch.setattr(m, "fetch", AsyncMock(side_effect=fetch))
    return recent


@param(
    "data",
    [
        {},
        dict(tickers=[""]),
        dict(ciks="1"),
        dict(tickers="ABC"),
        dict(tickers=["BAD"]),
        dict(ciks=[1] * 101),
        dict(ciks=["1"], keyword=1),
        dict(formTypes=[2]),
        dict(maxItems=0),
        dict(maxItems=True),
        dict(maxItems=10001),
        dict(daysBack=0),
        dict(daysBack=3651),
        dict(daysBack=1.2),
    ],
)
def test_invalid(data, actor, sec):
    with pytest.raises(ValueError):
        run(m.monitor(data, actor))
    actor.push_data.assert_not_called()


@param(
    "data,expected",
    [
        ({}, ["8-K", "4", "10-Q"]),
        ({"formTypes": ["8-k"]}, ["8-K"]),
        ({"formTypes": ["8-K/A"]}, []),
        ({"formTypes": ["4", "10-Q"]}, ["4", "10-Q"]),
        ({"daysBack": 1}, ["8-K"]),
        ({"daysBack": 4}, ["8-K", "4"]),
        ({"daysBack": 5}, ["8-K", "4", "10-Q"]),
        ({"maxItems": 1}, ["8-K"]),
        ({"keyword": "eArnInGs"}, ["8-K"]),
        ({"keyword": "Results of Operations"}, ["8-K"]),
        ({"keyword": "2.02"}, ["8-K"]),
        ({"keyword": "missing"}, []),
        ({"keyword": " ABC "}, ["8-K", "4", "10-Q"]),
    ],
)
def test_filter(data, expected, actor, sec):
    run(m.monitor(dict(ciks=["1"], **data), actor))
    assert [c.args[0]["form"] for c in actor.push_data.await_args_list] == expected
    assert m.fetch.await_count == 1
    actor.get_charging_manager.assert_not_called()
    actor.charge.assert_not_called()


def test_lookup_schema(actor, sec):
    run(m.monitor(dict(tickers=["abc", " ABC "], ciks=[1]), actor))
    assert m.fetch.await_count == 2
    r = actor.push_data.await_args_list[0].args[0]
    assert r["ticker"] == "ABC" and r["cik"] == "0000000001"
    assert set(r) == set(
        "cik ticker companyName form filingDate reportDate accessionNumber primaryDocument description items filingUrl indexUrl".split()
    )
    base = "https://www.sec.gov/Archives/edgar/data/1/000000000126000002/"
    assert r["filingUrl"] == base + "x.htm"
    assert r["indexUrl"] == base + "0000000001-26-000002-index.html"
    assert (
        json.loads(Path(".actor/output_schema.json").read_text())["properties"][
            "filings"
        ]["template"]
        == "{{links.apiDefaultDatasetUrl}}/items"
    )


@param(
    "paid,limit,charged,expected",
    [(False, True, 0, 3), (True, True, 1, 0), (True, False, 0, 0), (True, False, 1, 3)],
)
def test_payment(paid, limit, charged, expected, actor, sec):
    actor.is_at_home.return_value = True
    manager = actor.get_charging_manager.return_value
    manager.get_pricing_info.return_value.is_pay_per_event = paid
    manager.is_event_charge_limit_reached.return_value = limit
    actor.charge.return_value.charged_count = charged
    run(m.monitor(dict(tickers=["ABC"]), actor))
    assert actor.push_data.await_count == expected
    if paid and not limit:
        assert actor.charge.await_count == (expected or 1)
        assert actor.charge.await_args_list[0] == call(
            "filing-monitored", count=1, idempotency_key="filing-0000000001-26-000002"
        )
        assert (
            len(set(c.kwargs["idempotency_key"] for c in actor.charge.await_args_list))
            == actor.charge.await_count
        )
    else:
        actor.charge.assert_not_called()


@param("status", [429, 500, 502, 503, 504])
def test_retry(monkeypatch, status):
    sleep = AsyncMock()
    monkeypatch.setattr(m.asyncio, "sleep", sleep)
    monkeypatch.setattr(
        m,
        "request",
        Mock(
            side_effect=[
                m.HTTPError(m.TICKERS, status, "", {"Retry-After": "3"}, None),
                TimeoutError(),
                {},
            ]
        ),
    )
    assert run(m.fetch(m.TICKERS)) == {}
    assert sleep.await_args_list == list(map(call, [0.25, 3, 0.25, 2, 0.25]))


@param("status,count", [(403, 1), (404, 1), (503, 4)])
def test_stop(monkeypatch, status, count):
    monkeypatch.setattr(m.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(
        m, "request", Mock(side_effect=m.HTTPError(m.TICKERS, status, "", {}, None))
    )
    with pytest.raises(m.HTTPError):
        run(m.fetch(m.TICKERS))
    assert m.request.call_count == count


def test_headers(monkeypatch):
    def opener(req, timeout):
        assert (
            req.get_header("User-agent")
            == "RannyX-EDGAR-Monitor/1.0 (rxlee2017@gmail.com)"
        )
        assert timeout == 25
        return BytesIO(b"{}")

    monkeypatch.setattr(m, "urlopen", opener)
    assert m.request(m.TICKERS) == {}
