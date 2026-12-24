"""알림: 새로 생긴 큰 변화만, 한 번만, 실패하면 알리는지 가짜 자료로 확인한다."""
import io
import json
import re
import shutil
import subprocess
import urllib.error
from dataclasses import replace
from pathlib import Path

import pytest

from c2r import notify
from c2r.bigmoney import alerts, build, contracts, dilution
from c2r.collectors.http import HttpError
from test_bigmoney import Book, FakeClient, filing

ROOT = Path(__file__).resolve().parents[2]
DATA = sorted(p for p in (ROOT / "bigmoney" / "data").glob("*.json") if p.stem not in ("index", "status"))
PAGE = (ROOT / "bigmoney" / "index.html").read_text(encoding="utf-8")
URL = "https://www.sec.gov/Archives/edgar/data/1/%s/a.htm"


def sample(end="2026-09-30", label="FY2026 Q3", rev=(100e6, 95e6), op=(-10e6, -9e6), rpo=(50e6, 50e6), **on):
    ago = label.replace("2026", "2025")
    line = lambda v: dict(value=v[0], url=URL % "r", year_ago=dict(value=v[1]))
    return dict(ticker="AAA", period=dict(end=end), warnings=[], income=dict(revenue=line(rev), operating_income=line(op)),
                incoming=dict(rpo=dict(value=rpo[0])), events_after_period=[],
                last_year=dict(acquisitions=dict(value=None, big=None)),
                trend=[dict(label=ago, rpo=rpo[1], url=None), dict(label=label, rpo=rpo[0], url=URL % "r")],
                caution=dict(status="ok", earnings_drop=dict(on=on.get("drop", False)),
                             unpaid_or_stock=dict(on=on.get("stock", False), inventory=on.get("stock"), receivables=False)),
                dilution=dict(status=on.get("dil", "none")))


def event(day, items, accession, form="8-K"):
    return dict(date=day, filed=day, form=form, items=items, labels=[], url=URL % accession)


def told(d, seen, papers=None):
    return alerts.company(d, seen, "알파(AAA)", "https://app/", (papers or {}).__getitem__)[:2]


def test_first_sight_is_silent_then_only_news_is_told_once():
    d = sample(rev=(300e6, 100e6), stock=True)
    text, seen = told(d, None)
    assert text is None
    assert told(d, seen)[0] is None
    d["events_after_period"] = [event("2026-12-01", ["2.01", "2.03"], "one")]
    text, seen = told(d, seen)
    assert "12월 1일: 인수나 매각을 마쳤어요. 새 빚이 생겼어요" in text and "매출" not in text and "재고" not in text
    assert URL % "one" in text and "https://app/#AAA" in text and alerts.FOOT in text
    assert told(d, seen)[0] is None


def test_amendment_is_not_news_but_another_filing_is():
    d = sample()
    _, seen = told(d, None)
    d["events_after_period"] = [event("2026-12-01", ["2.01"], "one")]
    _, seen = told(d, seen)
    d["events_after_period"] = [event("2026-12-01", ["2.01"], "fix", "8-K/A")]
    assert told(d, seen)[0] is None
    d["events_after_period"] = [event("2026-12-01", ["2.01"], "two")]
    assert told(d, seen)[0]


STOCK = "<p>We are offering 5,000,000 shares of our common stock. Public offering price $10. The underwriters may buy more.</p>"
WARRANT = STOCK + "<p>and accompanying common warrants to purchase 5,000,000 shares</p>"
BOND = "<p>$500,000,000 5.25% senior notes due 2031. We are offering the notes.</p>"
SELLER = "<p>424B5 The selling stockholders may offer up to 100 shares of common stock.</p>"


def test_share_issues_are_told_by_kind_and_once_per_deal():
    d = sample()
    _, seen = told(d, None)
    d["events_after_period"] = [event("2026-12-01", ["424B"], "one", "424B5")]
    text, seen = told(d, seen, {URL % "one": STOCK})
    assert "12월 1일: 새 주식을 팔아요(유상증자)" in text and "워런트" not in text and URL % "one" in text
    d["events_after_period"].insert(0, event("2026-12-03", ["424B"], "two", "424B5"))
    text, seen = told(d, seen, {URL % "two": WARRANT})      # 같은 발행의 확정안에 워런트가 더해졌다
    assert "12월 3일: 주식을 정한 값에 살 권리(워런트)를 줘요" in text and "유상증자" not in text
    d["events_after_period"].insert(0, event("2026-12-05", ["424B"], "three", "424B5"))
    text, seen = told(d, seen, {URL % "three": WARRANT})
    assert text is None
    d["events_after_period"].insert(0, event("2026-12-20", ["424B"], "four", "424B5"))
    assert "유상증자" in told(d, seen, {URL % "four": STOCK})[0]


def test_bonds_and_holders_selling_are_quiet_but_second_paper_of_the_day_is_read():
    d = sample()
    _, seen = told(d, None)
    d["events_after_period"] = [event("2026-12-01", ["424B"], "bond", "424B5"), event("2026-12-02", ["424B"], "sell", "424B5")]
    papers = {URL % "bond": BOND, URL % "sell": SELLER, URL % "stock": STOCK}
    assert told(d, seen, papers)[0] is None
    d["events_after_period"][0]["others"] = [URL % "stock"]
    assert "유상증자" in told(d, seen, papers)[0]


def test_private_share_issue_without_known_kind_is_still_told():
    d = sample()
    _, seen = told(d, None)
    d["events_after_period"] = [event("2026-12-01", ["3.02"], "deal")]
    text, seen = told(d, seen, {URL % "deal": "<p>Item 3.02 The shares were issued as consideration for the acquisition.</p>"})
    assert "새 주식을 따로 내줬거나 내주기로 했어요" in text
    assert told(d, seen)[0] is None


def test_unreadable_issue_paper_is_reported_and_tried_again(root):
    ok = Book().g
    go(root, Client(ok), "2026-12-01")
    c = Client(ok, [("424B5", "2026-12-02", "")])
    assert "공시 원문을 열지 못했어요" in go(root, c, "2026-12-02")[1][0]
    c.get_text = lambda url, ttl=None: STOCK
    got = go(root, c, "2026-12-03")[1]
    assert len(got) == 2 and "유상증자" in got[0] and "다시 정상" in got[1]
    assert go(root, c, "2026-12-04")[1] == []


def test_new_quarter_numbers():
    _, seen = told(sample(), None)
    assert told(sample("2026-12-31", "FY2026 Q4"), seen)[0] is None       # 크게 안 달라졌으면 조용히
    text, seen2 = told(sample("2026-12-31", "FY2026 Q4", rev=(159e6, 100e6), op=(5e6, -20e6), rpo=(40e6, 100e6)), seen)
    assert "매출 1억 5천만 달러" not in text and "매출 1억 6천만 달러, 1년 전의 1.6배" in text
    assert "영업이익 500만 달러로 바뀜 (1년 전에는 손실 2,000만 달러)" in text
    assert "4,000만 달러, 1년 전의 40% 수준" in text
    assert told(sample("2026-12-31", "FY2026 Q4", rev=(160e6, 100e6), op=(5e6, -20e6), rpo=(40e6, 100e6)), seen2)[0] is None


def test_growth_after_buying_a_company_is_explained():
    _, seen = told(sample(), None)
    d = sample("2026-12-31", "FY2026 Q4", rev=(300e6, 100e6))
    assert "산 회사 몫" not in told(d, seen)[0]
    d["last_year"]["acquisitions"] = dict(value=1e9, big=True)
    assert "산 회사 몫" in told(d, seen)[0]


def test_flag_is_told_when_it_turns_on_not_while_it_stays():
    _, seen = told(sample(), None)
    text, seen = told(sample("2026-12-31", "FY2026 Q4", stock=True, dil="caution"), seen)
    assert "재고 부담" in text and "지분 희석 가능성" in text and "외상" not in text
    assert told(sample("2027-03-31", "FY2027 Q1", stock=None, dil="unknown"), seen)[0] is None
    _, seen = told(sample("2027-03-31", "FY2027 Q1", stock=None, dil="unknown"), seen)
    assert told(sample("2027-06-30", "FY2027 Q2", stock=True, dil="caution"), seen)[0] is None      # 모름은 꺼짐이 아니다
    _, seen = told(sample("2027-06-30", "FY2027 Q2"), seen)
    assert told(sample("2027-09-30", "FY2027 Q3", stock=True), seen)[0]


def test_no_advice_or_probability_words():
    d = sample("2026-12-31", "FY2026 Q4", rev=(300e6, 100e6), stock=True, drop=True, dil="caution")
    text = told(d, told(sample(), None)[1])[0]
    assert not re.search(r"사세요|파세요|매수|매도|추천|목표가|확률", text)


def test_wording_numbers_match_page():
    for key, numbers in (("earnings_drop", ("47", "53", "22")), ("unpaid_or_stock", ("30", "70", "19"))):
        odds = re.search(r"\{key:'%s'.*?odds:'([^']+)'" % key, PAGE, re.S)[1]
        assert all(n + "곳" in odds and n + "곳" in alerts.ODDS[key] for n in numbers)
    assert "10번 중 4번만 실제로 일어났어요. 6번은 헛경고" in PAGE
    ko = dict(re.findall(r"(\w+):'([^']+)'", re.search(r"const KO = \{(.*?)\};", PAGE)[1]))
    assert ko == build.load(ROOT / "contract-tracker")["names"]


@pytest.mark.skipif(not shutil.which("node"), reason="node 없음")
def test_big_change_rule_is_the_same_as_the_page():
    """화면의 함수를 그대로 꺼내 실제 자료와 경계 값으로 돌려 비교한다."""
    pick = lambda head: re.search(r"^function %s\(.*?^\}" % head, PAGE, re.S | re.M)[0]
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in DATA]
    for now, old in ((150e6, 100e6), (149e6, 100e6), (50e6, 100e6), (51e6, 100e6), (0, 100e6), (5e6, 0), (None, 5e6),
                     (-200e6, -100e6), (-50e6, -100e6), (1e6, -1e6)):
        rows.append({**sample(rev=(now, old), op=(now, old), rpo=(now, old)), "affordability": {"changed_after_period": False}})
    script = "\n".join([re.search(r"^const has = .*$", PAGE, re.M)[0], re.search(r"^const jumped = .*$", PAGE, re.M)[0],
                        re.search(r"^const comma = .*$", PAGE, re.M)[0], pick("money"), pick("yearAgoRow"), pick("bigChanges"),
                        "const x = JSON.parse(require('fs').readFileSync(0));",
                        "console.log(JSON.stringify([x.d.map(bigChanges), x.m.map(money)]))"])
    amounts = [0, 5, 9999, 10000, 123456, 99994999, 99995000, 154999999, 155000000, 2.5e9, 123456789012, -43748500]
    out = subprocess.run(["node", "-e", script], input=json.dumps(dict(d=rows, m=amounts)), capture_output=True, text=True, check=True)
    page, texts = json.loads(out.stdout)
    name = {"매출": "revenue", "영업손실": "operating_income", "영업이익": "operating_income", "남은 일감": "rpo", "분기 뒤 인수나 새 빚": "deals"}
    for d, want in zip(rows, page):
        assert set(alerts.big_numbers(d)) | ({"deals"} if alerts.deals(d) else set()) == {name[w] for w in want}
    assert [alerts.money(a) for a in amounts] == texts


# ---- 갱신부터 보내기까지 ----

class Client(FakeClient):
    def __init__(self, facts, filings=()):
        super().__init__(facts)
        self.more = filings

    def get_json(self, url, ttl=None):
        if self.facts is None:
            raise HttpError("HTTP 503: " + url, 503)
        d = super().get_json(url, ttl)
        if "submissions" in url:
            r = d["filings"]["recent"]
            for form, day, items in self.more:
                for k, v in dict(accessionNumber=f"0000000001-26-{int(day[-2:]):06d}", form=form, filingDate=day, reportDate=day,
                                 primaryDocument="b.htm", acceptanceDateTime=day + "T21:00:00Z", items=items).items():
                    r.setdefault(k, [""]).append(v)
        return d


    def get_text(self, url, ttl=None):
        raise HttpError("HTTP 503: " + url, 503)


class Box:
    def __init__(self, fail_at=None):
        self.got, self.fail_at = [], fail_at

    def send(self, text):
        if len(self.got) == self.fail_at:
            raise notify.NotifyError("끊김")
        self.got.append(text)


@pytest.fixture
def root(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "outflow.yaml").write_text(
        "out_dir: out\nalert_state: data/a.json\nbig_pct_of_assets: 0.1\nquarters: 8\ncompanies:\n  - {ticker: AAA, ko: 알파}\n",
        encoding="utf-8")
    return tmp_path


def go(root, client, day, box=None):
    failed = alerts.update(root, client, log=lambda m: None, now=f"{day}T00:00:00Z")
    box = box or Box()
    alerts.send(root, box)
    return failed, box.got


def test_end_to_end_once_and_resume(root):
    ok = Book().g
    deal = Client(ok, [("8-K", "2026-12-20", "2.03")])
    assert go(root, Client(ok), "2026-12-19") == ({}, [])
    alerts.update(root, deal, log=lambda m: None, now="2026-12-20T00:00:00Z")
    with pytest.raises(notify.NotifyError):
        alerts.send(root, Box(fail_at=0))
    _, got = go(root, deal, "2026-12-21")           # 못 보낸 글은 남아 있다가 한 번만 간다
    assert len(got) == 1 and "12월 20일: 새 빚이 생겼어요" in got[0] and "알파(AAA)" in got[0]
    assert go(root, deal, "2026-12-22")[1] == []


def test_failure_is_told_once_then_weekly_then_solved(root):
    ok, bad = Client(Book().g), Client(None)
    go(root, ok, "2026-12-01")
    failed, got = go(root, bad, "2026-12-02")
    assert failed == {"AAA": "SEC에서 자료를 받지 못했어요"} and "알파(AAA)" in got[0] and "http" not in got[0]
    assert go(root, bad, "2026-12-03")[1] == [] and go(root, bad, "2026-12-08")[1] == []
    assert len(go(root, bad, "2026-12-09")[1]) == 1 and go(root, bad, "2026-12-10")[1] == []
    assert json.loads((root / "out" / "status.json").read_text())["checked_at"].startswith("2026-12-01")     # 확인 못 한 날은 안 적는다
    assert go(root, ok, "2026-12-11")[1] == ["[큰돈 추적] 다시 정상이에요: 알파(AAA)"]
    assert go(root, ok, "2026-12-12")[1] == []


def test_nothing_new_changes_no_file_the_same_day(root):
    c = Client(Book().g)
    go(root, c, "2026-12-01")
    before = {p: p.read_bytes() for p in root.rglob("*.json")}
    alerts.update(root, c, log=lambda m: None, now="2026-12-01T13:00:00Z")
    assert before == {p: p.read_bytes() for p in root.rglob("*.json")}


def test_new_report_missing_from_numbers_is_told_after_days(root):
    c = Client(Book().g)
    go(root, c, "2027-01-02")
    c.more = [("10-Q", "2026-12-31", "")]
    assert go(root, c, "2027-01-03")[1] == [] and go(root, c, "2027-01-07")[1] == []
    assert "SEC 숫자 자료에 아직 없어요" in go(root, c, "2027-01-08")[1][0]
    assert go(root, c, "2027-01-09")[1] == []


def test_older_data_never_replaces_newer(root):
    go(root, Client(Book().g), "2026-12-01")
    p = root / "out" / "AAA.json"
    p.write_text(p.read_text(encoding="utf-8").replace('"end": "2026-09-30"', '"end": "2026-12-31"'), encoding="utf-8")
    before = p.read_bytes()
    failed, got = go(root, Client(Book().g), "2026-12-02")
    assert "옛것" in failed["AAA"] and p.read_bytes() == before and len(got) == 1


def test_broken_state_stops_instead_of_forgetting(root):
    (root / "data").mkdir()
    (root / "data" / "a.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        alerts.update(root, Client(Book().g), log=lambda m: None)


def test_expired_hand_notes():
    d = sample("2026-12-31")
    assert alerts.expired_notes(d, "2026-09-30", None) == "2026-09-30"
    assert alerts.expired_notes(d, None, "2026-12-31") is None
    assert {"RKLB", "KTOS"} <= set(alerts._page_periods(ROOT / "contract-tracker"))


def test_shelf_registration_is_read_from_filings():
    q = filing("10-Q", "2026-11-05", [])
    q = q.__class__(**{**q.__dict__, "report_date": "2026-09-30"})
    assert dilution.from_filings([q, filing("S-3ASR", "2024-01-01", [])], "2026-09-30")["s3_within_3y"] is True
    for rows in ([q], [q, filing("S-3", "2023-11-01", [])], [q, filing("S-3", "2026-12-01", [])], [filing("S-3", "2026-01-01", [])]):
        assert dilution.from_filings(rows, "2026-09-30") is None


# ---- 텔레그램 ----

def test_off_by_default_and_missing_values_are_an_error():
    assert isinstance(notify.from_env({}), notify.Console)
    assert isinstance(notify.from_env({"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}), notify.Console)
    with pytest.raises(notify.NotifyError):
        notify.from_env({"NOTIFY_ENABLED": "true", "TELEGRAM_BOT_TOKEN": "t"})


def test_telegram_request_split_retry_and_no_token_in_errors(monkeypatch):
    sent, codes = [], [500, 200, 200, 401]

    def fake(req, timeout):
        code = codes.pop(0)
        if code != 200:
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO())
        sent.append(json.loads(req.data)["text"])
        return io.BytesIO(b"{}")

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake)
    bot = notify.Telegram("SECRET", "1", wait=0)
    text = "\n".join(["가" * 99] * 50)
    bot.send(text)
    assert len(sent) == 2 and "\n".join(sent) == text and max(map(len, sent)) <= 4096
    with pytest.raises(notify.NotifyError) as e:
        bot.send("a")
    assert "SECRET" not in str(e.value) and e.value.__suppress_context__


@pytest.mark.parametrize("text, value", [
    ("The contract with SDA has a total value of $816 million, which includes options totaling $10 million.", 816e6),
    ("Meta has initially committed to pay the Company up to approximately $14.2 billion through 2031.", 14.2e9),
    ("The lease provides for approximately $5.4 billion in base-term contracted revenue.", 5.4e9),
    ("Jane Street signs $6 billion AI cloud agreement with CoreWeave.", 6e9),
    ("The lease brings total contracted lease revenue to approximately $11 billion.", None),
    ("The Company entered into a credit agreement for loans of up to $2.0 billion.", None),
    ("The Company entered into an agreement to acquire Beta for $900 million.", None),
    ("The Company signed a $90 million CHIPS incentives award agreement.", None),
    ("NASA awarded the Company a $5 million contract.", None),
])
def test_customer_contract_sentences(text, value):
    found = contracts.customer_deal(text, 40e6)
    assert (found and found[0]) == value


def deals(monkeypatch, filings, papers, seen, today="2026-12-10", broken=()):
    class Client:
        def get_text(self, url):
            if url in broken:
                raise HttpError("404", 404)
            return papers[url]
    monkeypatch.setattr(alerts, "list_documents", lambda c, x: [dict(kind="PRIMARY", name="a.htm", url=x.primary_url)])
    news, record, unread = alerts.new_deals(sample(), filings, seen, Client(), today)
    return [t for t, _ in news], record, unread


def test_big_contract_is_told_once_and_retried_when_unreadable(monkeypatch):
    x = lambda day, items, n: replace(filing("8-K", day, items, n), primary_doc=n + ".htm")
    a, b, c, e, m = (x("2026-12-01", ["7.01"], "a"), x("2026-12-03", ["8.01"], "b"), x("2026-12-04", ["1.01"], "c"),
                     x("2026-12-05", ["2.02", "7.01"], "e"), x("2026-12-06", ["1.01"], "m"))
    win = "<p>Alpha signs $600 million cloud agreement with Beta.</p>"
    papers = {a.primary_url: win, b.primary_url: win, e.primary_url: win,
              c.primary_url: "<p>Item 1.01 Entry. Underwriting Agreement with banks.</p>",
              m.primary_url: "<p>Item 1.01 Entry. Agreement and Plan of Merger.</p>"}
    news, first, _ = deals(monkeypatch, [a], papers, None, "2026-12-01")
    assert news == [] and first["deals_to"] == "2026-12-01"
    seen = dict(first, keys=[])
    news, record, unread = deals(monkeypatch, [a, b, c, e, m], papers, seen, broken=[a.primary_url])
    assert unread == [a.primary_url] and record["deals_to"] == "2026-12-01"
    assert len(news) == 2 and "12월 3일: 6억 달러 규모의 계약을 따냈다고 알렸어요" in news[0] and "1.5배" in news[0] and "사거나 합치기" in news[1]
    seen = dict(record, keys=sorted(record["keys"]))
    news, record, unread = deals(monkeypatch, [a, b, c, e, m], papers, seen)
    assert news == [] and unread == []      # 같은 금액이라 같은 계약으로 본다
