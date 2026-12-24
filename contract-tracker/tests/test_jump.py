"""실적 급증: 새 보고서를 낸 회사만 고치고, 새로 뛴 회사만 한 번 알리는지 가짜 자료로 확인한다."""
import json
from pathlib import Path

import pytest

from c2r.bigmoney import alerts
from c2r.collectors.http import HttpError
from c2r.config import ConfigError
from c2r.jump import calc, run

ROOT = Path(__file__).resolve().parents[2]
ENDS = ["03-31", "06-30", "09-30", "12-31"]
STARTS = ["01-01", "04-01", "07-01", "10-01"]


def book(revenue, profit, until=2026 * 4 + 2, extra=None):
    """2023년 1분기부터 until 분기까지. revenue, profit: 분기 번호를 받아 값을 돌려주는 함수."""
    tags = {t: [] for t in ("Revenues", "OperatingIncomeLoss", "NetIncomeLoss", "NetCashProvidedByUsedInOperatingActivities", *(extra or {}))}
    for n in range(2023 * 4, until + 1):
        y, q = divmod(n, 4)
        filed = f"{y + (q == 3)}-{['05', '08', '11', '02'][q]}-05"
        vals = dict(Revenues=revenue(n), OperatingIncomeLoss=profit(n), NetIncomeLoss=profit(n) * .8,
                    NetCashProvidedByUsedInOperatingActivities=profit(n), **{t: f(n) for t, f in (extra or {}).items()})
        for t, v in vals.items():
            if v is not None:
                tags[t].append(dict(start=f"{y}-{STARTS[q]}", end=f"{y}-{ENDS[q]}", val=v, filed=filed, form="10-Q", accn="a"))
    return {"facts": {"us-gaap": {t: {"units": {"USD": rows}} for t, rows in tags.items()}}}


NOW = 2026 * 4 + 3          # 2026년 4분기
flat = lambda until: book(lambda n: 1e9, lambda n: 1e8, until)
surge = lambda until: book(lambda n: 2e9 if n >= NOW else 1e9, lambda n: 7e8 if n >= NOW else 1e8, until)


class Client:
    def __init__(self, facts, days):
        self.facts, self.days, self.asked = facts, days, []

    def get_json(self, url, ttl=None):
        if "daily-index" in url:
            if "/2027/QTR1/" not in url:
                return {"directory": {"item": []}}
            return {"directory": {"item": [{"name": f"form.{d.replace('-', '')}.idx"} for d in self.days] + [{"name": "company.20270205.idx"}]}}
        number = int(url[-15:-5])
        self.asked.append(number)
        if self.facts[number] is None:
            raise HttpError("HTTP 503", 503)
        return self.facts[number]

    def get_text(self, url, ttl=None):
        d = url[-12:-4]
        head = "Form Type   Company Name  CIK  Date Filed  File Name\n-----\n"
        return head + "".join(f"{form:<17}Some Co 10 Inc{'':<40}{number}     {d}    edgar/data/{number}/0000000001-27-{number:06d}.txt   \n"
                              for form, number in self.days[f"{d[:4]}-{d[4:6]}-{d[6:]}"])


@pytest.fixture
def root(tmp_path, monkeypatch):
    top = tmp_path / "tool"
    (top / "config").mkdir(parents=True)
    (top / "config" / "outflow.yaml").write_text("alert_state: data/a.json\napp_url: https://app/\n", encoding="utf-8")
    (top / "config" / "one.json").write_text("{}", encoding="utf-8")
    (top / "config" / "jump.yaml").write_text(
        "page_data: ../page.json\nstate: data/j.json\noneoffs: config/one.json\nlens_page: ../lens.html\nlens_cik: ../cik.json\n"
        "app_url: https://app/jump/\nby_hand: [HAND]\nold_cik: {}\nnames: {}\nsectors: {}\n", encoding="utf-8")
    rows = [dict(tk=t, ko=k, sec="기술", url=f"https://www.sec.gov/Archives/edgar/data/{n}/1/a.htm", Q=[])
            for t, k, n in (("AAA", "알파", 1), ("BBB", "베타", 2), ("HAND", "손", 3))]
    (tmp_path / "lens.html").write_text(f'<script type="application/json" id="d500">{json.dumps(rows)}</script>', encoding="utf-8")
    (tmp_path / "cik.json").write_text("{}", encoding="utf-8")
    rates = {a + b: [50, 100] for a in ("5", "10", "20") for b in ("강함", "보통", "약함")}
    (tmp_path / "page.json").write_text(json.dumps(dict(rows=[], look=[], rates=rates)), encoding="utf-8")
    return top


def go(root, client, day, monkeypatch=None, **kw):
    news = run.update(root, client, log=lambda m: None, now=day + "T03:00:00Z", **kw)
    path = root / "data" / "a.json"
    queue = json.loads(path.read_text(encoding="utf-8"))["queue"] if path.exists() else []
    if path.exists():
        path.unlink()
    return [r["tk"] for r in news], queue


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(run, "now_utc", lambda: "2027-02-20T00:00:00Z")


def test_only_reporting_company_is_fetched_and_new_surge_is_told_once(root):
    first = Client({1: surge(NOW - 1), 2: flat(NOW - 1)}, {"2027-02-04": []})
    assert go(root, first, "2027-02-04", everything=True) == ([], [])
    c = Client({1: surge(NOW), 2: flat(NOW)}, {"2027-02-04": [("10-K", 2)], "2027-02-05": [("10-K", 1), ("8-K", 2), ("10-K", 999)]})
    news, queue = go(root, c, "2027-02-06")
    assert news == ["AAA"] and c.asked == [1] and len(queue) == 1
    assert "알파(AAA), 12월 31일에 끝난 분기" in queue[0] and "영업이익 7억 달러 (1년 전 1억 달러)" in queue[0]
    assert "본업 이익이 60원 늘었어요" in queue[0] and "0000000001-27-000001-index.htm" in queue[0] and alerts.FOOT in queue[0]
    page = json.loads((root.parent / "page.json").read_text(encoding="utf-8"))
    assert [(r["tk"], r["rk"], r["e"]) for r in page["rows"]] == [("AAA", 1, "2026-12-31")] and page["asof"] == "2027-02-05"
    c.asked.clear()
    assert go(root, c, "2027-02-07") == ([], []) and c.asked == []


def test_report_without_numbers_waits_then_is_told(root):
    go(root, Client({1: flat(NOW - 1), 2: flat(NOW - 1)}, {"2027-02-04": []}), "2027-02-04", everything=True)
    late = Client({1: flat(NOW - 1), 2: flat(NOW - 1)}, {"2027-02-05": [("10-K", 1)]})
    assert go(root, late, "2027-02-06") == ([], []) and go(root, late, "2027-02-10") == ([], [])
    assert go(root, Client({1: None, 2: None}, late.days), "2027-02-11") == ([], [])
    _, queue = go(root, late, "2027-02-15")
    assert len(queue) == 1 and "알파" in queue[0] and "숫자를 받지 못했어요" in queue[0]
    assert go(root, late, "2027-02-16") == ([], [])


def test_one_time_gain_is_not_a_surge():
    sold = {"GainLossOnSaleOfBusiness": lambda n: 6e8 if n == NOW else None}
    b = calc.Book("X", [book(lambda n: 1e9, lambda n: 7e8 if n == NOW else 1e8, NOW, sold)])
    j = b.jump(b.last)
    assert j["raw"] == pytest.approx(.6) and calc.size(j) == pytest.approx(0) and calc.status(j, calc.score(j)) == "일회성"
    hand = calc.Book("X", [book(lambda n: 1e9, lambda n: 7e8 if n == NOW else 1e8, NOW)], oneoffs={"2026-12-31": 6e8})
    assert calc.size(hand.jump(hand.last)) == pytest.approx(0)


def test_loss_to_profit_wording():
    row = dict(tk="A", ko="알파", e="2026-12-31", m="op", v=[1e9, 1e9, -2e8, 3e8], j=50.0, u="u")
    assert "영업이익 3억 달러 (1년 전에는 영업손실 2억 달러)" in run.text(row)


def test_missing_state_stops():
    with pytest.raises((ConfigError, OSError)):
        run.update("/nonexistent", None)


def test_index_reading_crosses_a_year(root):
    c = Client({}, {"2027-01-04": [("10-Q", 1)]})
    found, last = run.new_reports(c, "2026-12-30", {1: "AAA"})
    assert last == "2027-01-04" and list(found) == [1]


def test_real_files_fit_together():
    cfg = run.settings(ROOT / "contract-tracker")
    listed, page = run.companies(cfg), json.loads(cfg["page"].read_text(encoding="utf-8"))
    state = json.loads(cfg["state"].read_text(encoding="utf-8"))
    assert len(listed) >= 500 and page["out"]["total"] == len(listed)
    assert {r["tk"] for r in page["rows"]} <= set(listed) and [r["rk"] for r in page["rows"]] == list(range(1, len(page["rows"]) + 1))
    assert set(listed) - set(state["companies"]) <= cfg["by_hand"]


def test_profit_growing_more_than_sales_is_told_as_unsure_then_as_sure_when_it_lasts(root):
    odd = lambda until: book(lambda n: 1e9 if n <= NOW else 2e9, lambda n: 7e8 if n >= NOW else 1e8, until)
    go(root, Client({1: odd(NOW - 1), 2: flat(NOW - 1)}, {"2027-02-04": []}), "2027-02-04", everything=True)
    news, queue = go(root, Client({1: odd(NOW)}, {"2027-02-05": [("10-K", 1)]}), "2027-02-06")
    assert news == ["AAA"] and "확인 필요" in queue[0] and "이익이 매출보다 더 많이 늘었어요" in queue[0] and "크게 뛴 회사가" not in queue[0]
    news, queue = go(root, Client({1: odd(NOW + 1)}, {"2027-05-05": [("10-Q", 1)]} | {"2027-02-10": []}), "2027-05-06")
    assert news == ["AAA"] and "크게 뛴 회사가" in queue[0] and "확인 필요" not in queue[0]


def reasons(revenue, profit, sector="기술", limit=.2, extra=None):
    b = calc.Book("X", [book(revenue, profit, NOW, extra)])
    return calc.doubts(b, b.jump(b.last), sector, limit)


def test_doubt_reasons():
    grow = lambda n: 2e9 if n >= NOW else 1e9
    assert reasons(grow, lambda n: 7e8 if n >= NOW else 1e8) == []
    assert reasons(grow, lambda n: 7e8 if n >= NOW else 1e8, "금융") == ["bank"]
    assert reasons(lambda n: 1e9, lambda n: 7e8 if n >= NOW else 1e8) == ["cost"]
    assert reasons(lambda n: 1.5e9 if n >= NOW else 1e9, lambda n: -2e8 if n == NOW - 4 else 2e8) == ["base"]
    swing = {"DerivativeGainLossOnDerivativeNet": lambda n: 5e8 if n == NOW else 0}
    assert reasons(grow, lambda n: 7e8 if n >= NOW else 1e8, extra=swing) == ["hedge"]


def test_sale_gain_with_flipped_sign_is_still_removed():
    sold = {"GainLossOnDispositionOfAssets": lambda n: 6e8 if n == NOW else None,
            "GainLossOnDispositionOfAssets1": lambda n: -7e8 if n == NOW else None}
    b = calc.Book("X", [book(lambda n: 1e9, lambda n: 7e8 if n == NOW else 1e8, NOW, sold)])
    assert calc.size(b.jump(b.last)) == pytest.approx(0)


def test_restated_year_does_not_break_last_quarter():
    row = lambda start, end, val, filed: dict(start=start, end=end, val=val, filed=filed)
    rows = [row("2025-01-01", "2025-09-30", 750, "2025-11-01"), row("2025-01-01", "2025-12-31", 1000, "2026-02-01"),
            row("2025-01-01", "2025-12-31", 800, "2027-02-01")]
    assert calc.quarters(rows)["2025-12-31"] == 250
