"""새 사건이 이미 있는 계약과 같은지 점수로 추천한다. 확정은 사람이 한다."""
import datetime as dt

from .names import similarity


def _ref(x):
    return "".join(ch for ch in (x or "").upper() if ch.isalnum()) or None


def score(event, contract, rules):
    """(점수, 이유들). 계약번호가 같으면 바로 1점."""
    if _ref(event.get("external_ref")) and _ref(event.get("external_ref")) == _ref(contract.get("external_ref")):
        return 1.0, ["계약번호가 같음"]
    w, total, why = rules["weights"], 0.0, []
    who = similarity(event.get("counterparty"), contract.get("counterparty"))
    if who is not None and who >= 0.85:
        total += w["counterparty"]
        why.append("상대방이 같음")
    prog = similarity(event.get("program_name"), contract.get("program_name"))
    if prog is not None and prog >= 0.8:
        total += w["program"]
        why.append("사업 이름이 같음")
    a, b = event.get("amount_usd"), contract.get("amount_usd")
    if a and b and abs(a - b) / max(a, b) <= rules["amount_tolerance"]:
        total += w["amount"]
        why.append("금액이 비슷함")
    if event.get("event_date") and contract.get("signed_date"):
        gap = abs((dt.date.fromisoformat(event["event_date"]) - dt.date.fromisoformat(contract["signed_date"])).days)
        if gap <= rules["window_days"]:
            total += w["date"]
            why.append(f"체결일 차이 {gap}일")
    if who is not None and who < 0.5 and total >= rules["suggest_score"]:
        total, why = rules["suggest_score"] - 0.01, why + ["상대방이 달라 추천하지 않음"]
    return round(total, 4), why


def propose(event, contracts, rules):
    """가장 비슷한 계약 하나. verdict: LINK(기본 선택), SUGGEST(확인 필요), NEW."""
    best = max(((*score(event, c, rules), c["contract_id"]) for c in contracts), default=(0.0, [], None),
               key=lambda x: (x[0], x[2] or ""))
    s, why, cid = best
    if s >= rules["auto_link_score"]:
        verdict = "LINK"
    elif s >= rules["suggest_score"]:
        verdict = "SUGGEST"
    else:
        return {"verdict": "NEW", "contract_id": None, "score": s, "reasons": []}
    return {"verdict": verdict, "contract_id": cid, "score": s, "reasons": why}
