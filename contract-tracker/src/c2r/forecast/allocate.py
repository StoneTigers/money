"""계약 금액을 회계분기로 나눈다. 가중치를 곱하기 전 금액이다."""
import datetime as dt

from ..timeutil import add_months

D = dt.date.fromisoformat


def days(a, b):
    """a일부터 b일까지 날 수. 양 끝을 모두 센다."""
    return max(0, (D(b) - D(a)).days + 1)


def overlap(a, b, q):
    return days(max(a, q["period_start"]), min(b, q["period_end"]))


def window(c, terms):
    """계약 기간 (시작, 끝, 추정했는지)."""
    start = c["service_start"]
    if start is None:
        start = c["definitive_by"] or c["signed_date"] or c["first_known"]
        if c["delay_quarters_total"]:
            start = add_months(start, 3 * c["delay_quarters_total"])
    end = c["service_end"]
    if end is None:
        end = (D(start) + dt.timedelta(days=terms[f"Tier{c['tier']}"] - 1)).isoformat()
    return min(start, end), end, c["service_start"] is None or c["service_end"] is None


def spread(amount, c, q, terms):
    """축소·해지 전의 분기 몫 (금액, 겹친 날, 전체 날)."""
    start, end, _ = window(c, terms)
    total = days(start, end)
    if c["recognition_pattern"] == "POINT_IN_TIME":  # 인도할 때 한꺼번에 잡는 매출
        return (amount if q["period_start"] <= end <= q["period_end"] else 0), None, None
    n = overlap(start, end, q)
    return (amount * n / 365 if c["amount_type"] == "ARR_ACV" else amount * n / total), n, total


def firm_and_optional(c, drawn=0):
    """(확정 금액, 한도 가운데 아직 확정되지 않은 금액). 확정분을 모르는 한도 계약은 (None, 전체).

    drawn은 하위 주문이 가져간 금액이다. 하위 주문은 따로 세므로 상위에서 뺀다.
    """
    amt = c["amount_usd"]
    if amt is None:
        return 0, 0
    amt += sum(a for _, a in c["cuts"])  # 축소분은 남은 기간에서 따로 뺀다
    if c["amount_type"] != "CEILING":
        return max(0, amt - drawn), 0
    if c["funded_usd"] is None:
        return None, max(0, amt - drawn)
    firm = min(c["funded_usd"], amt)
    left = amt - firm - drawn
    return max(0, firm + min(0, left)), max(0, left)


def cut_in(c, q, terms, firm):
    """축소와 해지로 이 분기에서 빠지는 금액 (0 이상)."""
    _, end, _ = window(c, terms)
    out = sum(a * overlap(on, end, q) / max(1, days(on, end)) for on, a in c["cuts"])
    on = c["terminated_on"]
    if on:
        if c["terminated_usd"] is not None:  # 남은 금액을 밝힌 경우
            out += c["terminated_usd"] * overlap(on, end, q) / max(1, days(on, end))
        else:
            whole, n, total = spread(firm, c, q, terms)
            if total is None:
                out += whole if on <= end else 0
            elif n:
                out += whole * overlap(max(on, window(c, terms)[0]), end, q) / n
    return out
