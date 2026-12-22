"""LLM 답을 그대로 믿지 않고 원문과 맞춰 본다. 토큰을 쓰지 않는 코드 검사다."""
import datetime as dt
import re

from .money import find_money

ENUM = {
    "event_class": ("CUSTOMER_CONTRACT", "FINANCING", "M_AND_A", "DEBT", "SUPPLIER", "OTHER"),
    "event_type": ("NEW", "UPGRADE", "AMENDMENT", "OPTION_EXERCISE", "RE_MENTION", "DELAY", "TERMINATION", "REDUCTION"),
    "amount_type": ("TCV", "ARR_ACV", "CEILING", "UNDISCLOSED", "TERMINATION"),
    "recognition_pattern": ("STRAIGHT_LINE", "POINT_IN_TIME", "MILESTONE", "USAGE"),
    "can_cancel": ("YES", "NO", "UNKNOWN"),
}
TEXT = ("counterparty", "program_name", "external_ref", "amount_original")
DATES = ("event_date", "service_start", "service_end")
INTS = ("amount_usd", "funded_usd", "termination_fee_usd", "delay_quarters")


def _nul(t):
    return {"anyOf": [t, {"type": "null"}]}


_PROPS = {
    **{k: {"type": "string", "enum": list(v)} for k, v in ENUM.items()},
    **{k: _nul({"type": "string"}) for k in TEXT + DATES},
    **{k: _nul({"type": "integer"}) for k in INTS},
    "tier": _nul({"type": "integer", "enum": [1, 2, 3]}),
    "quote": {"type": "string"},
    "assumptions": {"type": "array", "items": {"type": "string"}},
    "confidence": {"type": "number"},
}
RESPONSE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["events"],
    "properties": {"events": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": list(_PROPS), "properties": _PROPS}}},
}


# '$515M in Neutron launch contracts' 같은 여러 계약의 합계. 개별 계약으로 넣으면 수주잔고와 겹친다
SUM_OF_MANY = re.compile(r"\$\s?[\d.,]+\s?\w*\s(in|of)\s[^.$]{0,60}\b(contracts|orders|bookings|awards|backlog)\b"
                         r"|\$\s?[\d.,]+\s?\w*\s(across|over|from)\s(two|three|four|five|six|several|multiple|\d+)\s[^.$]{0,30}\b(contracts|orders|awards)\b", re.I)


def squash(s):
    s = s.translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "\xa0": " ", "|": " "}))
    return re.sub(r"\s+", " ", s).strip().lower()


def _date(v):
    try:
        return dt.date.fromisoformat(v).isoformat()
    except (TypeError, ValueError):
        return None


def check_event(raw, source, published):
    """한 사건을 검사해 (고친 사건, 문제 목록)을 돌려준다. 문제가 있으면 확신도를 낮춘다."""
    e, bad = dict(raw), []
    for k, allowed in ENUM.items():
        if e.get(k) not in allowed:
            if k in ("event_class", "event_type"):
                return None, [f"{k} 값이 잘못됨: {e.get(k)!r}"]
            e[k] = {"amount_type": "UNDISCLOSED", "recognition_pattern": None, "can_cancel": "UNKNOWN"}[k]
    if not isinstance(e.get("quote"), str) or not e["quote"].strip():
        return None, ["인용문이 비어 있음"]
    e["assumptions"] = [str(a) for a in e.get("assumptions") or []]
    if squash(e["quote"]) not in squash(source):
        bad.append("인용문이 원문에 그대로 있지 않음")
    for k in DATES:
        if e.get(k) and not _date(e[k]):
            bad.append(f"{k} 날짜 형식이 잘못됨: {e[k]}")
            e[k] = None
    if e.get("event_date") and e["event_date"] > published[:10]:
        bad.append("체결일이 공표일보다 늦음")
        e["event_date"] = None
    if e.get("service_start") and e.get("service_end") and e["service_start"] > e["service_end"]:
        bad.append("계약 기간의 시작이 끝보다 늦음")
        e["service_start"] = e["service_end"] = None
    for k in INTS:
        v = e.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
            bad.append(f"{k} 값이 잘못됨: {v}")
            e[k] = None
        elif v is not None:
            e[k] = int(v)
    _check_amount(e, source, bad)
    if e["event_class"] == "CUSTOMER_CONTRACT" and SUM_OF_MANY.search(e["quote"]):
        bad.append("여러 계약의 합계로 보임. 개별 계약이 아니면 제외하세요")
    if e.get("tier") not in (1, 2, 3):
        e["tier"] = None
    try:
        conf = min(1.0, max(0.0, float(e.get("confidence"))))
    except (TypeError, ValueError):
        conf = 0.0
    if any("추정" in a for a in e["assumptions"]):
        conf = min(conf, 0.7)
    # 인용문이 없는 것은 지어낸 것일 수 있어 가장 낮게 둔다
    e["confidence"] = 0.0 if any("인용문" in b for b in bad) else (min(conf, 0.5) if bad else conf)
    e["assumptions"] += [f"[자동 검사] {b}" for b in bad]
    return e, bad


def _check_amount(e, source, bad):
    amt = e.get("amount_usd")
    if amt is None:
        e["amount_type"] = "TERMINATION" if e["amount_type"] == "TERMINATION" else "UNDISCLOSED"
        return
    said = [v for _, v in find_money(e.get("amount_original") or "")]
    known = {v for _, v in find_money(source)}
    if len(said) == 1 and said[0] != amt and said[0] in known:
        bad.append(f"금액 단위가 원문과 달라 고침: {amt} → {said[0]}")
        amt = e["amount_usd"] = said[0]
    if amt not in known:
        bad.append("원문에 없는 금액")
    if e["amount_type"] == "UNDISCLOSED":
        bad.append("금액이 있는데 비공개로 표시됨")
        e["amount_type"] = "TCV"
