"""실적이 나온 뒤의 자동 보정. 자료가 적을수록 시작값 쪽으로 당긴다(수축).

전망치가 있는 분기에서는 이 보정이 '버릇 보정'이다: 회사가 지난 분기들에 자기 전망치를 얼마나 넘기거나 밑돌았는지 반영한다.
"""
import math
from statistics import median

from ..ledger.fold import fold_contracts
from .engine import OK_EVENT, SCN, default_weights


def slippage(events, scoring):
    """승인된 계약 가운데 일정이 밀린 비율."""
    cs = [c for c in fold_contracts(events).values() if c["has_award"]]
    late = [c["delay_quarters_total"] for c in cs if c["delay_quarters_total"]]
    p = scoring["calibration"]["prior_slip"]
    return {"n": len(cs), "rate": len(late) / len(cs) if cs else None, "avg_quarters": sum(late) / len(late) if late else None,
            "applied": (p["alpha"] + len(late)) / (p["alpha"] + p["beta"] + len(cs))}


def pr_reliability(events, scoring):
    """처음 발표한 금액이 본계약으로 얼마나 바뀌었나. 결과가 정해진 계약만 센다(본계약 = 비율, 무산 = 0)."""
    first = {}
    for e in events:
        if e["event_class"] == "CUSTOMER_CONTRACT" and e.get("contract_id"):
            first.setdefault(e["contract_id"], e)
    got = {1: [], 2: [], 3: []}
    for cid, c in fold_contracts(events).items():
        t0, a0 = first[cid].get("tier"), first[cid].get("amount_usd")
        if not c["has_award"] or not t0 or c["opened_by_cut"]:
            continue
        if c["terminated_on"]:
            got[t0].append(0.0)
        elif t0 > 1 and c["tier"] == 1:
            got[t0].append(min(1.0, c["amount_usd"] / a0) if a0 and c["amount_usd"] is not None else 1.0)
    k, weights = scoring["calibration"]["shrink_k"]["tier"], default_weights(scoring)
    for t, xs in got.items():
        if not xs:
            continue
        old = weights[t]["base"]
        ratio = (sum(xs) + k * old) / (len(xs) + k) / old
        for s in SCN:
            lo, hi = scoring["tiers"][t][s]["range"]
            weights[t][s] = min(hi, max(lo, weights[t][s] * ratio))
    every = [x for xs in got.values() for x in xs]
    return {"n": len(every), "score": sum(every) / len(every) if every else None, "weights": weights}


def _global_prior(others, c):
    """다른 종목들의 평소 오차. 한두 종목의 특이한 사정(인수 등)이 번지지 않게 종목별 중앙값의 중앙값을 쓴다."""
    by = {}
    for tk, e in others:
        by.setdefault(tk, []).append(e)
    if len(others) < c["prior_min_n"] or len(by) < c["prior_min_tickers"]:
        return c["prior_bias"]
    return median(median(v) for v in by.values())


def adjustment(errors, in_band, others, scoring, move=True):
    """지난 오차 ln(실제/보정 전 Base)로 Base의 위치와 범위의 폭을 정한다. move=False면 폭만 정하고 Base는 그대로 둔다."""
    c = scoring["calibration"]
    n, kb = len(errors), c["shrink_k"]["bias"]
    mean = sum(errors) / n if n and move else 0.0
    prior = _global_prior(others, c) if move else 0.0
    b = n / (n + kb) * mean + kb / (n + kb) * prior
    cap = c["max_bias_shift"]
    b = min(math.log(1 + cap), max(math.log(1 - cap), b))
    m = c["prior_sigma_weight"]
    sigma = math.sqrt((m * c["prior_sigma"] ** 2 + sum((e - mean) ** 2 for e in errors)) / (m + n))
    kc, goal = c["shrink_k"]["coverage"], c["target_coverage"]
    cover = (sum(in_band) + kc * goal) / (len(in_band) + kc)
    lo, hi = c["width_multiplier_range"]
    return {"bias": b, "sigma": sigma, "width": min(hi, max(lo, 1 + goal - cover)), "n": n}


def apply(raw, adj, scoring):
    """보정한 [Bear, Base, Bull]. 시나리오 폭과 과거 오차 폭 가운데 넓은 쪽을 쓴다."""
    k, z = math.exp(adj["bias"]), scoring["calibration"]["z"] * adj["sigma"]
    base = raw["base"] * k
    low = min(raw["bear"] * k, base * math.exp(-z))
    high = max(raw["bull"] * k, base * math.exp(z))
    return {"bear": max(0.0, base - adj["width"] * (base - low)), "base": base, "bull": base + adj["width"] * (high - base)}


def learned(events, scoring):
    ok = [e for e in events if e["review_status"] in OK_EVENT]
    return slippage(ok, scoring), pr_reliability(ok, scoring)
