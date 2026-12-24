"""주식 수가 늘어 내 몫이 줄 수 있는지 '주의' 판정. 인터넷을 쓰지 않는다.

warn()의 규칙과 숫자(18개월, 1년)는 2026-12-24 시험 전에 고정한 그대로다. 바꾸면 새 보고서로 다시 시험해야 한다.
3년 안 S-3 등록과 지난 12개월 자금조달은 숫자 자료에 없어 config/dilution.yaml에 적어 둔 값을 쓴다.
새 분기라 적어 둔 값이 없으면 공시 목록에서 S-3 등록만 찾는다(from_filings).
"""
from datetime import date

LONG_SECURITIES = ("MarketableSecuritiesNoncurrent", "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent")
SMALL_MID, LARGE = 7e8, 5e9      # 시험에서 중형주, 시험한 가장 큰 회사 (유통 시가총액, 달러)


def warn(ocf_1y, capex_1y, cash, debt_1y, has_s3_3y, raised_12m):
    """단위는 모두 같은 통화. ocf_1y: 최근 1년 영업 현금흐름(나가면 음수), capex_1y: 최근 1년 설비 투자(양수),
    cash: 바로 쓸 수 있는 돈(묶인 현금 제외, 바로 팔 수 있는 투자 포함), debt_1y: 1년 안에 갚을 빚,
    has_s3_3y: 3년 안에 S-3/S-3ASR 냄, raised_12m: 지난 12개월에 새 자금조달 공시 있음.
    필요한 값이 없으면 None(판단 못 함). 없는 값을 0으로 넣지 말 것."""
    if None in (ocf_1y, capex_1y, cash, debt_1y, has_s3_3y, raised_12m):
        return None
    left = cash + (ocf_1y - abs(capex_1y)) * 1.5 - debt_1y
    r = {'leaking': ocf_1y < 0, 'short_18m': left < 0, 'ready': bool(has_s3_3y or raised_12m), 'left_after_18m': left}
    r['caution'] = r['leaking'] and r['short_18m'] and r['ready']
    return r


def judge(ocf, capex, cash, debt, debt_at_most, s3, raised):
    """1년 안 빚을 모르면 0과 빚 전체, 두 끝을 넣어 본다. 답이 같을 때만 판정한다."""
    if debt is not None or debt_at_most is None:
        return warn(ocf, capex, cash, debt, s3, raised)
    low, high = (warn(ocf, capex, cash, d, s3, raised) for d in (0, debt_at_most))
    if low is None or any(low[k] != high[k] for k in ("leaking", "short_18m", "ready", "caution")):
        return None
    return {**low, "left_after_18m": None}      # 판정은 같지만 금액은 모른다


SHELF_FORMS = {"S-3", "S-3ASR"}      # 새 주식을 미리 등록해 두는 서류. 시험 때와 같게 S-3/A는 넣지 않는다


def from_filings(filings, end):
    """사람이 적어 둔 값이 없을 때 쓴다. 등록이 있으면 '팔 준비'는 자금조달 여부와 상관없이 해당이다.
    등록이 없으면 자금조달 공시를 사람이 읽어야 하므로 None(판단 못 함)."""
    report = min((x for x in filings if x.form in ("10-Q", "10-K") and x.report_date == end),
                 key=lambda x: x.filed, default=None)
    if not report:
        return None
    day = date.fromisoformat(report.filed)
    shelf = any(x.form in SHELF_FORMS and 0 <= (day - date.fromisoformat(x.filed)).days <= 3 * 365 for x in filings)
    return dict(period_end=end, report_filed=report.filed, report_accession=report.accession, calculated_at=None,
                s3_within_3y=True, raised_within_12m=None) if shelf else None


def public_float(raw_facts):
    """가장 최근 연간 보고서 표지의 유통 시가총액."""
    units = (((raw_facts.get("facts") or {}).get("dei") or {}).get("EntityPublicFloat") or {}).get("units") or {}
    rows = units.get("USD") or []
    return max(rows, key=lambda e: (e["end"], e.get("filed", "")))["val"] if rows else None


def make(body, facts, float_usd, entry, link):
    """body: compute.Company.build 결과. entry: dilution.yaml의 회사 항목(없으면 None)."""
    end = body["period"]["end"]
    entry = entry if entry and entry["period_end"] == end else None     # 분기가 바뀌면 옛 값을 쓰지 않는다
    steps = {s["key"]: s["value"] for s in body["affordability"]["steps"]}
    held = [v.value for v in (facts.at(t, end) for t in LONG_SECURITIES) if v]
    longer = max(held, default=0)
    cash = None if steps["liquid"] is None else steps["liquid"] + longer
    due = steps["debt_due"]
    at_most = body["debt_due_soon"].get("at_most")
    s3 = entry and entry["s3_within_3y"]
    raised = entry and entry["raised_within_12m"]
    # 등록이 있으면 자금조달 여부는 답을 바꾸지 않는다. 모르는 값은 화면에 None으로 남긴다
    r = judge(steps["operating_cash_flow"], steps["capex"], cash, due, at_most, s3, False if s3 and raised is None else raised)
    ocf = steps["operating_cash_flow"]
    out = dict(status="unknown" if r is None else "caution" if r["caution"] else "none",
               leaking=None if ocf is None else ocf < 0,
               short_18m=r and r["short_18m"], ready=None if entry is None else bool(s3 or raised),
               left_after_18m=r and r["left_after_18m"], operating_cash_flow=ocf, capex=steps["capex"], cash=cash,
               long_term_securities=longer, debt_due=due, debt_due_at_most=at_most if due is None else None,
               s3_within_3y=s3, raised_within_12m=raised, public_float=float_usd,
               mid_size=float_usd is not None and SMALL_MID <= float_usd <= LARGE,
               outside_tested_size=float_usd is not None and float_usd > LARGE,
               period_end=end, report_filed=None, report_url=None, calculated_at=None, events=[])
    if entry:
        out.update(report_filed=entry["report_filed"], report_url=link(entry["report_accession"]),
                   calculated_at=entry["calculated_at"], events=entry.get("events") or [])
    return out
