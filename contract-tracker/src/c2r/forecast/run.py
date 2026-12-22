"""예측 한 건, 걸어가며 하는 과거 검증(walk-forward), 성적 집계."""
import hashlib
import json
import math

from ..store import pit
from ..timeutil import day_before, to_cutoff
from . import calibrate
from .engine import SCN, NoForecast, Snapshot, anchored, known_quarters


def scoring_hash(scoring):
    return hashlib.sha256(json.dumps(scoring, sort_keys=True).encode()).hexdigest()[:12]


def snapshot(con, ticker, include_pending=False):
    base = [dict(r) for r in con.execute("SELECT * FROM earnings_baselines WHERE ticker=?", (ticker,))]
    ev = [dict(r) for r in con.execute("SELECT * FROM contract_events WHERE ticker=? ORDER BY filing_or_pub_date, event_id", (ticker,))]
    return Snapshot(ticker, pit.calendar(con, ticker), base, ev, include_pending)


def _raw(snap, as_of, scoring):
    cutoff = to_cutoff(as_of)
    slip, pr = calibrate.learned([e for e in snap.events if e["filing_or_pub_date"] <= cutoff], scoring)
    f = anchored(snap, as_of, scoring, pr["weights"], slip["applied"])
    f["slippage"], f["pr"] = slip, pr
    return f


def walk(snap, scoring, cutoff, others=()):
    """실적이 나온 분기마다 발표 하루 전으로 돌아가 예측하고 채점한다. others = [(종목, 실적 공표 시각, 오차, 기준의 종류)]"""
    key = (scoring_hash(scoring), cutoff, tuple(others))
    if key in snap._cache:
        return snap._cache[key]
    rows = []
    for m in known_quarters(snap, cutoff)[1:]:
        as_of = day_before(m["first_pub"])
        try:
            f = _raw(snap, as_of, scoring)
        except NoForecast:
            continue
        if f["target"]["fiscal_quarter"] != m["fiscal_quarter"] or not f["raw"]["base"]:
            continue
        done = [r for r in rows if r["published"] <= f["as_of_date"]]
        rows.append(_score(finish(f, done, others, scoring), m, as_of))
    snap._cache[key] = rows
    return rows


def finish(f, done, others, scoring):
    # 버릇은 전망치가 있던 분기에서만 배운다. 직전 분기 매출을 기준으로 쓴 분기는 Base를 옮기지 않고 범위의 폭만 배운다
    kind = f["anchor_source"]
    done = [r for r in done if r["forecast"]["anchor_source"] == kind]
    adj = calibrate.adjustment([r["log_error"] for r in done], [r["in_band"] for r in done],
                               [(tk, e) for tk, at, e, k in others if at <= f["as_of_date"] and k == kind], scoring, move=kind == "GUIDANCE")
    if len(done) < scoring["non_rpo"]["lookback_quarters"]:
        f["flags"].append("LOW_DATA")
    final = calibrate.apply(f["raw"], adj, scoring)
    f["range"] = {s: round(final[s]) for s in SCN}
    for s in SCN:  # 항목을 더하면 예측값과 1달러까지 같게 만든다
        comp = {k: round(v) for k, v in f["components"][s].items()}
        comp["calibration"] = f["range"][s] - sum(comp.values())
        f["components"][s] = comp
    f["adjustment"] = adj
    g = f["guidance"]
    if g and abs(f["range"]["base"] / g["mid"] - 1) > scoring["guidance"]["gap_flag_pct"]:
        f["flags"].append("GUIDANCE_GAP")
    return f


def _score(f, m, as_of):
    actual, r, g = m["actual"], f["range"], f["guidance"]
    return {"fiscal_quarter": m["fiscal_quarter"], "as_of": as_of, "published": m["first_pub"], "actual": actual, "forecast": f, **r,
            "raw_base": f["raw"]["base"], "ape": abs(actual - r["base"]) / actual, "log_error": math.log(actual / f["raw"]["base"]),
            "in_band": r["bear"] <= actual <= r["bull"], "guidance_mid": g and g["mid"],
            "guidance_ape": abs(actual - g["mid"]) / actual if g else None}


def forecast(snap, as_of, scoring, others=()):
    f = _raw(snap, as_of, scoring)
    return finish(f, walk(snap, scoring, f["as_of_date"], others), others, scoring)


def other_errors(snaps, ticker, scoring, cutoff):
    return tuple((t, r["published"], r["log_error"], r["forecast"]["anchor_source"]) for t, s in sorted(snaps.items()) if t != ticker for r in walk(s, scoring, cutoff))


def summary(rows):
    """성적표. 가이던스가 있는 분기끼리만 비교한다."""
    if not rows:
        return {"n": 0, "mape": None, "bias": None, "coverage": None, "guidance_mape": None, "mape_vs_guidance": None, "beats_guidance": None}
    mean = lambda xs: sum(xs) / len(xs) if xs else None
    g = [r for r in rows if r["guidance_ape"] is not None]
    mine, theirs = mean([r["ape"] for r in g]), mean([r["guidance_ape"] for r in g])
    return {"n": len(rows), "mape": mean([r["ape"] for r in rows]), "bias": mean([math.log(r["actual"] / r["base"]) for r in rows]),
            "coverage": mean([r["in_band"] for r in rows]), "guidance_mape": theirs, "mape_vs_guidance": mine,
            "beats_guidance": mine < theirs if g else None}
