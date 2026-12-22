"""SEC companyfacts(XBRL: 재무제표 숫자에 붙인 기계용 꼬리표)에서 분기 값을 꺼낸다.

known_by(그 시점까지 알려진 것만)보다 뒤에 제출된 값은 없는 셈 치고,
같은 기간 값이 여러 번 제출됐으면 가장 먼저 제출된 값을 쓴다.
"""
import re
from datetime import date, timedelta

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK%010d.json"
FIN_FORMS = {"10-Q", "10-K", "10-Q/A", "10-K/A", "10-KT"}

# 항목별 후보 꼬리표 이름(정규식). 앞에서부터, 그 날짜의 값이 있는 첫 꼬리표를 쓴다.
CANDIDATES = {
    "revenue": [r"Revenues", r"RevenueFromContractWithCustomerExcludingAssessedTax",
                r"RevenueFromContractWithCustomerIncludingAssessedTax", r"SalesRevenueNet"],
    "rpo": [r"RevenueRemainingPerformanceObligation"],
    "rpo_12m_pct": [r"RevenueRemainingPerformanceObligationPercentage"],
    "backlog": [r"(Revenue)?(Order)?Backlog", r"ContractBacklog"],
    "deferred_rev_current": [r"ContractWithCustomerLiabilityCurrent", r"DeferredRevenueCurrent",
                             r"ContractWithCustomerLiabilityRevenueDeferredCurrent"],
    "deferred_rev_noncurrent": [r"ContractWithCustomerLiabilityNoncurrent", r"DeferredRevenueNoncurrent"],
}


def fetch_facts(client, cik):
    return client.get_json(FACTS_URL % int(cik), ttl=300)


def _tags(facts, field):
    """후보 순서대로, 실제로 JSON에 있는 꼬리표를 (분류, 이름, 내용)으로 돌려준다."""
    spaces = facts.get("facts") or {}
    for pattern in CANDIDATES[field]:
        for space in sorted(spaces, key=lambda s: s != "us-gaap"):
            for tag in sorted(spaces[space]):
                if re.fullmatch(pattern, tag):
                    yield tag, spaces[space][tag]


def _visible(entries, known_by):
    limit = known_by[:10]
    return [e for e in entries
            if e.get("form") in FIN_FORMS and e.get("val") is not None
            and e.get("filed", "9999") <= limit]


def _first(entries):
    """가장 먼저 제출된 값. 같은 서류 안에서 값이 서로 다르면 모호하므로 None."""
    if not entries:
        return None
    best = min(entries, key=lambda e: (e["filed"], e.get("accn", "")))
    same = {e["val"] for e in entries if e.get("accn") == best.get("accn")}
    return best if len(same) == 1 else None


def _result(e, tag, value=None, derived=False, start=None):
    return {"value": e["val"] if value is None else value, "tag": tag, "accession": e.get("accn"),
            "filed": e.get("filed"), "derived": derived, "start": start or e.get("start")}


def _days(start, end):
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _quarter_revenue(entries, tag, end):
    """end에 끝나는 3개월 매출. 4분기는 보통 직접 값이 없어 '연간 - 9개월 누적'으로 구한다."""
    flows = [e for e in entries if "start" in e]
    direct = _first([e for e in flows if e["end"] == end and 80 <= _days(e["start"], end) <= 100])
    if direct:
        return _result(direct, tag)
    year = _first([e for e in flows if e["end"] == end and 350 <= _days(e["start"], end) <= 380])
    if not year:
        return None
    nine = _first([e for e in flows if e["start"] == year["start"]
                   and 260 <= _days(e["start"], e["end"]) <= 285 and 80 <= _days(e["end"], end) <= 100])
    if not nine:
        return None
    start = (date.fromisoformat(nine["end"]) + timedelta(days=1)).isoformat()
    newer = max(year, nine, key=lambda e: (e["filed"], e.get("accn", "")))
    return _result(newer, tag, year["val"] - nine["val"], True, start)


def lookup(facts, field, period_end, known_by):
    """period_end 분기의 값. 결과는 dict(value, tag, accession, filed, derived, start) 또는 None."""
    if field == "revenue_ltm":
        return _ltm(facts, period_end, known_by)
    unit = "pure" if field == "rpo_12m_pct" else "USD"
    for tag, body in _tags(facts, field):
        entries = _visible((body.get("units") or {}).get(unit) or [], known_by)
        if field == "revenue":
            found = _quarter_revenue(entries, tag, period_end)
        else:
            # 기간이 아니라 특정 날짜의 잔액
            hit = _first([e for e in entries if e["end"] == period_end])
            found = _result(hit, tag) if hit else None
        if not found:
            continue
        if field == "rpo_12m_pct":
            value = found["value"] / 100 if found["value"] > 1 else found["value"]
            if not 0 <= value <= 1:
                continue
            found["value"] = float(value)
        else:
            found["value"] = int(round(found["value"]))
        return found
    return None


def _ltm(facts, period_end, known_by):
    """최근 4개 분기 합. 하나라도 비면 None."""
    total, end, parts = 0, period_end, []
    for _ in range(4):
        q = lookup(facts, "revenue", end, known_by)
        if not q:
            return None
        total += q["value"]
        parts.append(q)
        end = (date.fromisoformat(q["start"]) - timedelta(days=1)).isoformat()
    newest = max(parts, key=lambda p: (p["filed"], p["accession"] or ""))
    tags = sorted({p["tag"] for p in parts})
    return dict(newest, value=total, tag=",".join(tags), derived=True, start=None)


def fiscal_labels(facts):
    """서류번호 -> (회계연도, 분기번호). 회사가 서류에 직접 적은 값이다."""
    labels = {}
    for space in (facts.get("facts") or {}).values():
        for body in space.values():
            for entries in (body.get("units") or {}).values():
                for e in entries:
                    fp, fy = e.get("fp"), e.get("fy")
                    if fy and fp in ("Q1", "Q2", "Q3", "FY") and e.get("form") in FIN_FORMS:
                        labels.setdefault(e.get("accn"), (fy, 4 if fp == "FY" else int(fp[1])))
    return labels
