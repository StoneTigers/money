"""한 회사의 큰돈 자료를 만든다. 인터넷을 쓰지 않는 순수 계산이다."""
import re
from datetime import timedelta

from .facts import OCF, FlowRule, Value, day

SCHEMA_VERSION = "1.3.0"

RPO = "RevenueRemainingPerformanceObligation"
RPO_PCT = "RevenueRemainingPerformanceObligationPercentage"
CASH = ["CashAndCashEquivalentsAtCarryingValue", "Cash"]
SHORT_INVEST = ["ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
                "DebtSecuritiesCurrent", "HeldToMaturitySecuritiesCurrent",
                "DebtSecuritiesHeldToMaturityAmortizedCostAfterAllowanceForCreditLossCurrent", "OtherShortTermInvestments"]

FLOWS = {
    "operating_cash_flow": FlowRule(first=tuple(OCF)),
    "capex": FlowRule(first=("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
                             "PaymentsToAcquireOtherPropertyPlantAndEquipment", "PaymentsForCapitalImprovements"),
                      one_way=True),
    "acquisitions": FlowRule(first=("PaymentsToAcquireBusinessesNetOfCashAcquired",
                                    "PaymentsToAcquireBusinessesAndInterestInAffiliates",
                                    "PaymentsToAcquireBusinessesGross")),
    "debt_repaid": FlowRule(first=("RepaymentsOfDebt", "RepaymentsOfDebtAndCapitalLeaseObligations"), parts=tuple(
        "RepaymentsOf" + x for x in (
            "LongTermDebt", "SecuredDebt", "SeniorDebt", "UnsecuredDebt", "SubordinatedDebt", "ConvertibleDebt",
            "NotesPayable", "MediumTermNotes", "BankDebt", "LinesOfCredit", "LongTermLinesOfCredit", "ShortTermDebt",
            "ConstructionLoansPayable", "RelatedPartyDebt", "OtherDebt", "OtherLongTermDebt")), one_way=True),
    "new_borrowing": FlowRule(first=("ProceedsFromIssuanceOfDebt", "ProceedsFromDebtNetOfIssuanceCosts"), parts=(
        "ProceedsFromIssuanceOfLongTermDebt", "ProceedsFromIssuanceOfSecuredDebt", "ProceedsFromIssuanceOfSeniorLongTermDebt",
        "ProceedsFromIssuanceOfUnsecuredDebt", "ProceedsFromConvertibleDebt", "ProceedsFromConvertibleNotesPayable",
        "ProceedsFromNotesPayable", "ProceedsFromIssuanceOfMediumTermNotes", "ProceedsFromBankDebt",
        "ProceedsFromLinesOfCredit", "ProceedsFromLongTermLinesOfCredit", "ProceedsFromConstructionLoansPayable",
        "ProceedsFromRelatedPartyDebt", "ProceedsFromOtherDebt"), one_way=True),
}
# 손익계산서. 3개월 값을 직접 적는 것이 보통이다
INCOME = {
    "revenue": FlowRule(first=("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                               "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet")),
    "operating_income": FlowRule(first=("OperatingIncomeLoss",)),
}
INVESTING = FlowRule(first=("NetCashProvidedByUsedInInvestingActivities",
                            "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations"))
SECURITIES_IN = re.compile(r"ProceedsFrom(Sale|Maturit).*(Securities|ShortTermInvestments|OfInvestments).*")
SECURITIES_OUT = re.compile(r"PaymentsToAcquire(MarketableSecurities|AvailableForSaleSecurities.*|HeldToMaturitySecurities"
                            r"|ShortTermInvestments|Investments)")

DEBT_CURRENT = ["LongTermDebtCurrent", "DebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent",
                "ConvertibleNotesPayableCurrent", "NotesPayableCurrent"]
DEBT_NONCURRENT = ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations", "ConvertibleLongTermNotesPayable",
                   "LongTermNotesPayable"]
DEBT_TOTAL = ["LongTermDebt", "DebtLongtermAndShorttermCombinedAmount", "ConvertibleNotesPayable", "NotesPayable",
              "DebtInstrumentCarryingAmount"]
DEBT_PRINCIPAL = ["DebtInstrumentCarryingAmount", "DebtLongtermAndShorttermCombinedAmount"]

M = "LongTermDebtMaturitiesRepaymentsOfPrincipal"
O = "LesseeOperatingLeaseLiabilityPayments"
F = "FinanceLeaseLiabilityPayments"
P = "PurchaseObligation"
OC = "OtherCommitment"
YEARS = ("Two", "Three", "Four", "Five")
# rest = 올해 남은 기간, next = "12개월 안" 꼬리표, years = 2~5년째, after = 그 뒤, total = 합계
SCHEDULES = {
    "debt_maturities": [dict(rest=M + "RemainderOfFiscalYear", next=M + "InNextTwelveMonths",
                             years=[M + "InYear" + y for y in YEARS], after=M + "AfterYearFive", total=DEBT_PRINCIPAL)],
    "operating_leases": [dict(rest=O + "RemainderOfFiscalYear", next=O + "DueNextTwelveMonths",
                              years=[O + "DueYear" + y for y in YEARS], after=O + "DueAfterYearFive", total=[O + "Due"])],
    "finance_leases": [dict(rest=F + "RemainderOfFiscalYear", next=F + "DueNextTwelveMonths",
                            years=[F + "DueYear" + y for y in YEARS], after=F + "DueAfterYearFive", total=[F + "Due"]),
                       dict(rest=None, next=F + "DueInNextRollingTwelveMonths", rolling=True,
                            years=[F + "DueInRollingYear" + y for y in YEARS], after=F + "DueInRollingAfterYearFive",
                            total=[F + "Due"])],
    "purchase": [dict(rest=P + "FutureMinimumPaymentsRemainderOfFiscalYear", next=P + "DueInNextTwelveMonths",
                      years=[P + "DueIn" + y + "Year" for y in ("Second", "Third", "Fourth", "Fifth")],
                      after=P + "DueAfterFifthYear", total=[P]),
                 dict(rest=OC + "sFutureMinimumPaymentsRemainderOfFiscalYear", next=OC + "DueInNextTwelveMonths",
                      years=[OC + "DueIn" + y + "Year" for y in ("Second", "Third", "Fourth", "Fifth")],
                      after=OC + "DueAfterFifthYear", total=[OC])],
}
L = "LessorOperatingLeasePaymentsToBeReceived"
SCHEDULES["lease_receipts"] = [dict(rest=L + "RemainderOfFiscalYear", next=L + "NextTwelveMonths",
                                    years=[L + y + "Years" for y in YEARS], after=L + "Thereafter", total=[L])]
LEASE_LIABILITY = {
    "operating_leases": ("OperatingLeaseLiability", "OperatingLeaseLiabilityCurrent", "OperatingLeaseLiabilityNoncurrent"),
    "finance_leases": ("FinanceLeaseLiability", "FinanceLeaseLiabilityCurrent", "FinanceLeaseLiabilityNoncurrent")}
PURCHASE_TOTALS = ["UnrecordedUnconditionalPurchaseObligationBalanceSheetAmount", "ContractualObligation"]
PURCHASE_FLOW = "LongTermPurchaseCommitmentAmount"

REASONS = {
    "not_tagged": "회사가 이 항목을 표준 꼬리표로 신고한 적이 없어요",
    "stopped": "예전에는 있었지만 최신 보고서에는 없어요",
    "no_full_year": "올해 값만 있고 1년 값을 만들 자료가 부족해요",
    "outdated": "작년 말 표라서 지금 빚 총액과 맞지 않아요",
    "mismatch": "표의 금액이 재무상태표의 임대 부채와 맞지 않아 쓰지 않았어요",
    "in_capex": "이 회사는 설비투자 값에 합쳐 두었어요",
    "cannot_split": "투자 현금흐름을 나눌 자료가 부족해요",
}
DEAL_ITEMS = {"1.01": "중요한 계약 체결", "1.02": "중요한 계약 해지", "2.01": "인수·매각 완료", "2.03": "새 빚 발생",
              "2.04": "빚 조기 상환 사유 발생", "3.02": "주식 추가 발행"}
OFFERING_FORMS = {"424B2", "424B5"}      # 새 주식·채권을 팔거나 내주려고 내는 서류
OFFERING = "424B"
CHANGES_PICTURE = {"2.01", "2.03", "2.04"}


STATED_KEYS = {"rpo", "total_debt", "debt_due"}


class NoData(Exception):
    pass


class Company:
    def __init__(self, facts, link, override=None, big=0.10, n_quarters=12):
        """link(accession) -> 원문 주소."""
        self.f, self.link, self.big_at, self.n = facts, link, big, n_quarters
        ov = override or {}
        self.debt_sum = ov.get("debt_sum")
        self.residual_capex = bool(ov.get("other_investing_is_capex"))
        self.notes = dict(ov.get("notes") or {})
        self.opex_tag = ov.get("operating_expenses_tag")
        skip = set(ov.get("exclude_tags") or [])
        self.flows = {k: r.without(skip) for k, r in FLOWS.items()}
        self.income_rules = {k: r.without(skip) for k, r in INCOME.items()}
        if not facts.quarters:
            raise NoData("분기 현금흐름 자료가 없습니다")
        self.now = facts.quarters[-1]
        # 본문에만 있는 값을 사람이 읽어 적은 것. 그 분기에만 쓴다
        said = ov.get("stated") or {}
        self.stated = {}
        if said.get("period") == self.now.end:
            src = facts.at("Assets", self.now.end)
            for k in STATED_KEYS & set(said):
                self.stated[k] = Value(said[k]["value"], (), self.now.end, None, src and src.accession,
                                       src.filed if src else "", True)
                self.notes[k] = said[k]["note"]
        sec = sorted(facts.tags())
        self.sec_in = [t for t in sec if SECURITIES_IN.fullmatch(t)]
        self.sec_out = [t for t in sec if SECURITIES_OUT.fullmatch(t)]
        self.invest_tags = self._short_invest_tags()

    # 잔액
    def _short_invest_tags(self):
        """본문에만 나오고 이미 현금에 든 값을 거른다 (현금 + 단기 투자가 유동자산보다 크면 이중 계산)."""
        ends = [q.end for q in self.f.quarters[-self.n:]]
        ok = []
        for t in SHORT_INVEST:
            clash = False
            for end in ends:
                v, c, ca = self.f.at(t, end), self.f.first_at(CASH, end), self.f.at("AssetsCurrent", end)
                if v and c and ca and v.value + c.value > ca.value:
                    clash = True
            if not clash:
                ok.append(t)
        return ok

    def liquid(self, end):
        cash, inv = self.f.first_at(CASH, end), self.f.first_at(self.invest_tags, end)
        if cash is None:
            return None, None, inv
        if inv is None:
            return cash, cash, None
        return Value(cash.value + inv.value, cash.tags + inv.tags, end, None, cash.accession, cash.filed, True), cash, inv

    def rpo(self, end):
        return self.f.at(RPO, end) or (self.stated.get("rpo") if end == self.now.end else None)

    def total_debt(self, end):
        """임대는 넣지 않는다. 돌려주는 값: (총액, 1년 안에 갚을 몫 또는 None)."""
        if "total_debt" in self.stated and end == self.now.end:
            return self.stated["total_debt"], None
        at = lambda tags: self.f.first_at(tags, end)
        cur, non = at(DEBT_CURRENT), at(DEBT_NONCURRENT)
        if self.debt_sum:
            got = [v for v in (self.f.at(t, end) for t in self.debt_sum) if v]
            must = {t for t in self.debt_sum if t not in DEBT_CURRENT}    # 한 줄이라도 빠지면 총액이 아니다
            head = next((v.value for v in got if v.tags[0] == self.debt_sum[0]), 0)
            rest = sum(v.value for v in got) - head
            twice = head and abs(head - rest) <= 0.1 * head      # 그 분기에는 첫 꼬리표가 나머지의 합계였다
            return (self._add(got, end) if must <= {v.tags[0] for v in got} and not twice else None), cur
        whole = at(DEBT_TOTAL)
        if cur and non:
            both = self._add([cur, non], end)
            # 합계 꼬리표가 더 크면 다른 빚 줄이 더 있다는 뜻
            return (whole if whole and whole.value > both.value * 1.05 else both), cur
        if whole and non and whole.tags == ("LongTermDebt",) and whole.value >= non.value:
            cur = Value(whole.value - non.value, whole.tags + non.tags, end, None, whole.accession, whole.filed, True)
            return whole, cur
        return (whole if whole and (non is None or whole.value >= non.value) else non), cur

    @staticmethod
    def _add(vals, end):
        if len(vals) == 1:
            return vals[0]
        last = max(vals, key=lambda v: v.filed)
        return Value(sum(v.value for v in vals), tuple(v.tags[0] for v in vals), end, None, last.accession, last.filed, True)

    # 흐름
    def _other_investing(self, get):
        """설비투자, 인수, 유가증권 매매를 뺀 나머지 투자 지출. get(rule) -> Value 또는 None."""
        net = get(INVESTING)
        if net is None:
            return None
        sec = [(get(FlowRule(first=(t,))), s) for tags, s in ((self.sec_out, -1), (self.sec_in, 1)) for t in tags]
        bought = any(v and v.value for v, s in sec if s < 0)
        sold = any(v and v.value for v, s in sec if s > 0)
        known = [get(self.flows[k]) for k in ("capex", "acquisitions")]
        if bought != sold or known[0] is None:
            return None          # 산 것만, 판 것만 보이면 나머지를 믿을 수 없다
        left = -net.value - sum(v.value for v in known if v) + sum(v.value * s for v, s in sec if v)
        if left < 0:
            return None
        return Value(left, net.tags, net.end, net.start, net.accession, net.filed, True)

    def flow(self, key, get):
        if key == "other_investing":
            return None if self.residual_capex else self._other_investing(get)
        v = get(self.flows[key])
        if key == "capex" and self.residual_capex:
            rest = self._other_investing(get)
            if v is None or rest is None:
                return None      # 일부만 있는 값을 전체처럼 내지 않는다
            return Value(v.value + rest.value, v.tags + rest.tags, v.end, v.start, rest.accession, rest.filed, True)
        return v

    # 손익
    def operating_from_expenses(self, q):
        """영업손익 줄이 없는 회사: 매출 - 총영업비용. 비용 합계에 매출원가가 든 회사만 설정에 적는다."""
        sales = self.quarter_income(self.income_rules["revenue"], q)
        cost = sales and self.quarter_income(FlowRule(first=(self.opex_tag,)), q)
        if not cost or (sales.start, sales.end) != (cost.start, cost.end):
            return None
        return Value(sales.value - cost.value, sales.tags + cost.tags, cost.end, cost.start, cost.accession, cost.filed, True)

    def income_at(self, key, q):
        v = self.quarter_income(self.income_rules[key], q)
        return self.operating_from_expenses(q) if v is None and key == "operating_income" and self.opex_tag else v

    def quarter_income(self, rule, q):
        """3개월 값을 직접 쓰고, 없으면(대개 4분기) 누적끼리 뺀다."""
        if q is None or q.prev_end == "":     # 앞 분기 자료가 없으면 분기 시작일을 모른다
            return None
        return self.f.span(rule, q.start, q.end) or self.f.quarter(rule, q)

    def income(self, key):
        """최신 분기 값과 1년 전 같은 분기 값. 1년 전 값은 같은 꼬리표일 때만 낸다."""
        q, rule = self.now, self.income_rules[key]
        v = self.income_at(key, q)
        if v is None:
            tags = list(rule.first)
            seen = any(t in self.f.tags() for t in tags)
            return {**self.missing("stopped" if seen else "not_tagged"), "year_ago": None}
        if self.opex_tag in v.tags:
            old = self.operating_from_expenses(self.f.prior_year(q))
        else:
            old = self.quarter_income(FlowRule(first=v.tags), self.f.prior_year(q))
        return {**self.item(v, key=key), "year_ago": self.item(old, key=key) if old else None}

    # 출력
    def item(self, v, assets=None, key=None, **more):
        if v is None:
            out = dict(value=None, as_of=None, start=None, url=None, tags=[], derived=False)
        else:
            out = dict(value=v.value, as_of=v.end, start=v.start, url=self.link(v.accession), filed=v.filed,
                       tags=list(v.tags), derived=v.derived)
        if assets:
            pct = v.value / assets.value if v and assets.value else None
            out["pct_of_assets"] = None if pct is None else round(pct, 4)
            out["big"] = None if pct is None else pct >= self.big_at
        if key in self.notes and v is not None:
            out["note"] = self.notes[key]
        return {**out, **more}

    def missing(self, reason, last=None, assets=None, **more):
        kept = last and dict(value=last.value, as_of=last.end, start=last.start, url=self.link(last.accession))
        out = self.item(None, None, reason=reason, reason_text=REASONS[reason], last_known=kept or None, **more)
        if assets:
            out.update(pct_of_assets=None, big=None)
        return out

    def flow_item(self, key, assets):
        q = self.now
        v = self.flow(key, lambda r: self.f.year(r, q))
        if v:
            return self.item(v, assets, key)
        if key == "other_investing":
            return self.missing("in_capex" if self.residual_capex else "cannot_split", None, assets)
        ytd = self.flow(key, lambda r: self.f.span(r, q.fy_start, q.end))
        if ytd:
            part = dict(value=ytd.value, start=ytd.start, as_of=ytd.end, url=self.link(ytd.accession))
            return self.missing("no_full_year", None, assets, year_to_date=part)
        for p in reversed(self.f.quarters):
            old = self.f.span(self.flows[key], p.fy_start, p.end)
            if old:
                return self.missing("stopped", old, assets)
        return self.missing("not_tagged", None, assets)

    def balance_item(self, v, tags, assets, key):
        if v:
            return self.item(v, assets, key)
        last = self.f.last_instant(tags)
        return self.missing("stopped" if last else "not_tagged", last, assets)

    # 앞으로 낼 돈
    def _fy_end(self, ahead):
        """지금 회계연도에서 ahead년 뒤의 회계연도 말."""
        start = day(self.now.fy_start)
        end = max((q.end for q in self.f.quarters if q.number == 4), default=None)
        base = day(end) if end else start - timedelta(days=1)
        year = base.year + (self.now.fiscal_year - next((q.fiscal_year for q in self.f.quarters if q.end == end),
                                                        self.now.fiscal_year - 1)) + ahead
        before = base.replace(day=1) - timedelta(days=1)
        this = (base.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        month_end = min(before, this, key=lambda d: abs((d - base).days))   # 52/53주 회계연도는 가까운 월말로
        nxt = (month_end.replace(year=year, day=1) + timedelta(days=32)).replace(day=1)
        return (nxt - timedelta(days=1)).isoformat()

    def schedule(self, spec, end, annual):
        """만기 표 하나를 연도별 칸으로. 분기 보고서의 '12개월 안' 꼬리표는 대개 달력 연도다."""
        at = lambda t: self.f.at(t, end) if t else None
        rest, nxt = at(spec["rest"]), at(spec["next"])
        years, after, total = [at(t) for t in spec["years"]], at(spec["after"]), self.f.first_at(spec["total"], end)
        if nxt is None and rest is None and not any(years):
            return None
        fy, rows = self.now.fiscal_year, []
        guessed = False
        done = 0 if annual and self.now.number != 4 else 1      # 표가 작년 말 것이면 첫 칸이 올해
        if spec.get("rolling"):
            seq = [("12개월 안", None, nxt)] + [(f"{i}년째", None, v) for i, v in enumerate(years, 2)]
        elif annual:
            seq = [(f"FY{fy + done + i}", self._fy_end(done + i), v) for i, v in enumerate([nxt] + years)]
        else:
            seq = [(f"FY{fy} 남은 기간", self._fy_end(0), rest)]
            if rest is None:
                guessed = True       # 첫 칸에 '12개월 안'이 붙었지만 실제로는 올해 남은 기간
                seq = [(f"FY{fy} 남은 기간", self._fy_end(0), nxt)]
                seq += [(f"FY{fy + i}", self._fy_end(i), v) for i, v in enumerate(years, 1)]
            else:
                seq += [(f"FY{fy + 1 + i}", self._fy_end(1 + i), v) for i, v in enumerate([nxt] + years)]
        for label, through, v in seq:
            rows.append(dict(label=label, through=through, value=v.value if v else None))
        while rows and rows[-1]["value"] is None:
            rows.pop()
        known = sum(r["value"] for r in rows if r["value"] is not None)
        gap = any(r["value"] is None for r in rows)
        later, made = after and after.value, False
        if total and total.value < known * 0.98:
            total = None             # 합계 꼬리표가 다른 것을 가리킨다
        if later is None and total and not gap:
            later, made = max(0, total.value - known), True
        rows.append(dict(label="그 뒤", through=None, value=later))
        one = next(v for v in [nxt, rest] + years if v)
        whole = total.value if total else (known + later if later is not None and not gap else None)
        return dict(rows=rows, total=whole, partial_total=known, one=one, first_label_inferred=guessed, later_derived=made)

    def obligation(self, key, assets, debt_now):
        q, specs = self.now, SCHEDULES[key]
        fy_end = next((x for x in reversed(self.f.quarters) if x.number == 4), None)
        table, end = None, q.end
        for s in specs:
            table = table or self.schedule(s, q.end, q.number == 4)
        single = None
        if table is None:
            single = self._single(key, q.end)
        if table is None and single is None and q.number != 4 and fy_end:
            # 연차 보고서에만 싣는 표. 작년 같은 분기에는 실었다면 끊긴 것이므로 쓰지 않는다
            end = fy_end.end
            for s in specs:
                table = table or self.schedule(s, end, True)
            if table is None:
                single = self._single(key, end)
            p = self.f.prior_year(q)
            before = p and (any(self.schedule(s, p.end, False) for s in specs)
                            or self._single(key, p.end))
            if (table or single) and before:
                last = single or Value(table["total"] if table["total"] is not None else table["partial_total"],
                                       table["one"].tags, end, None, table["one"].accession)
                return self.missing("stopped", last, assets, schedule=[])
            if table and key == "debt_maturities" and debt_now:
                old = table["total"] if table["total"] is not None else table["partial_total"]
                if abs(old - debt_now.value) > 0.25 * max(old, debt_now.value):
                    return self.missing("outdated", Value(old, table["one"].tags, end, None, table["one"].accession),
                                        assets, schedule=[])
        if table is None and single is None:
            tags = [t for s in specs for t in [s["next"], s["rest"], *s["years"]] if t]
            if key == "purchase":
                tags += [P, OC, *PURCHASE_TOTALS]
            last = self.f.last_instant(tags) if key == "purchase" else None
            seen = last or any(t in self.f.tags() for t in tags)
            return self.missing("stopped" if seen else "not_tagged", last, assets, schedule=[])
        more = dict(is_latest_quarter=end == q.end)
        if single:
            return self.item(single, assets, key, schedule=[], partial_total=single.value, **more)
        one, fixed = table["one"], False
        if key in LEASE_LIABILITY and table["total"] is not None:
            fixed = self._check_lease(key, table, end)
            if fixed is None:
                return self.missing("mismatch", None, assets, schedule=[])
        v = None if table["total"] is None else Value(table["total"], one.tags, end, None, one.accession, one.filed, True)
        out = self.item(v, assets, key)
        out.update(as_of=end, url=self.link(one.accession), filed=one.filed, tags=list(one.tags), schedule=table["rows"],
                   partial_total=table["partial_total"], first_label_inferred=table["first_label_inferred"],
                   later_derived=table["later_derived"], **more)
        if fixed:
            out["note"] = "회사가 천 달러 단위를 달러로 잘못 신고해 1,000을 곱해 바로잡음"
        if v is None:            # 합계는 몰라도 보이는 것만으로 10%를 넘으면 큰 돈이다
            pct = table["partial_total"] / assets.value if assets and assets.value else None
            out["big"] = True if pct is not None and pct >= self.big_at else None
        return out

    def _check_lease(self, key, table, end):
        """앞으로 낼 임대료 합은 임대 부채보다 작을 수 없다. 1,000배 틀린 신고는 고치고 True, 다른 문제면 None."""
        whole, cur, non = (self.f.at(t, end) for t in LEASE_LIABILITY[key])
        book = max(whole.value if whole else 0, cur.value + non.value if cur and non else 0)
        if table["total"] >= 0.9 * book:
            return False
        if not 0.9 * book <= table["total"] * 1000 <= 4 * book:
            return None
        for r in table["rows"]:
            r["value"] = None if r["value"] is None else r["value"] * 1000
        table["total"] *= 1000
        table["partial_total"] *= 1000
        return True

    def _single(self, key, end):
        """연도별 표 없이 합계만 적은 회사."""
        if key == "lease_receipts":
            return self.f.at(L, end)
        if key != "purchase":
            return None
        return self.f.first_at([P, OC, *PURCHASE_TOTALS], end) or self.f.commitment(PURCHASE_FLOW, end)

    # 1년 안에 갚을 빚
    def debt_due(self, current, maturities, total):
        q = self.now
        current = self.stated.get("debt_due") or current
        if current:
            return self.item(current, key="debt_due", basis="balance_sheet_current",
                             through=(day(q.end) + timedelta(days=365)).isoformat())
        rows = maturities["schedule"][:2]
        if maturities.get("is_latest_quarter") and len(rows) == 2 and all(r["value"] is not None for r in rows):
            v = Value(sum(r["value"] for r in rows), tuple(maturities["tags"]), q.end, None, None, maturities["filed"], True)
            return {**self.item(v), "url": maturities["url"], "basis": "maturity_table", "through": rows[1]["through"]}
        return self.missing("stopped" if self.f.last_instant(DEBT_CURRENT) else "not_tagged", None,
                            basis=None, through=None, at_most=total.value if total else None)

    @staticmethod
    def affordability(liquid, ocf, capex, due, events):
        """지금 쓸 수 있는 돈 + 1년 영업현금흐름 - 1년 설비투자 - 곧 갚을 빚. 더하고 빼기만 한다.

        due가 비었어도 빚 총액을 알면, 전부 갚는다고 쳐도 남는지 본다.
        """
        steps = [("liquid", 1, liquid), ("operating_cash_flow", 1, ocf), ("capex", -1, capex), ("debt_due", -1, due)]
        rows = [dict(key=k, sign=s, value=x["value"]) for k, s, x in steps]
        gone = [r["key"] for r in rows if r["value"] is None]
        before = None if set(gone) - {"debt_due"} else sum(r["value"] * r["sign"] for r in rows if r["key"] != "debt_due")
        left = None if gone else sum(r["value"] * r["sign"] for r in rows)
        worst = None
        if left is not None:
            status = "covered" if left >= 0 else "short"
        elif before is None:
            status = "unknown"
        elif before < 0:
            status = "short"               # 빚을 빼기 전에 이미 모자란다
        else:
            cap = due.get("at_most")
            worst = None if cap is None else before - cap
            status = "covered" if worst is not None and worst >= 0 else "covered_debt_unknown"
        return dict(status=status, remaining=left, remaining_before_debt=before, remaining_if_all_debt_repaid=worst,
                    steps=rows, missing=gone, debt_due_through=due.get("through"),
                    assumption="지난 1년과 똑같이 벌고 쓴다면. 예측이 아니며, 이미 끝난 인수와 임대·구매 약정은 빼지 않았음",
                    changed_after_period=any(CHANGES_PICTURE & set(e["items"]) for e in events))

    def trend(self):
        rows = []
        for q in self.f.quarters[-self.n:]:
            get = lambda r, q=q: self.f.quarter(r, q)
            flows = {k: self.flow(k, get) for k in ("operating_cash_flow", "capex", "acquisitions", "debt_repaid", "new_borrowing")}
            bal = dict(rpo=self.rpo(q.end), liquid=self.liquid(q.end)[0], total_debt=self.total_debt(q.end)[0],
                       total_assets=self.f.at("Assets", q.end))
            src = bal["total_assets"] or self.f.span(self.flows["operating_cash_flow"], q.fy_start, q.end)
            flows.update({k: self.income_at(k, q) for k in self.income_rules})
            rows.append(dict(label=q.label, start=q.start if q.prev_end != "" else None, end=q.end,
                             url=self.link(src.accession) if src else None,
                             **{k: v.value if v else None for k, v in {**bal, **flows}.items()}))
        return rows

    def build(self, events):
        q, f = self.now, self.f
        assets = f.at("Assets", q.end)
        liquid, cash, inv = self.liquid(q.end)
        debt, current = self.total_debt(q.end)
        rpo = self.rpo(q.end)
        pct = f.at(RPO_PCT, q.end)
        share = None
        if rpo and pct:
            share = pct.value / 100 if pct.value > 1 else pct.value
        flows = {k: self.flow_item(k, assets) for k in (*FLOWS, "other_investing")}
        for k in ("operating_cash_flow", "new_borrowing"):   # 지출이 아니라 표시를 붙이지 않는다
            flows[k].pop("big", None)
        obligations = {k: self.obligation(k, assets, debt) for k in SCHEDULES}
        lease_receipts = obligations.pop("lease_receipts")
        due = self.debt_due(current, obligations["debt_maturities"], debt)
        money = self.balance_item(liquid, CASH, None, "liquid")
        money.update(cash=cash.value if cash else None, short_term_investments=inv.value if inv else None)
        debt_tags = self.debt_sum or DEBT_NONCURRENT + DEBT_TOTAL
        debt_item = self.balance_item(debt, debt_tags, assets, "total_debt")
        # 1년 안에 갚을 몫이 따로 안 보여 장기 몫만 잡힌 경우
        debt_item["long_term_part_only"] = bool(debt and len(debt.tags) == 1 and debt.tags[0] in DEBT_NONCURRENT)
        return dict(
            period=dict(label=q.label, start=q.start, end=q.end),
            income={k: self.income(k) for k in INCOME},
            incoming=dict(rpo={**self.balance_item(rpo, [RPO], assets, "rpo"), "within_12m_pct": share},
                          lease_receipts=lease_receipts),
            position=dict(liquid=money, total_assets=self.balance_item(assets, ["Assets"], None, "total_assets"),
                          total_debt=debt_item),
            last_year=flows, obligations=obligations, debt_due_soon=due,
            affordability=self.affordability(money, flows["operating_cash_flow"], flows["capex"], due, events),
            events_after_period=events, trend=self.trend())


def deal_events(filings, after):
    """최신 분기 말 뒤에 나온, 돈 흐름을 바꿀 수 있는 8-K와 주식·채권 발행 서류."""
    out, offered = [], {}
    for x in filings:
        if x.form in OFFERING_FORMS and x.filed > after:
            if x.filed in offered:       # 같은 날 여러 장을 내면 한 줄로 보이고 나머지 주소만 남긴다
                offered[x.filed].setdefault("others", []).append(x.primary_url)
                continue
            offered[x.filed] = row = dict(date=x.filed, filed=x.filed, form=x.form, items=[OFFERING],
                                          labels=["새 주식·채권 발행 서류 제출"], url=x.primary_url)
            out.append(row)
        hit = [i for i in x.items if i in DEAL_ITEMS]
        if x.form.startswith("8-K") and hit and (x.report_date or x.filed) > after:
            out.append(dict(date=x.report_date or x.filed, filed=x.filed, form=x.form, items=hit,
                            labels=[DEAL_ITEMS[i] for i in hit], url=x.primary_url))
    return out
