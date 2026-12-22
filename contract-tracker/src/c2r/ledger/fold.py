"""승인된 사건을 공표 순서대로 접어 계약의 현재 모습을 만든다.

같은 계약의 금액은 더하지 않고 바꾼다. MOU 4천만 → 본계약 3,650만이면 3,650만 하나만 남는다.
"""
from ..timeutil import add_months
from .names import normalize_name

STAGE = {1: "DEFINITIVE", 2: "CONDITIONAL", 3: "MOU"}
COPY = ("counterparty", "program_name", "external_ref", "funded_usd", "service_start", "service_end",
        "recognition_pattern", "can_cancel", "termination_fee_usd")
CONTRACT_COLUMNS = ("contract_id", "parent_contract_id", "relation_to_parent", "counterparty", "counterparty_norm",
                    "program_name", "external_ref", "stage", "tier", "amount_type", "amount_usd", "funded_usd",
                    "signed_date", "service_start", "service_end", "term_is_assumed", "recognition_pattern",
                    "can_cancel", "termination_fee_usd", "cancel_risk_note", "rpo_absorbed_quarter")
# 상위 계약의 한도 안에서 나온 주문이라, 상위 금액에서 같은 만큼 빼야 하는 관계
DRAWS_PARENT = ("TASK_ORDER", "OPTION_EXERCISE")


class FoldError(Exception):
    pass


def _set_terms(c, e):
    for k in COPY:
        if e.get(k) is not None:
            c[k] = e[k]
    if e.get("tier"):
        c["tier"] = e["tier"]
        c["stage"] = STAGE[e["tier"]]
    if e.get("amount_usd") is not None and e.get("amount_type") not in (None, "TERMINATION", "UNDISCLOSED"):
        c["amount_usd"], c["amount_type"] = e["amount_usd"], e["amount_type"]


def _says_nothing_new(c, e):
    """이미 아는 계약을 새 계약처럼 다시 소개한 글인가. 단계가 오르지 않고 금액도 10% 안에서 같으면 재언급이다."""
    if e["event_type"] != "NEW" or (e.get("tier") or 3) < c["tier"]:
        return False
    a, b = e.get("amount_usd"), c["amount_usd"]
    return a is None or (b is not None and abs(a - b) <= 0.1 * max(a, b))


def _day(e):
    return e.get("event_date") or e["filing_or_pub_date"][:10]


def _apply(c, e):
    kind = "RE_MENTION" if _says_nothing_new(c, e) else e["event_type"]
    if kind in ("NEW", "UPGRADE", "AMENDMENT", "OPTION_EXERCISE"):
        before = c["tier"]
        _set_terms(c, e)
        if e.get("amount_usd") is not None:
            c["cuts"] = []  # 새 총액에는 앞선 축소가 이미 반영되어 있다
        # 체결일은 단계가 올라갈 때만 새로 잡는다. RPO에 들어간 분기를 정하는 날짜라서다
        if e.get("event_date") and (c["signed_date"] is None or (e.get("tier") and e["tier"] < before)):
            c["signed_date"] = e["event_date"]
    elif kind == "DELAY":
        n = e.get("delay_quarters") or 1
        c["delay_quarters_total"] += n
        for k in ("service_start", "service_end"):
            if c[k]:
                c[k] = add_months(c[k], 3 * n)
    elif kind == "REDUCTION":
        if c["amount_usd"] is not None and e.get("amount_usd"):
            cut = min(c["amount_usd"], e["amount_usd"])
            c["amount_usd"] -= cut
            c["cuts"] = c["cuts"] + [(_day(e), cut)]
    elif kind == "TERMINATION":
        c["stage"] = "TERMINATED"
        c["terminated_on"] = _day(e)
        c["terminated_usd"] = e.get("amount_usd")
    # RE_MENTION은 기록만 남는다


def _quarter_of(day, calendar):
    for q in calendar:
        if day and q["period_start"] <= day <= q["period_end"]:
            return q["fiscal_quarter"]
    return None


def fold_contracts(events, calendar=()):
    """events: 검토 상태가 입혀진 사건들. 승인되지 않은 것은 무시한다."""
    ok = [e for e in events if e["review_status"] in ("APPROVED", "EDITED")
          and e["event_class"] == "CUSTOMER_CONTRACT" and e.get("contract_id")]
    ok.sort(key=lambda e: (e["filing_or_pub_date"], e["event_key"]))
    out = {}
    for e in ok:
        cid = e["contract_id"]
        c = out.get(cid)
        if c is None:  # 첫 기록은 종류와 상관없이 계약을 연다
            c = out[cid] = dict.fromkeys(CONTRACT_COLUMNS) | {
                "contract_id": cid, "ticker": e.get("ticker"), "tier": e.get("tier") or 3, "stage": STAGE[e.get("tier") or 3],
                "amount_type": "UNDISCLOSED", "term_is_assumed": 0, "recognition_pattern": "STRAIGHT_LINE",
                "can_cancel": "UNKNOWN", "delay_quarters_total": 0, "terminated_on": None, "terminated_usd": None, "definitive_by": None,
                "cuts": [], "first_known": _day(e), "opened_by_cut": e["event_type"] in ("TERMINATION", "REDUCTION"), "has_award": False, "event_keys": []}
            # 해지·축소로 처음 알게 된 계약이면 그 금액은 '줄어든 금액'이지 계약 금액이 아니다
            shrinking = e["event_type"] in ("TERMINATION", "REDUCTION")
            _set_terms(c, {**e, "amount_usd": None} if shrinking else e)
            c["signed_date"] = None if shrinking else e.get("event_date")
            if e["event_type"] in ("TERMINATION", "DELAY"):
                _apply(c, e)
            elif shrinking and e.get("amount_usd"):
                c["cuts"] = [(_day(e), e["amount_usd"])]
        else:
            _apply(c, e)
        for k in ("parent_contract_id", "relation_to_parent"):
            if e.get(k):
                c[k] = e[k]
        # 본계약이 된 날. 원문에 체결일이 없으면 알려진 날을 쓴다(늦어도 그날까지는 서명했다)
        if c["tier"] == 1 and c["definitive_by"] is None:
            c["definitive_by"] = _day(e)
        c["has_award"] |= e["event_type"] in ("NEW", "UPGRADE", "AMENDMENT", "OPTION_EXERCISE")
        c["event_keys"].append(e["event_key"])
        c["last_event_key"] = e["event_key"]
        c["updated_at"] = e["filing_or_pub_date"]
    for c in out.values():
        c["counterparty_norm"] = normalize_name(c["counterparty"])
        # 분기 말까지 서명한 본계약은 그 분기 RPO에 이미 들어 있다고 본다
        if c["tier"] == 1:
            c["rpo_absorbed_quarter"] = _quarter_of(c["definitive_by"], calendar)
        if c["can_cancel"] == "YES":
            fee = c["termination_fee_usd"]
            c["cancel_risk_note"] = "고객이 해지할 수 있음" + (f", 해지 수수료 ${fee:,}" if fee else "")
    _parents(out)
    return out


def _parents(contracts):
    """하위 주문만큼 상위 한도를 줄인 금액(exclusive_amount_usd)을 계산한다. 이중 집계를 막는 값이다."""
    for c in contracts.values():
        c["exclusive_amount_usd"] = c["amount_usd"]
        seen, p = {c["contract_id"]}, c["parent_contract_id"]
        while p:
            if p in seen:
                raise FoldError(f"상위 계약이 서로 물려 있습니다: {c['contract_id']}")
            seen.add(p)
            p = contracts[p]["parent_contract_id"] if p in contracts else None
    for c in contracts.values():
        parent = contracts.get(c["parent_contract_id"])
        if parent and c["relation_to_parent"] in DRAWS_PARENT and parent["exclusive_amount_usd"] is not None and c["amount_usd"]:
            parent["exclusive_amount_usd"] = max(0, parent["exclusive_amount_usd"] - c["amount_usd"])
