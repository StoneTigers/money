import json
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from c2r.collectors import baseline, filing_text as ft, press, sec, xbrl
from c2r.collectors import http as chttp

FIX = Path(__file__).parent / "fixtures"
UA = "test-client admin@example.com"


def load(name):
    return (FIX / name).read_text(encoding="utf-8")


FACTS = json.loads(load("rklb_companyfacts.json"))


# ---------------- http

class _Resp:
    headers = {}

    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake(monkeypatch, outcomes):
    calls, sleeps = [], []

    def urlopen(req, timeout):
        calls.append(req.full_url)
        got = outcomes.pop(0)
        if isinstance(got, int):
            headers = Message()
            headers["Retry-After"] = "7"
            raise urllib.error.HTTPError(req.full_url, got, "x", headers, None)
        return _Resp(got)
    monkeypatch.setattr(chttp.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(chttp.time, "sleep", sleeps.append)
    return calls, sleeps


@pytest.mark.parametrize("ua,rps", [("", 5), ("no-contact", 5), (UA, 6), (UA, 0)])
def test_client_rejects_bad_settings(ua, rps):
    with pytest.raises(ValueError):
        chttp.HttpClient(ua, max_rps=rps)


def test_cache_ttl(monkeypatch, tmp_path):
    calls, _ = _fake(monkeypatch, [b"one", b"two"])
    client = chttp.HttpClient(UA, cache_dir=tmp_path)
    assert client.get("https://x/a") == b"one"
    assert client.get("https://x/a") == b"one"
    assert client.get("https://x/a", ttl=100) == b"one"
    assert client.get("https://x/a", ttl=0) == b"two"
    assert len(calls) == 2
    assert not list(tmp_path.glob("*.tmp"))


def test_retry_then_errors(monkeypatch):
    calls, sleeps = _fake(monkeypatch, [429, 503, b"ok", 404, 403])
    client = chttp.HttpClient(UA)
    assert client.get("https://x/a") == b"ok"
    assert max(sleeps) >= 7  # Retry-After
    with pytest.raises(chttp.NotFound):
        client.get("https://x/b")
    with pytest.raises(chttp.HttpError) as e:
        client.get("https://x/c")
    assert e.value.status == 403 and len(calls) == 5
    assert UA not in str(e.value)


# ---------------- sec

class FakeClient:
    """SEC 주소를 fixtures 파일로 바꿔 준다."""

    def get_json(self, url, ttl=None):
        if "/submissions/" in url:
            return json.loads(load("rklb_submissions.json"))
        if "companyfacts" in url:
            return FACTS
        if "000181999426000073" in url:
            return {"directory": {"item": [{"name": "rklb-11092026ex991.htm"}, {"name": "R1.htm"}]}}
        return {"directory": {"item": []}}

    def get_text(self, url, ttl=None):
        if url.endswith("ex991.htm"):
            return load("rklb_ex991.htm")
        if url.endswith("rklb-20260930.htm"):
            return load("rklb_10q.htm")
        return "<html></html>"


def test_list_filings_and_older_files():
    got = sec.list_filings(FakeClient(), "RKLB", "1819994", "2026-11-01", {"10-Q", "8-K"})
    assert [f.accepted for f in got] == sorted((f.accepted for f in got), reverse=True)
    q = next(f for f in got if f.form == "10-Q")
    er = next(f for f in got if "2.02" in f.items)
    assert er.accepted == "2026-11-09T21:06:21Z"
    assert q.primary_url.endswith("/1819994/000181999426000074/rklb-20260930.htm")

    class Older:
        def get_json(self, url, ttl=None):
            block = {"accessionNumber": ["0-1"], "form": ["10-K"], "filingDate": ["2020-03-01"],
                     "acceptanceDateTime": ["2020-03-01T21:00:00.000Z"], "items": [""],
                     "reportDate": ["2019-12-31"], "primaryDocument": ["a.htm"]}
            if url.endswith("old.json"):
                return block
            return {"filings": {"recent": {}, "files": [{"name": "old.json", "filingTo": "2020-12-31"}]}}

    assert len(sec.list_filings(Older(), "X", "1", "2019-01-01", {"10-K"})) == 1
    assert sec.list_filings(Older(), "X", "1", "2021-01-01", {"10-K"}) == []


@pytest.mark.parametrize("name,ex99", [
    ("rklb-ex99_1.htm", True), ("ionq-ex99_1.htm", True), ("d10479dex991.htm", True),
    ("coreweave3q26earningspress.htm", True), ("exhibit99.htm", True),
    ("rklb-20261109.htm", False), ("ionq-ex10_1.htm", False), ("R1.htm", False)])
def test_ex99_names(name, ex99):
    assert bool(sec.EX99_NAME.search(name)) is ex99


def test_html_to_text():
    html = ("<div style='display:none'><ix:header><ix:hidden>SECRET</ix:hidden></ix:header></div>"
            "<style>p{}</style><p>A&amp;B\n C</p><table><tr><td><p>Revenue</p></td><td>$</td>"
            "<td></td><td>267,834</td></tr></table>")
    assert sec.html_to_text(html) == "A&B C\nRevenue | $ | 267,834"


# ---------------- xbrl

def test_quarter_and_q4_derivation():
    q3 = xbrl.lookup(FACTS, "revenue", "2026-09-30", "2026-12-01")
    assert q3["value"] == 267834000 and not q3["derived"]
    q4 = xbrl.lookup(FACTS, "revenue", "2025-12-31", "2026-02-26")
    assert q4["value"] == 179652000 and q4["derived"]
    assert xbrl.lookup(FACTS, "revenue_ltm", "2026-09-30", "2026-11-09")["value"] == 881900000


def test_point_in_time():
    assert xbrl.lookup(FACTS, "rpo", "2026-09-30", "2026-11-08") is None
    assert xbrl.lookup(FACTS, "rpo", "2026-09-30", "2026-11-09T21:15:53Z")["value"] == 3572965000
    facts = {"facts": {"us-gaap": {"RevenueRemainingPerformanceObligation": {"units": {"USD": [
        {"end": "2025-03-31", "val": 100, "filed": "2025-05-01", "accn": "a", "form": "10-Q"},
        {"end": "2025-03-31", "val": 90, "filed": "2026-05-01", "accn": "b", "form": "10-Q"}]}}}}}
    assert xbrl.lookup(facts, "rpo", "2025-03-31", "2026-12-31")["value"] == 100


def test_tag_chosen_per_date():
    def tag(end):
        return {"units": {"USD": [{"end": end, "val": 5, "filed": end, "accn": end, "form": "10-Q"}]}}
    facts = {"facts": {"us-gaap": {"DeferredRevenueCurrent": tag("2026-06-30"),
                                   "ContractWithCustomerLiabilityCurrent": tag("2026-09-30"),
                                   "ContractWithCustomerLiability": tag("2025-12-31")}}}
    get = lambda end: xbrl.lookup(facts, "deferred_rev_current", end, "2027-01-01")
    assert get("2026-06-30")["tag"] == "DeferredRevenueCurrent"
    assert get("2026-09-30")["tag"] == "ContractWithCustomerLiabilityCurrent"
    assert get("2025-12-31") is None  # 합계만 있으면 유동/비유동을 추측하지 않는다


# ---------------- filing_text

def test_pct_phrasings():
    rklb = ("Remaining backlog totaled $ 3,572,965 as of September 30, 2026, of which approximately "
            "33 % is expected to be recognized within 12 months, with the remaining 67% beyond 12 months.")
    ionq = ("The Company expects approximately 50% of the remaining performance obligations to be "
            "recognized as revenue within the next twelve months.")
    crwv = ("As of September 30, 2026, the Company had $132.3 billion of unsatisfied RPO, of which 36% "
            "was expected to be recognized over the initial 24 months ending September 30, 2028.")
    assert ft.rpo_12m_pct(rklb, "2026-09-30")[0] == 0.33
    assert ft.rpo_12m_pct(rklb, "2026-06-30") is None
    assert ft.rpo_12m_pct(ionq)[0] == 0.5
    assert ft.rpo_12m_pct(crwv) is None
    assert ft.rpo_amount(crwv)[0] == 132_300_000_000


def test_backlog_scale_and_quote():
    text = "(in thousands)\nRemaining backlog totaled $3,572,965 as of September 30, 2026."
    value, quote, _ = ft.backlog_amount(text, "2026-09-30")
    assert value == 3_572_965_000 and quote in text
    assert ft.backlog_amount("Remaining backlog totaled $3,572,965.") is None  # 단위를 모름
    two = ("Revenue backlog was $25.9 billion as of March 31, 2025. "
           "Revenue backlog includes RPO of $14.7 billion.")
    assert ft.backlog_amount(two)[0] == 25_900_000_000
    assert ft.backlog_amount("Backlog was $1 billion. Backlog was $2 billion.") is None


def test_guidance():
    ionq = ("For the full year 2026, IonQ expects revenue to be between $225 million and $245 million, "
            "with between $48 million and $51 million for the first quarter")
    assert ft.next_quarter_guidance(ionq, 1, 2026)[0] == (48_000_000, 51_000_000)
    assert ft.full_year_guidance(ionq, 2026)[0] == (225_000_000, 245_000_000)
    assert ft.next_quarter_guidance(ionq, 2) is None
    title = "Raises Full Year Revenue Guidance to $505 to $515 Million"
    assert ft.full_year_guidance(title)[0] == (505_000_000, 515_000_000)
    other = ("For the fourth quarter of 2026, we expect:\nAdjusted EBITDA loss of between $14 million "
             "and $20 million.\nWe are raising our annualized run-rate revenue guidance to $20 billion "
             "to $21 billion.")
    assert ft.next_quarter_guidance(other) is None and ft.full_year_guidance(other) is None


def test_guidance_in_tables_and_loose_sentences():
    M = 10**6
    nq = lambda text, q, y, rev, end=None: (ft.next_quarter_guidance(text, q, y, end, rev * M) or [None])[0]
    kratos = ("Our fourth quarter and full year 2023 guidance ranges are as follows:\nCurrent Guidance Range\n$M | Q423 | FY23\n"
              "Revenues | $237 - $257 | $1,000 - $1,020\n(in millions)")
    assert nq(kratos, 4, 2023, 274) == (237 * M, 257 * M)
    c3 = "guidance for the third quarter:\n(in millions) | Third Quarter Fiscal 2026 Guidance | Full Year Fiscal 2026 Guidance\nTotal revenue | $72.0 - $80.0 | $289.5 - $309.5"
    assert nq(c3, 3, 2026, 75) == (72 * M, 80 * M) and nq(c3, 4, 2026, 75) is None
    planet = ("For the fourth quarter of fiscal year 2024, ending January 31, 2024, Planet expects revenue to be in the range of approximately "
              "$56 million to $59 million")
    assert nq(planet, 4, 2024, 55) == (56 * M, 59 * M) and nq(planet, 1, 2025, 55) is None
    spire = "The Company expects revenue to be in a range of $19.5 million to $21.5 million for the quarter ending September 30, 2025."
    assert nq(spire, 3, 2025, 19, "2025-09-30") == (19_500_000, 21_500_000) and nq(spire, 4, 2025, 19, "2025-12-31") is None
    actual = "Three Months Ended | Q4 2025 | Q4 2024\nRevenue | $ | 81.2 | $ | 84.4"
    assert nq(actual, 4, 2025, 80) is None  # 실적표는 전망이 아니다
    redwire = "For the full year ended December 31, 2024, Redwire affirms that it is forecasting revenues of $310 million."
    assert ft.full_year_guidance(redwire, 2024, 234 * M, 68 * M)[0] == (310 * M, 310 * M)
    assert ft.full_year_guidance(redwire, 2024) is None


def test_release_revenue_takes_the_quarter_and_the_right_unit():
    year_first = ("(In thousands)\nYear Ended December 31, | 2024 | 2023\nRevenues | $ | 198,548 | $ | 209,921\n" + "x" * 80 +
                  "\nThree Months Ended December 31, | 2024 | 2023\nRevenues | $ | 47,381 | $ | 51,892")
    assert ft.release_revenue(year_first)[0] == 47_381_000
    side = "RESULTS FOR THE THREE AND NINE MONTHS ENDED\n" + "x" * 80 + "\n(in thousands)\nThree Months Ended | Nine Months Ended\nRevenues | $ | 67,661 | $ | 63,057 | $ | 184,601"
    assert ft.release_revenue(side)[0] == 67_661_000
    wrong_unit = "Outlook in millions\nThree Months Ended September 30, | Nine Months Ended September 30,\nRevenues | $ | 33,988 | $ | 40,651"
    assert ft.release_revenue(wrong_unit, 38_000_000)[0] == 33_988_000
    assert ft.release_revenue("Three Months Ended\nRevenue | $ | 14.5 | $ | 15.5\n", 900_000_000) is None


def test_short_term_expedient():
    used = ("We do not disclose remaining performance obligations for contracts with an original "
            "expected duration of one year or less.")
    assert ft.rpo_excludes_short_term(used)[0] == 1
    assert ft.rpo_excludes_short_term("Revenue grew.") is None


# ---------------- baseline

def test_build_baselines():
    calendar, rows = baseline.build_baselines(FakeClient(), "RKLB", "1819994", quarters=8)
    assert [c["fiscal_quarter"] for c in calendar][-2:] == ["2026Q3", "2026Q4"]
    assert calendar[-1]["is_estimated"] == 1 and calendar[-1]["period_end"] == "2026-12-31"
    v1, v2 = [r for r in rows if r["fiscal_quarter"] == "2026Q3"]
    assert (v1["version"], v2["version"]) == (1, 2)
    assert v1["filing_or_pub_date"] == "2026-11-09T21:06:21Z"
    assert v1["revenue"] == 267834000 and v1["rpo"] is None and v1["backlog"] == 3_570_000_000
    assert (v1["guidance_quarter"], v1["guidance_low"], v1["guidance_mid"], v1["guidance_high"]) == (
        "2026Q4", 270_000_000, 280_000_000, 290_000_000)
    assert v2["rpo"] == v2["backlog"] == 3572965000 and v2["backlog_equals_rpo"] == 1
    assert v2["rpo_12m_pct"] == 0.33 and v2["review_status"] == "PENDING_REVIEW"
    assert v2["recorded_at"] is None and "baseline_id" not in v2
    sources = json.loads(v2["field_sources"])
    assert sources["rpo"]["doc_id"] == "sec:0001819994-26-000074:companyfacts"
    old = [r for r in rows if r["fiscal_quarter"] == "2025Q1"]
    assert old[-1]["revenue"] == 122569000 and old[-1]["review_status"] == "AUTO_XBRL"


def test_columns_match_schema():
    schema = (Path(__file__).parents[1] / "src/c2r/store/schema.sql").read_text(encoding="utf-8")
    block = schema.split("CREATE TABLE earnings_baselines (")[1].split("\n);")[0]
    columns = {line.split()[0] for line in block.splitlines() if line.startswith("  ")
               and line.split()[0].islower()}
    _, rows = baseline.build_baselines(FakeClient(), "RKLB", "1819994", quarters=2)
    assert set(rows[0]) == columns - {"baseline_id"}


# ---------------- press

def test_feeds():
    rss = press.parse_feed((FIX / "rss.xml").read_bytes())
    assert [i["title"] for i in rss] == ["Company wins contract", "Bad date"]
    assert rss[0]["published"] == "2026-11-09T21:05:00Z" and rss[1]["published"] is None
    atom = press.parse_feed((FIX / "atom.xml").read_bytes())
    assert atom[0]["url"] == "https://example.com/c" and atom[0]["published"] == "2026-11-09T21:05:00Z"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_feed_rejects_entities(encoding):
    bad = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><rss>&a;</rss>'
    with pytest.raises(ValueError):
        press.parse_feed(bad.encode(encoding))
