"""큰돈 추적: 인터넷 없이 만든 가짜 자료로 규칙을 확인한다."""
import json
from pathlib import Path

import pytest

from c2r.bigmoney import build, compute, dilution
from c2r.bigmoney.compute import FLOWS, Company, deal_events
from c2r.bigmoney.facts import Facts, FlowRule
from c2r.collectors.sec import Filing
from c2r.config import ConfigError

CAPEX = "PaymentsToAcquirePropertyPlantAndEquipment"
OCF = "NetCashProvidedByUsedInOperatingActivities"
ENDS = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}
FILED = {1: "05-05", 2: "08-05", 3: "11-05"}
M = "LongTermDebtMaturitiesRepaymentsOfPrincipal"


class Book:
    """2025년 전체와 2026년 3분기까지의 보고서."""

    def __init__(self):
        self.g = {}
        self.flow(OCF, {2025: [-10, -20, -30, -40], 2026: [-20, -40, -60]})
        self.bal("Assets", 1000)
        self.bal("CashAndCashEquivalentsAtCarryingValue", 500)

    def _put(self, tag, row, year, q):
        filed = f"{year + 1}-02-20" if q == 4 else f"{year}-{FILED[q]}"
        row.update(accn=f"0000000001-{year % 100:02d}-{q:06d}", form="10-K" if q == 4 else "10-Q", filed=filed)
        self.g.setdefault(tag, {"units": {"USD": []}})["units"]["USD"].append(row)
        return self

    def flow(self, tag, years):
        for y, vals in years.items():
            for q, v in enumerate(vals, 1):
                if v is not None:
                    self._put(tag, dict(start=f"{y}-01-01", end=f"{y}-{ENDS[q]}", val=v), y, q)
        return self

    def bal(self, tag, val, year=2026, q=3):
        return self._put(tag, dict(end=f"{year}-{ENDS[q]}", val=val), year, q)

    def facts(self):
        return Facts({"facts": {"us-gaap": self.g}})

    def out(self, override=None, events=()):
        return Company(self.facts(), lambda a: a and "https://sec/" + a, override).build(list(events))


def test_quarter_comes_from_subtracting_year_to_date():
    d = Book().flow(CAPEX, {2025: [5, 12, 20, 32], 2026: [10, 25, 45]}).out()
    assert [r["capex"] for r in d["trend"]] == [5, 7, 8, 12, 10, 15, 20]
    assert d["last_year"]["capex"]["value"] == 32 - 20 + 45
    assert d["last_year"]["capex"]["start"] == "2025-10-01"
    assert d["trend"][-1]["label"] == "FY2026 Q3"


def test_missing_is_null_and_zero_is_only_reported_zero():
    d = Book().flow("RepaymentsOfDebt", {2025: [0, 0, 0, 0], 2026: [0, 0, 0]}).out()
    assert d["last_year"]["debt_repaid"]["value"] == 0
    assert d["last_year"]["capex"]["value"] is None and d["last_year"]["capex"]["reason"] == "not_tagged"
    assert d["incoming"]["rpo"]["value"] is None
    assert d["affordability"]["status"] == "unknown"


def test_stopped_tag_is_not_shown_as_current():
    b = Book().bal(compute.RPO, 77, 2025, 4).flow(CAPEX, {2025: [5, 12, 20, 32]})
    d = b.out()
    assert d["incoming"]["rpo"]["value"] is None
    assert d["incoming"]["rpo"]["reason"] == "stopped"
    assert d["incoming"]["rpo"]["last_known"]["as_of"] == "2025-12-31"
    assert d["last_year"]["capex"]["value"] is None and d["last_year"]["capex"]["reason"] == "stopped"


def test_first_time_line_gives_year_to_date_only():
    d = Book().flow("RepaymentsOfLongTermDebt", {2026: [None, None, 7]}).out()
    x = d["last_year"]["debt_repaid"]
    assert x["value"] is None and x["reason"] == "no_full_year" and x["year_to_date"]["value"] == 7


def test_tag_switch_inside_a_year_is_not_subtracted():
    b = Book().flow("RepaymentsOfSecuredDebt", {2026: [3, 6, None]}).flow("RepaymentsOfLongTermDebt", {2026: [None, None, 10]})
    assert b.out()["trend"][-1]["debt_repaid"] is None


def test_impossible_negative_payment_is_null():
    d = Book().flow("RepaymentsOfDebt", {2025: [0, 0, 50, 0], 2026: [0, 0, 50]}).out()
    assert d["trend"][3]["debt_repaid"] is None and d["last_year"]["debt_repaid"]["value"] is None


@pytest.mark.parametrize("fy_end,expect", [("2026-01-25", "2027-01-31"), ("2025-12-28", "2026-12-31"), ("2026-05-31", "2027-05-31")])
def test_fiscal_year_end_is_nearest_month_end(fy_end, expect):
    from datetime import date, timedelta
    end = date.fromisoformat(fy_end)
    rows = [dict(start=(end - timedelta(days=363)).isoformat(), end=fy_end, val=1, form="10-K", filed="2026-07-01", accn="a"),
            dict(start=(end + timedelta(days=1)).isoformat(), end=(end + timedelta(days=91)).isoformat(), val=1,
                 form="10-Q", filed="2026-09-01", accn="b")]
    co = Company(Facts({"facts": {"us-gaap": {OCF: {"units": {"USD": rows}}}}}), lambda a: a)
    assert co._fy_end(0) == expect


def test_total_line_is_not_added_to_its_parts():
    f = Book().flow("RepaymentsOfDebt", {2026: [10, 20, 30]}).flow("RepaymentsOfSecuredDebt", {2026: [4, 8, 12]}).facts()
    assert f.span(FLOWS["debt_repaid"], "2026-01-01", "2026-09-30").value == 30
    f = Book().flow("RepaymentsOfDebt", {2026: [1, 2, 3]}).flow("RepaymentsOfConvertibleDebt", {2026: [40, 80, 90]}).facts()
    assert f.span(FLOWS["debt_repaid"], "2026-01-01", "2026-09-30").value == 93


def test_short_term_investment_already_inside_cash_is_dropped():
    d = Book().bal("ShortTermInvestments", 450).bal("AssetsCurrent", 600).out()
    assert d["position"]["liquid"]["value"] == 500
    d = Book().bal("ShortTermInvestments", 90).bal("AssetsCurrent", 600).out()
    assert d["position"]["liquid"]["value"] == 590


def test_securities_are_not_spending():
    b = Book().flow(CAPEX, {2025: [5, 12, 20, 32], 2026: [10, 25, 45]})
    b.flow("NetCashProvidedByUsedInInvestingActivities", {2025: [-5, -12, -20, -32], 2026: [-110, -125, -155]})
    b.flow("PaymentsToAcquireMarketableSecurities", {2025: [0, 0, 0, 0], 2026: [200, 200, 200]})
    b.flow("ProceedsFromSaleAndMaturityOfMarketableSecurities", {2025: [0, 0, 0, 0], 2026: [100, 100, 100]})
    d = b.out()
    assert d["last_year"]["other_investing"]["value"] == 10
    assert d["last_year"]["capex"]["value"] == 57
    d = b.out({"other_investing_is_capex": True})
    assert d["last_year"]["capex"]["value"] == 67 and d["last_year"]["other_investing"]["reason"] == "in_capex"


def maturities(b, rest, nxt, *years):
    if rest is not None:
        b.bal(M + "RemainderOfFiscalYear", rest)
    b.bal(M + "InNextTwelveMonths", nxt)
    for name, v in zip(("Two", "Three", "Four", "Five"), years):
        b.bal(M + "InYear" + name, v)
    return b


def test_next_twelve_months_means_next_fiscal_year_when_remainder_exists():
    d = maturities(Book(), 5, 50, 20, 10).bal("DebtInstrumentCarryingAmount", 100).out()
    x = d["obligations"]["debt_maturities"]
    assert [(r["label"], r["value"]) for r in x["schedule"]] == [
        ("FY2026 남은 기간", 5), ("FY2027", 50), ("FY2028", 20), ("FY2029", 10), ("그 뒤", 15)]
    assert x["schedule"][1]["through"] == "2027-12-31"
    assert d["debt_due_soon"]["value"] == 55 and d["debt_due_soon"]["through"] == "2027-12-31"


def test_first_bucket_without_remainder_tag_is_rest_of_year():
    x = maturities(Book(), None, 5, 50).out()["obligations"]["debt_maturities"]
    assert [r["label"] for r in x["schedule"]][:2] == ["FY2026 남은 기간", "FY2027"]
    assert x["first_label_inferred"] and x["value"] is None and x["partial_total"] == 55


def test_old_maturity_table_is_dropped_when_debt_changed():
    b = Book().bal(M + "InNextTwelveMonths", 5, 2025, 4).bal(M + "InYearTwo", 95, 2025, 4)
    assert b.out()["obligations"]["debt_maturities"]["is_latest_quarter"] is False
    b.bal("LongTermDebt", 40).bal("LongTermDebtNoncurrent", 35)
    d = b.out()
    assert d["obligations"]["debt_maturities"]["reason"] == "outdated"
    assert d["debt_due_soon"]["value"] == 5


def test_lease_reported_in_wrong_unit_is_fixed():
    O = "LesseeOperatingLeaseLiabilityPayments"
    b = Book().bal(O + "RemainderOfFiscalYear", 1).bal(O + "DueNextTwelveMonths", 9).bal(O + "Due", 10)
    b.bal("OperatingLeaseLiability", 8000)
    x = b.out()["obligations"]["operating_leases"]
    assert x["value"] == 10000 and x["schedule"][1]["value"] == 9000 and "1,000" in x["note"]
    b = Book().bal(O + "DueNextTwelveMonths", 9).bal(O + "Due", 10).bal("OperatingLeaseLiability", 100)
    assert b.out()["obligations"]["operating_leases"]["reason"] == "mismatch"


def test_debt_sum_override_adds_separate_lines_but_never_twice():
    ov = {"debt_sum": ["LongTermDebt", "LongTermDebtNoncurrent", "LongTermDebtCurrent"]}
    d = Book().bal("LongTermDebt", 300).bal("LongTermDebtNoncurrent", 50).bal("LongTermDebtCurrent", 10).out(ov)
    assert d["position"]["total_debt"]["value"] == 360
    d = Book().bal("LongTermDebt", 62).bal("LongTermDebtNoncurrent", 50).bal("LongTermDebtCurrent", 10).out(ov)
    assert d["position"]["total_debt"]["value"] is None


def test_affordability_is_plain_arithmetic():
    b = Book().flow(CAPEX, {2025: [5, 12, 20, 32], 2026: [10, 25, 45]}).bal("LongTermDebtCurrent", 40).bal("LongTermDebtNoncurrent", 60)
    a = b.out()["affordability"]
    assert a["remaining"] == 500 + (-40 + 30 - 60) - 57 - 40 and a["status"] == "covered"
    assert sum(s["sign"] * s["value"] for s in a["steps"]) == a["remaining"]


def test_unknown_debt_due_uses_worst_case_or_says_so():
    b = Book().flow(CAPEX, {2025: [5, 12, 20, 32], 2026: [10, 25, 45]})
    assert b.out()["affordability"]["status"] == "covered_debt_unknown"
    a = b.bal("ConvertibleNotesPayable", 100).out()["affordability"]
    assert a["status"] == "covered" and a["remaining"] is None and a["remaining_if_all_debt_repaid"] == 273


def test_big_debt_is_in_summary_even_without_maturity_table(tmp_path):
    write_config(tmp_path, "  - AAA")
    b = Book().bal("LongTermDebtCurrent", 40).bal("LongTermDebtNoncurrent", 60)
    build.run(tmp_path, FakeClient(b.g), log=lambda m: None, now="2026-12-24T00:00:00Z")
    row = json.loads((tmp_path / "out" / "index.json").read_text(encoding="utf-8"))["companies"][0]
    assert row["big_items"] == ["total_debt"]


def test_big_flag_at_ten_percent_of_assets():
    d = Book().flow(CAPEX, {2025: [0, 0, 0, 0], 2026: [10, 50, 100]}).out()
    assert d["last_year"]["capex"]["big"] is True
    d = Book().flow(CAPEX, {2025: [0, 0, 0, 0], 2026: [10, 50, 99]}).out()
    assert d["last_year"]["capex"]["big"] is False


def filing(form, date, items=(), accn="0000000001-26-000003"):
    return Filing("AAA", "0000000001", accn, form, tuple(items), date, date + "T00:00:00Z", date, "a.htm",
                  "https://www.sec.gov/Archives/edgar/data/1/x/")


def test_deals_after_period_are_listed():
    ev = deal_events([filing("8-K", "2026-12-01", ["2.01", "9.01"]), filing("8-K", "2026-08-01", ["2.01"]),
                      filing("8-K", "2026-12-02", ["5.02"])], "2026-09-30")
    assert [(e["date"], e["items"]) for e in ev] == [("2026-12-01", ["2.01"])]
    assert Book().out(events=ev)["affordability"]["changed_after_period"] is True


def write_config(root, companies, extra=""):
    (root / "config").mkdir(exist_ok=True)
    (root / "config" / "outflow.yaml").write_text(
        f"out_dir: out\nbig_pct_of_assets: 0.1\nquarters: 8\ncompanies:\n{companies}\n{extra}", encoding="utf-8")


class FakeClient:
    def __init__(self, facts):
        self.facts = facts

    def get_json(self, url, ttl=None):
        if "company_tickers" in url:
            return {"0": {"ticker": "AAA", "cik_str": 1}}
        if "companyfacts" in url:
            return {"facts": {"us-gaap": self.facts}}
        return {"name": "Alpha", "filings": {"recent": {
            "accessionNumber": ["0000000001-26-000003"], "form": ["10-Q"], "filingDate": ["2026-11-05"],
            "reportDate": ["2026-09-30"], "primaryDocument": ["a.htm"], "acceptanceDateTime": ["2026-11-05T21:00:00Z"]}}}


def test_one_line_company_and_stable_output(tmp_path):
    write_config(tmp_path, "  - AAA")
    client = FakeClient(Book().g)
    assert build.run(tmp_path, client, log=lambda m: None, now="2026-12-24T00:00:00Z") == {}
    p = tmp_path / "out" / "AAA.json"
    first = p.read_text(encoding="utf-8")
    d = json.loads(first)
    assert d["schema_version"] == compute.SCHEMA_VERSION and d["cik"] == "0000000001" and d["warnings"] == []
    assert d["position"]["total_assets"]["url"] == "https://www.sec.gov/Archives/edgar/data/1/000000000126000003/a.htm"
    build.run(tmp_path, client, log=lambda m: None, now="2026-12-25T00:00:00Z")
    assert p.read_text(encoding="utf-8") == first
    assert json.loads((tmp_path / "out" / "index.json").read_text(encoding="utf-8"))["companies"][0]["ticker"] == "AAA"


def test_failure_keeps_old_file_and_reports(tmp_path):
    write_config(tmp_path, "  - AAA")
    build.run(tmp_path, FakeClient(Book().g), log=lambda m: None, now="2026-12-24T00:00:00Z")
    before = (tmp_path / "out" / "AAA.json").read_bytes()
    assert build.run(tmp_path, FakeClient({}), log=lambda m: None, now="2026-12-25T00:00:00Z") == {"AAA": "분기 현금흐름 자료가 없습니다"}
    assert (tmp_path / "out" / "AAA.json").read_bytes() == before


@pytest.mark.parametrize("rows,extra", [("  - ON", ""), ("  - AAA\n  - AAA", ""), ("  - {ticker: AAA, cik: 1}", ""),
                                        ("  - AAA", "overrides: {BBB: {}}")])
def test_bad_config_is_rejected(tmp_path, rows, extra):
    write_config(tmp_path, rows, extra)
    with pytest.raises(ConfigError):
        build.load(tmp_path)


def test_shipped_config_and_separation_from_forecast():
    root = Path(__file__).resolve().parents[1]
    assert len(build.load(root)["companies"]) >= 10
    src = root / "src" / "c2r"
    for p in (src / "bigmoney").glob("*.py"):
        imports = [x for x in p.read_text(encoding="utf-8").splitlines() if x.strip().startswith(("from ", "import "))]
        assert not [x for x in imports if "forecast" in x or "extract" in x or "llm" in x]
    for p in (src / "forecast").glob("*.py"):
        assert "bigmoney" not in p.read_text(encoding="utf-8")


def test_income_is_quarter_value_with_year_ago():
    b = Book().flow("Revenues", {2025: [10, 22, 36, 52], 2026: [20, 45, 75]})
    b.flow("OperatingIncomeLoss", {2025: [-1, -3, -6, -10], 2026: [1, 3, 6]})
    d = b.out()
    r = d["income"]["revenue"]
    assert (r["value"], r["year_ago"]["value"]) == (30, 14)
    assert (d["income"]["operating_income"]["value"], d["income"]["operating_income"]["year_ago"]["value"]) == (3, -3)
    assert [x["revenue"] for x in d["trend"]] == [10, 12, 14, 16, 20, 25, 30]


def test_reported_three_month_income_is_used_directly():
    b = Book().flow("Revenues", {2026: [20, 45, 75]})
    b._put("Revenues", dict(start="2026-07-01", end="2026-09-30", val=31), 2026, 3)
    assert b.out()["income"]["revenue"]["value"] == 31


def test_income_missing_is_null_and_tags_are_not_mixed():
    d = Book().out()
    assert d["income"]["revenue"]["value"] is None and d["income"]["revenue"]["year_ago"] is None
    b = Book().flow("RevenueFromContractWithCustomerExcludingAssessedTax", {2025: [1, 2, 3, 4]}).flow("Revenues", {2026: [5, 10, 15]})
    r = b.out()["income"]["revenue"]
    assert r["value"] == 5 and r["year_ago"] is None


def test_rule_without_excluded_tags():
    assert FlowRule(("A", "B"), ("C",)).without({"B", "C"}) == FlowRule(("A",), ())


def test_operating_loss_from_total_expenses_only_when_configured():
    b = Book().flow("Revenues", {2025: [10, 22, 36, 52], 2026: [20, 45, 75]})
    b.flow("OperatingExpenses", {2025: [15, 30, 50, 80], 2026: [40, 90, 160]})
    assert b.out()["income"]["operating_income"]["value"] is None
    d = b.out({"operating_expenses_tag": "OperatingExpenses"})
    x = d["income"]["operating_income"]
    assert (x["value"], x["year_ago"]["value"]) == (30 - 70, 14 - 20) and x["derived"] is True
    assert d["trend"][-1]["operating_income"] == -40
    b.flow("OperatingIncomeLoss", {2026: [-1, -2, -3]})      # 회사가 직접 적으면 그 값
    assert b.out({"operating_expenses_tag": "OperatingExpenses"})["income"]["operating_income"]["value"] == -1


def test_stated_values_apply_only_to_their_own_quarter():
    said = {"period": "2026-09-30", "total_debt": {"value": 0, "note": "본문 값"}, "debt_due": {"value": 0, "note": "본문 값"},
            "rpo": {"value": 1300, "note": "본문 값"}}
    b = Book().flow(CAPEX, {2025: [5, 12, 20, 32], 2026: [10, 25, 45]})
    d = b.out({"stated": said})
    assert d["position"]["total_debt"]["value"] == 0 and d["incoming"]["rpo"]["value"] == 1300
    assert d["incoming"]["rpo"]["note"] == "본문 값" and d["trend"][-1]["rpo"] == 1300 and d["trend"][-2]["rpo"] is None
    assert d["affordability"]["remaining"] == 500 - 70 - 57 and d["affordability"]["status"] == "covered"
    d = b.out({"stated": {**said, "period": "2026-06-30"}})
    assert d["position"]["total_debt"]["value"] is None and d["incoming"]["rpo"]["value"] is None


def test_balance_sheet_debt_due_wins_over_fifteen_month_table():
    b = maturities(Book(), 5, 50, 20)
    assert b.out()["debt_due_soon"]["basis"] == "maturity_table" and b.out()["debt_due_soon"]["value"] == 55
    x = b.out({"stated": {"period": "2026-09-30", "debt_due": {"value": 41, "note": "합"}}})["debt_due_soon"]
    assert x["value"] == 41 and x["through"] == "2027-09-30"


def test_offering_papers_are_listed_once_a_day_and_do_not_change_the_flag():
    ev = deal_events([filing("424B5", "2026-10-14"), filing("424B5", "2026-10-14"), filing("424B7", "2026-10-15"),
                      filing("424B5", "2026-08-01")], "2026-09-30")
    assert [(e["date"], e["items"]) for e in ev] == [("2026-10-14", ["424B"])]
    assert Book().out(events=ev)["affordability"]["changed_after_period"] is False


@pytest.mark.parametrize("said", ["{period: 2026-09-30, rpo: {value: 1, note: a}}", "{period: '2026-09-30'}",
                                  "{period: '2026-09-30', rpo: {value: 1.5, note: a}}", "{period: '2026-09-30', cash: {value: 1, note: a}}"])
def test_bad_stated_is_rejected(tmp_path, said):
    write_config(tmp_path, "  - AAA", "overrides: {AAA: {stated: %s}}" % said)
    with pytest.raises(ConfigError):
        build.load(tmp_path)


@pytest.mark.parametrize("args, caution", [
    ((-100, 10, 100, 0, True, False), True),      # 100 - 110 * 1.5 < 0
    ((-100, 10, 100, 0, False, True), True),
    ((-100, 10, 100, 0, False, False), False),    # 팔 준비가 없음
    ((-100, 10, 165, 0, True, True), False),      # 딱 18개월 치
    ((-100, 10, 165, 1, True, True), True),       # 1년 안 빚
    ((100, 900, 100, 0, True, True), False),      # 영업 흑자는 설비가 커도 주의가 아님
])
def test_dilution_rule(args, caution):
    assert dilution.warn(*args)["caution"] is caution


@pytest.mark.parametrize("i", range(6))
def test_dilution_unknown_when_any_value_is_missing(i):
    args = [-100, 10, 100, 0, True, True]
    args[i] = None
    assert dilution.warn(*args) is None


def test_dilution_unknown_debt_is_judged_only_when_both_ends_agree():
    assert dilution.judge(-100, 10, 500, None, 50, True, True)["caution"] is False
    assert dilution.judge(-100, 10, 100, None, 50, True, True)["caution"] is True
    assert dilution.judge(-100, 10, 180, None, 50, True, True) is None      # 빚에 따라 답이 갈림
    assert dilution.judge(-100, 10, 500, None, None, True, True) is None


def test_dilution_entry_from_another_quarter_is_not_used():
    facts = Book().flow(CAPEX, {2025: [5, 12, 20, 32], 2026: [10, 25, 45]}).bal("LongTermDebtCurrent", 0).facts()
    body = Company(facts, str, None).build([])
    old = dict(period_end="2026-06-30", s3_within_3y=True, raised_within_12m=True)
    d = dilution.make(body, facts, None, old, str)
    assert d["status"] == "unknown" and d["ready"] is None and d["events"] == []
    now = dict(old, period_end="2026-09-30", report_filed="2026-11-05", report_accession="a", calculated_at="2026-12-24")
    assert dilution.make(body, facts, None, now, str)["status"] in ("caution", "none")
