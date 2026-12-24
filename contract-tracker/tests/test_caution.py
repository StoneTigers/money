"""'실적 조심' 규칙: 원래 시험 코드와 같은 답인지, 경계값이 그대로인지 확인한다."""
import gzip
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from c2r.bigmoney import caution

FX = Path(__file__).parent / "fixtures" / "caution"
# 원래 caution.py(시험에 쓴 코드)가 companyfacts 전체로 낸 답. 2026-12-24에 만들었다
EXPECTED = json.loads((FX / "expected.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("ticker", sorted(EXPECTED))
def test_same_answer_as_the_tested_code(ticker):
    facts = json.loads(gzip.decompress((FX / f"{ticker}.json.gz").read_bytes()))
    want = EXPECTED[ticker]
    assert caution.evaluate(facts, want["sic"]) == want["result"]


ENDS = [date(y, m, d) for y in (2024, 2025, 2026) for m, d in ((3, 31), (6, 30), (9, 30), (12, 31))][:11]
M = 1_000_000


def facts(n=11, rev=125 * M, last=None, **series):
    """분기 n개. series는 {이름: 값 또는 분기별 목록}. rev/oi/cogs/acq는 (이번, 1년 전) 쌍으로 적는다.
    last는 마지막 분기에만 덮어쓴다."""
    tags = {k: v[0] for k, v in caution.TAGS.items()}
    g = {}
    for i, end in enumerate(ENDS[:n]):
        row = {k: v[i] if isinstance(v, list) else v for k, v in {"rev": rev, **series}.items()}
        if isinstance(row["rev"], int):
            row["rev"] = (row["rev"], row["rev"])
        if i == n - 1:
            row.update(last or {})
        for name, val in row.items():
            if val is None:
                continue
            if name in caution.FLOW:
                pairs = [(end, val[0]), (end - timedelta(days=365), val[1])]
            else:
                pairs = [(end, val)]
            for e, v in pairs:
                x = dict(end=e.isoformat(), val=v, accn=f"a{i}", form="10-Q",
                         filed=(end + timedelta(days=40)).isoformat())
                if name in caution.FLOW:
                    x["start"] = (e - timedelta(days=89)).isoformat()
                g.setdefault(tags[name], {"units": {"USD": []}})["units"]["USD"].append(x)
    return {"facts": {"us-gaap": g}}


def test_who_is_covered():
    ok = facts()
    for sic in ("6000", "6798", "6799"):
        assert caution.evaluate(ok, sic) == dict(status="not_covered", reason="financial")
    for sic in ("5999", "6800", "", None):
        assert caution.evaluate(ok, sic)["status"] == "ok"
    assert caution.evaluate(facts(n=8), 3760)["reason"] == "short_history"
    assert caution.evaluate(facts(n=9), 3760)["status"] == "ok"
    assert caution.evaluate(facts(rev=12_500_000), 3760)["status"] == "ok"            # 1년 매출 5천만 달러
    assert caution.evaluate(facts(rev=12_499_999), 3760)["reason"] == "revenue_under_50m"


def drop(now, before, oi_now):
    """1년 전 분기 매출은 1억. 직전 분기 매출 before, 이번 분기 now."""
    rows = [(100 * M, 100 * M)] * 9 + [(before, 100 * M), (now, 100 * M)]
    oi = [(50 * M, 50 * M)] * 10 + [None if oi_now is None else (oi_now, 50 * M)]
    return caution.evaluate(facts(rev=rows, oi=oi), 3760)["earnings_drop"]


def test_earnings_drop_needs_both_conditions():
    # 증가율 30% → 19.9% (10.1%p 낮아짐). 최근 4분기 매출 = 100+100+130+119.9 백만
    cut = int(.02 * (100 * M + 100 * M + 130 * M + 119_900_000))
    assert drop(119_900_000, 130 * M, 50 * M - cut)["on"] is True
    assert drop(119_900_000, 130 * M, 50 * M - cut + 1)["on"] is False      # 이익 감소가 2%에 1달러 모자람
    assert drop(120_100_000, 130 * M, 0)["on"] is False                     # 9.9%p만 낮아짐
    assert drop(119_900_000, 130 * M, None)["on"] is None                   # 영업이익 없음은 '해당 없음'이 아니다


def unpaid(**kw):
    return caution.evaluate(facts(**kw), 3760)["unpaid_or_stock"]


def test_receivable_days_need_two_quarters():
    base = 50 * M                                   # 매출 1.25억이면 100만 달러가 0.73일
    day = 125 * M / 91.25
    up = lambda d: int(base + d * day)
    two = unpaid(ar=[base] * 9 + [up(15.1), up(15.1)])
    assert two["on"] is True and two["receivables"] is True and two["inventory"] is None
    assert unpaid(ar=[base] * 9 + [up(14.9), up(15.1)])["on"] is False
    assert unpaid(ar=[base] * 9 + [up(15.1), up(14.9)])["on"] is False
    assert unpaid()["on"] is None


def test_inventory_needs_days_and_faster_growth():
    cogs = (91_250_000, 91_250_000)                 # 재고 100만 달러 = 1일
    hit = unpaid(cogs=cogs, inv=[50 * M] * 10 + [80 * M])
    assert hit["on"] is True and hit["inventory"] is True and hit["inventory_days_change"] == pytest.approx(30)
    assert unpaid(cogs=cogs, inv=[50 * M] * 10 + [79_900_000])["on"] is False
    # 날수는 늘었지만 재고(+60%)보다 매출(+100%)이 빨리 늘었다
    assert unpaid(cogs=cogs, inv=[50 * M] * 10 + [80 * M], last={"rev": (250 * M, 125 * M)})["on"] is False


def test_big_acquisition_is_not_judged():
    kw = dict(cogs=(91_250_000, 91_250_000), inv=[50 * M] * 10 + [80 * M], at=1000 * M)
    bought = unpaid(**kw, acq=[(0, 0)] * 10 + [(51 * M, 0)])
    assert bought["on"] is None and bought["skipped_for_acquisition"] is True
    assert unpaid(**kw, acq=[(0, 0)] * 10 + [(50 * M, 0)])["on"] is True             # 총자산의 5%까지는 판단
    grown = unpaid(**kw, gw=[100 * M] * 10 + [111 * M])
    assert grown["on"] is None and grown["skipped_for_acquisition"] is True


def test_advance_payments_thresholds():
    def adv(cl, **kw):
        return caution.evaluate(facts(cl=cl, **kw), 3760)["advance_payments"]
    # 매출은 그대로, 최근 4분기 5억: 잔액 10% = 5천만
    assert adv([40 * M] * 10 + [50 * M])["on"] is True
    assert adv([40 * M] * 10 + [49_999_999])["on"] is False
    assert adv([100 * M] * 10 + [115_100_000])["on"] is True
    assert adv([100 * M] * 10 + [114_900_000])["on"] is False
    assert adv(None)["on"] is None
