"""실적 급증 계산. 인터넷을 쓰지 않는다.

항목과 숫자(2%, 50/25/25, 10%, 5%포인트)는 2026-12-24에 과거 실적으로 한 번 채점하기 전에 고정한 그대로다.
고치면 새 분기로 다시 확인해야 한다. 근거: 프로젝트 파일 jump-rank/plan.md
"""
import math
import statistics
from datetime import date, timedelta

FLOWS = {
    "rev": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "RevenuesNetOfInterestExpense", "SalesRevenueNet",
            "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet"],
    "op": ["OperatingIncomeLoss"],
    "pt": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
           "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    "ni": ["NetIncomeLoss", "ProfitLoss"],
    "ocf": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
}
# 한 번뿐인 항목. 비용은 되돌려 더하고 이익은 뺀다
CHARGES = {
    "손상·구조조정": ["GoodwillImpairmentLoss", "GoodwillAndIntangibleAssetImpairment", "AssetImpairmentCharges",
                "ImpairmentOfIntangibleAssetsExcludingGoodwill", "ImpairmentOfIntangibleAssetsIndefinitelivedExcludingGoodwill",
                "ImpairmentOfIntangibleAssetsFinitelived", "ImpairmentOfLongLivedAssetsHeldForUse",
                "RestructuringCostsAndAssetImpairmentCharges", "RestructuringSettlementAndImpairmentProvisions",
                "TangibleAssetImpairmentCharges", "OtherAssetImpairmentCharges", "RestructuringCharges", "RestructuringCosts",
                "RestructuringAndRelatedCostIncurredCost"],
    "소송": ["LitigationSettlementExpense", "LossContingencyLossInPeriod"],
    "사들인 연구개발비": ["ResearchAndDevelopmentInProcess",
                   "ResearchAndDevelopmentAssetAcquiredOtherThanThroughBusinessCombinationWrittenOff"],
    "인수 비용": ["BusinessCombinationAcquisitionRelatedCosts", "BusinessCombinationIntegrationRelatedCosts"],
}
GAINS = {
    "매각 이익": ["GainLossOnSaleOfBusiness", "DisposalGroupNotDiscontinuedOperationGainLossOnDisposal", "GainLossOnDispositionOfAssets1",
              "GainLossOnDispositionOfAssets", "GainLossOnSaleOfPropertyPlantEquipment", "GainLossOnSaleOfOtherAssets",
              "DeconsolidationGainOrLossAmount", "GainLossOnSaleOfProperties", "GainsLossesOnSalesOfInvestmentRealEstate"],
    "보상 이익": ["GainLossRelatedToLitigationSettlement", "InsuranceRecoveries"],
}
INVESTMENTS = {
    "투자 이익": ["EquitySecuritiesFvNiGainLoss", "GainLossOnInvestments", "EquitySecuritiesFvNiUnrealizedGainLoss",
              "UnrealizedGainLossOnInvestments", "DebtAndEquitySecuritiesGainLoss", "RealizedInvestmentGainsLosses",
              "EquityMethodInvestmentRealizedGainLossOnDisposal", "GainLossOnSaleOfInvestments"],
    "싸게 인수한 이익": ["BusinessCombinationBargainPurchaseGainRecognizedAmount"],
    "대출 관리권 평가이익": ["ServicingAssetAtFairValueChangesInFairValueResultingFromChangesInValuationInputsOrChangesInAssumptions"],
}
# 가격 변동에 대비한 계약의 손익. 매출에 넣는 회사도 있고 아닌 회사도 있어 빼지 않고 의심하는 데만 쓴다
HEDGES = ["GainLossOnOilAndGasHedgingActivity", "DerivativeGainLossOnDerivativeNet", "GainLossOnDerivativeInstrumentsNetPretax", "UnrealizedGainLossOnDerivatives",
          "GainLossOnPriceRiskDerivativeInstrumentsNet", "UnrealizedGainLossOnDerivativesAndCommodityContracts",
          "DerivativeInstrumentsNotDesignatedAsHedgingInstrumentsGainLossNet"]
RPO = "RevenueRemainingPerformanceObligation"
MIN_REVENUE = 1e8
FACTS = ("rev", "run", "cash", "margin")
QUARTER = 91.31


def _day(s):
    return date.fromisoformat(s)


def _days(a, b):
    return (_day(b) - _day(a)).days


def quarters(rows):
    """{분기 끝: 값}. 누적 값은 앞 누적을 빼서 구한다. 같은 기간이 여러 번이면 나중 제출이 이긴다.

    사업을 떼어 내면 회사가 지난 1년치만 다시 고쳐 적는 때가 있다. 고친 1년치에서 안 고친 아홉 달을 빼면 분기 값이
    엉뚱해지므로, 고친 흔적이 있으면 뺄 때는 양쪽 다 처음 낸 값을 쓴다."""
    best, first = {}, {}
    for x in rows:
        if "start" in x:
            k = (x["start"], x["end"])
            if k not in best or x["filed"] >= best[k][0]:
                best[k] = (x["filed"], x["val"])
            if k not in first or x["filed"] < first[k][0]:
                first[k] = (x["filed"], x["val"])
    changed = lambda k: abs(best[k][1] - first[k][1]) > .02 * abs(first[k][1])

    def minus(whole, parts):
        used = first if any(changed(k) for k in (whole, *parts)) else best
        return used[whole][1] - sum(used[k][1] for k in parts)
    out, by_start, direct = {}, {}, {}
    for k, (_, v) in best.items():
        if 75 <= _days(*k) <= 125:
            out[k[1]], direct[k[1]] = v, k
        by_start.setdefault(k[0], []).append(k)
    for keys in by_start.values():
        keys.sort()
        for a, b in zip(keys, keys[1:]):
            if 75 <= _days(a[1], b[1]) <= 125 and b[1] not in out:
                out[b[1]] = minus(b, [a])
    for (s, e), (_, v) in best.items():
        if 350 <= _days(s, e) <= 380 and e not in out:
            inside = [k for k in out if s < k < e]
            if len(inside) == 3:
                out[e] = minus((s, e), [direct[k] for k in inside]) if all(k in direct for k in inside) \
                    else v - sum(out[k] for k in inside)
    return out


def near(series, end, gap=6):
    if end in series:
        return series[end]
    found = [(abs(_days(end, k)), v) for k, v in series.items() if abs(_days(end, k)) <= gap]
    return min(found)[1] if found else None


def _pick(tags, known):
    """꼬리표 여러 개를 합친다. 이미 아는 값(known)과 잘 맞는 꼬리표가 먼저다."""
    def agree(t):
        pairs = [(near(t, e), v) for e, v in known.items() if v is not None]
        return -sum(a is not None and abs(a - v) <= max(abs(v) * .01, 2e6) for a, v in pairs)
    out = {}
    for t in sorted(tags, key=agree):
        for e, v in t.items():
            if near(out, e) is None:
                out[e] = v
    return out


class Book:
    """한 회사의 분기 표."""

    def __init__(self, ticker, facts, known=None, oneoffs=None):
        """facts: companyfacts JSON 목록(회사 번호가 바뀐 곳은 둘). known: {항목: {분기 끝: 값}} 발표문에서 확인한 값.
        oneoffs: {분기 끝: 원문에서 확인한 한 번뿐인 금액 합계(+는 이익을 늘린 것)}."""
        def rows(tag):
            return [x for f in facts for x in f["facts"].get("us-gaap", {}).get(tag, {}).get("units", {}).get("USD", [])]
        known = known or {}
        s = {k: [q for t in tags if (u := rows(t)) and (q := quarters(u)) is not None] for k, tags in FLOWS.items()}
        part = {}
        for k in ("rev", "ni", "op", "pt"):
            base, sure = _pick(s[k], known.get(k, {})), {e: v for e, v in known.get(k, {}).items() if v is not None}
            part[k] = {**{e: v for e, v in base.items() if near(sure, e) is None}, **sure}
        rev = {e: v for e, v in part["rev"].items() if v > 0}
        order, wrong = sorted(rev.items()), set()
        for i, (e, v) in enumerate(order):      # 앞뒤 분기와 동떨어진 매출은 꼬리표가 잘못된 것으로 본다
            around = [x for _, x in order[max(0, i - 3):i] + order[i + 1:i + 4]]
            if around and (v > 4 * statistics.median(around) or v < statistics.median(around) / 5):
                wrong.add(e)
        part["rev"] = rev = {e: v for e, v in rev.items() if e not in wrong}
        self.last = max(rev, default=None)
        self.measure = next((m for m in ("op", "pt", "ni") if self.last and near(part[m], self.last) is not None), None)
        if ticker == "APA":                     # 영업이익 꼬리표가 본사 비용을 빼기 전 부문 합계다
            self.measure = "pt"
        self.sales = [q for t in FLOWS["rev"] if (q := quarters(rows(t)))] + ([known["rev"]] if known.get("rev") else [])
        self.hedges = _pick([q for t in HEDGES if (q := quarters(rows(t)))], {})
        self.rows = {}
        if not self.measure:
            return
        profit = part[self.measure]
        ends = sorted([*rev, *(e for e in profit if e < self.last and e not in wrong and near(rev, e) is None)])
        extra = [([[quarters(rows(t)) for t in tags] for tags in group.values()], sign, keep, group is GAINS)
                 for group, sign, keep in ((CHARGES, 1, True), (GAINS, -1, False), (INVESTMENTS, -1, False))
                 if group is not INVESTMENTS or self.measure != "op"]
        stock = {}
        for x in rows(RPO):
            if x["end"] not in stock or x["filed"] >= stock[x["end"]][0]:
                stock[x["end"]] = (x["filed"], x["val"])
        rpo = {e: v for e, (_, v) in stock.items()}
        for e in ends:
            r = dict(end=e, rev=rev.get(e), ni=near(part["ni"], e), p=near(profit, e), rpo=near(rpo, e),
                     ocf=next((v for q in s["ocf"] if (v := near(q, e)) is not None), None))
            if r["p"] is not None and r["rev"] and abs(r["p"]) > 6 * r["rev"]:
                r["p"] = None
            core = r["p"]
            if core is not None:
                if oneoffs and (hand := near(oneoffs, e)) is not None:
                    core -= hand
                else:
                    for group, sign, only_positive, gain in extra:
                        for tags in group:
                            found = [v for q in tags if (v := near(q, e)) is not None and (v > 0 or not only_positive)]
                            if gain and any(v > 0 for v in found):    # 현금흐름표에서 온 값은 부호가 거꾸로인 때가 있다
                                found = [v for v in found if v > 0]
                            core += sign * max(found, key=abs) if found else 0
            self.rows[e] = {**r, "core": core}

    def back(self, end, n):
        """n분기 전 줄. 음수면 뒤 분기."""
        t = _day(end) - timedelta(days=round(QUARTER * n))
        found = [(abs((_day(e) - t).days), e) for e in self.rows if abs((_day(e) - t).days) <= 20]
        return self.rows[min(found)[1]] if found else None

    def jump(self, end):
        """그 분기가 1년 전보다 얼마나 뛰었나. 비교할 수 없으면 None."""
        x, y = self.rows[end], self.back(end, 4)
        if not y or x["core"] is None or y["core"] is None or not x["rev"] or not y["rev"]:
            return None
        before = [(a["core"] > b["core"]) for n in (1, 2)
                  if (a := self.back(end, n)) and (b := self.back(end, n + 4)) and a["core"] is not None and b["core"] is not None]
        year = [self.back(end, n) for n in range(4)]
        cash = None
        if all(a and a["ocf"] is not None and a["ni"] is not None for a in year):
            ocf = sum(a["ocf"] for a in year)
            cash = ocf >= sum(a["ni"] for a in year) and ocf > 0
        margins = [a["core"] / a["rev"] for n in range(1, 21) if (a := self.back(end, n)) and a["rev"] and a["core"] is not None]
        later = self.back(end, -4)
        return dict(now=x, ago=y, raw=(x["p"] - y["p"]) / y["rev"], core=(x["core"] - y["core"]) / y["rev"],
                    facts=dict(rev=x["rev"] >= 1.1 * y["rev"], run=all(before) if len(before) == 2 else None, cash=cash,
                               margin=x["core"] / x["rev"] <= max(margins) + .05 if len(margins) >= 8 else None,
                               rpo=x["rpo"] >= 1.1 * y["rpo"] if x["rpo"] and y["rpo"] else None),
                    kept=None if not later or later["core"] is None else later["core"] >= x["core"])

    def same_revenue(self, end, ago):
        """두 분기의 매출이 같은 꼬리표에서 나왔나."""
        close = lambda q, e: (v := near(q, e)) is not None and abs(v - self.rows[e]["rev"]) <= .02 * self.rows[e]["rev"]
        return any(close(q, end) and close(q, ago) for q in self.sales)

    def record(self):
        """[크게 뛴 뒤 1년을 지킨 횟수, 크게 뛴 횟수]."""
        past = [j["kept"] for e in self.rows if (j := self.jump(e)) and size(j) >= .05 and j["now"]["core"] > 0
                and j["kept"] is not None and j["ago"]["rev"] >= MIN_REVENUE]
        return [sum(past), len(past)]


def size(j):
    """발표된 증가와 한 번뿐인 항목을 뺀 증가 중 작은 쪽."""
    return min(j["raw"], j["core"])


def score(j):
    s = size(j)
    big = 0 if s <= .02 else min(1, math.log(s / .02) / math.log(50)) * 50
    once = min(1, max(0, 1 - s / j["raw"])) if j["raw"] > 0 else 1
    known = [v for k in FACTS if (v := j["facts"][k]) is not None]
    enough = len(known) >= 3
    return dict(size=big, core=25 * (1 - once), last=25 * sum(known) / len(known) if enough else None, once=once,
                level=["강함", "보통", "약함"][min(2, known.count(False))] if enough else None)


def doubts(b, j, sector, limit):
    """한 번뿐인 이익이거나 숫자가 어긋났을 수 있는 이유들. 하나라도 있으면 "확인 필요"로 따로 알린다.

    limit: 이만큼은 뛰어야 알린다는 기준(0.2 또는 0.5). 공시 숫자만으로 확실히 가를 수 없는 것을 골라낸다."""
    x, y, s, out = j["now"], j["ago"], size(j), []
    if not b.same_revenue(x["end"], y["end"]):
        out.append("tags")          # 두 분기의 매출이 서로 다른 항목에서 왔다
    if s * y["rev"] > x["rev"] - y["rev"]:
        out.append("cost")          # 늘어난 이익이 늘어난 매출보다 크다. 더 판 것만으로는 이렇게 될 수 없다
    around = [a["core"] / a["rev"] for n in range(2, 7) if (a := b.back(x["end"], n)) and a["rev"] and a["core"] is not None]
    if len(around) >= 4 and x["core"] / y["rev"] - statistics.median(around) < limit:
        out.append("base")          # 1년 전 그 분기만 유독 나빴다. 앞뒤 분기와 견주면 기준에 못 미친다
    if (a := near(b.hedges, x["end"])) is not None and s - (a - (near(b.hedges, y["end"]) or 0)) / y["rev"] < limit:
        out.append("hedge")         # 가격 변동에 대비한 계약의 평가이익을 빼면 기준에 못 미친다
    before = b.back(x["end"], 1)
    if sector == "금융" and not ((p := before and b.jump(before["end"])) and size(p) >= limit / 2):
        out.append("bank")          # 금융회사는 주식이나 자산을 판 이익도 매출에 들어간다. 지난 분기에는 안 뛰었다
    return out


def status(j, sc):
    """순위에 넣지 않는 이유. 넣으면 빈 글."""
    if j["now"]["core"] > 0 and j["core"] > 0 and j["raw"] > 0 and sc["once"] < .5 and j["ago"]["rev"] >= MIN_REVENUE:
        return "" if sc["last"] is not None else "자료 부족"
    if j["now"]["core"] <= 0:
        return "적자"
    if j["raw"] <= 0:
        return "감소"
    return "일회성" if j["core"] <= 0 or sc["once"] >= .5 else "매출 작음"
