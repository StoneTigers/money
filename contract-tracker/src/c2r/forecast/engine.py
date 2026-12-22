"""다음 분기 매출 추정. 보정 전 값까지 계산한다.

기준 예측(anchored) = 회사 전망치. 없으면 직전 분기 매출.
전망치가 나온 뒤에 생기거나 바뀐 계약은 따로 계산해 보여 주기만 하고 기준 예측에 더하지 않는다.

참고용 수주잔고 식(raw_forecast)
매출 = 수주잔고에 없는 매출 + 수주잔고 인식분 + 새 계약 몫 × (1 - 지연) - 해지·축소
"""
import datetime as dt
from dataclasses import dataclass, field, replace
from statistics import median

from ..ledger.fold import fold_contracts
from ..timeutil import add_months, ny_date, to_cutoff
from .allocate import cut_in, firm_and_optional, spread, window

SCN = ("bear", "base", "bull")
OK_EVENT = ("APPROVED", "EDITED")
OK_BASE = ("AUTO_XBRL", "APPROVED", "EDITED")


class NoForecast(Exception):
    pass


@dataclass
class Snapshot:
    """한 종목의 기록 전체. 언제 알 수 있었는지는 cutoff로 거른다."""
    ticker: str
    calendar: list
    baselines: list
    events: list
    include_pending_baselines: bool = False
    _cache: dict = field(default_factory=dict, repr=False)

    def with_events(self, events):
        return replace(self, events=events, _cache={})


def next_quarter(q):
    y, n = int(q["fiscal_quarter"][:4]), int(q["fiscal_quarter"][5:])
    start = (dt.date.fromisoformat(q["period_end"]) + dt.timedelta(days=1)).isoformat()
    end = (dt.date.fromisoformat(add_months(start, 3)) - dt.timedelta(days=1)).isoformat()
    return {"fiscal_quarter": f"{y + (n == 4)}Q{n % 4 + 1}", "period_start": start, "period_end": end, "is_estimated": 1}


def quarters_after(snap, name, count):
    cal = sorted(snap.calendar, key=lambda q: q["period_end"])
    i = next(i for i, q in enumerate(cal) if q["fiscal_quarter"] == name)
    out = cal[i:i + 1 + count]
    while len(out) < count + 1:
        out.append(next_quarter(out[-1]))
    return out[1:]


def known_quarters(snap, cutoff):
    """그때까지 나온 분기 실적. 같은 분기의 여러 버전은 항목별로 가장 늦게 나온 값을 쓴다."""
    ok = OK_BASE + (("PENDING_REVIEW",) if snap.include_pending_baselines else ())
    cal = {q["fiscal_quarter"]: q for q in snap.calendar}
    out = {}
    for b in sorted(snap.baselines, key=lambda b: (b["filing_or_pub_date"], b["version"])):
        if b["filing_or_pub_date"] > cutoff or b["review_status"] not in ok or b["fiscal_quarter"] not in cal:
            continue
        m = out.setdefault(b["fiscal_quarter"], {"first_pub": None, "actual": None})
        m.update({k: v for k, v in b.items() if v is not None})
        if m["actual"] is None and b["revenue"] is not None:
            m["actual"], m["first_pub"] = b["revenue"], b["filing_or_pub_date"]
        m["period_end"] = cal[b["fiscal_quarter"]]["period_end"]
    return sorted((m for m in out.values() if m["actual"] is not None), key=lambda m: m["period_end"])


def guidance_for(snap, cutoff, quarter):
    ok = OK_BASE + (("PENDING_REVIEW",) if snap.include_pending_baselines else ())
    rows = [b for b in snap.baselines if b["guidance_quarter"] == quarter and b["guidance_mid"] is not None
            and b["filing_or_pub_date"] <= cutoff and b["review_status"] in ok]
    return max(rows, key=lambda b: (b["filing_or_pub_date"], b["version"]), default=None)


def _day(e):
    return e.get("event_date") or e["filing_or_pub_date"][:10]


def contract_parts(events, prev_end, target, scoring, weights):
    """기준 분기 말 뒤에 새로 생기거나 바뀐 계약이 대상 분기에 주는 영향."""
    terms, kinds = scoring["default_term_days"], scoring["amount_types"]
    now = fold_contracts(events)
    then = fold_contracts([e for e in events if _day(e) <= prev_end])
    out = []
    for cid, c in now.items():
        old = then.get(cid)
        in_rpo = c["opened_by_cut"] or bool(old and old["tier"] == 1 and old["definitive_by"] <= prev_end)
        start, end, assumed = window(c, terms)
        drawn = (c["amount_usd"] or 0) - (c["exclusive_amount_usd"] or 0)
        firm, optional = firm_and_optional(c, drawn)
        row = {"contract_id": cid, "contract": c, "in_rpo": in_rpo, "term_start": start, "term_end": end, "term_is_assumed": assumed,
               "gross": 0.0, "cut": 0.0, "cut_kind": None, "new": dict.fromkeys(SCN, 0.0), "ledger": dict.fromkeys(SCN, 0.0),
               "widens_bull": False, "overlap_days": None, "total_days": None}
        w, up = weights[c["tier"]], kinds["CEILING"]
        kind = kinds.get(c["amount_type"], kinds["UNDISCLOSED"]) if c["amount_type"] != "CEILING" else kinds["TCV"]
        gone = c["terminated_on"] and c["terminated_on"] < target["period_start"]
        if in_rpo:
            # 잔고에 이미 든 계약은 분기 말 뒤에 '달라진 만큼'만 센다
            unknown = firm is None
            firm_now = (optional if unknown else firm)
            share_now, n, total = spread(firm_now, c, target, terms)
            cut_now = cut_in(c, target, terms, firm_now)
            if old:
                f, o = firm_and_optional(old, drawn)
                f = o if f is None else f
                if f and not unknown and old["amount_type"] == "CEILING" and old["funded_usd"] is None:
                    f = firm_now  # 확정분을 나중에 알게 된 것이지 새로 생긴 돈이 아니다
                share_old, cut_old = spread(f, old, target, terms)[0], cut_in(old, target, terms, f)
                row["ledger"] = {s: max(0.0, share_old - cut_old) * w[s] * (up[s] if unknown else 1) for s in SCN}
            else:
                share_old = cut_old = 0.0
            moved = share_now - share_old
            row["cut"] = max(0.0, cut_now - cut_old) + max(0.0, -moved)
            if row["cut"]:
                row["cut_kind"] = "TERMINATION_CUT" if cut_now > cut_old else "DELAY_SHIFT"
            row["gross"], row["overlap_days"], row["total_days"] = max(0.0, moved), n, total
            row["new"] = {s: row["gross"] * w[s] * (up[s] if unknown else kind[s]) for s in SCN}
            if optional and not unknown and not gone:  # 행사하지 않은 옵션은 RPO에 없다
                extra = spread(optional, c, target, terms)[0]
                row["gross"] += extra
                row["new"] = {s: row["new"][s] + extra * w[s] * up[s] for s in SCN}
        elif c["amount_usd"] is None:
            row["widens_bull"] = bool(c["has_award"] and not c["terminated_on"] and end >= target["period_start"])
        else:
            a, n, total = spread(firm or 0, c, target, terms)
            b, n, total = spread(optional, c, target, terms)
            keep = 1.0
            if a + b:
                keep = max(0.0, 1 - cut_in(c, target, terms, (firm or 0) + optional) / (a + b))
            row["gross"], row["overlap_days"], row["total_days"] = (a + b) * keep, n, total
            row["new"] = {s: keep * w[s] * (a * kind[s] + b * up[s]) for s in SCN}
        out.append(row)
    return out


def _draw(m, last_pct, scoring):
    """한 분기 말의 수주잔고에서 다음 분기에 나올 금액의 재료: (잔고, 12개월 비율, 출처, 비율이 공시값인지)."""
    if m.get("rpo") is not None:
        amount, pct, src = m["rpo"], m.get("rpo_12m_pct"), "RPO_12M"
    elif m.get("backlog") is not None:
        amount, pct, src = m["backlog"], m.get("backlog_12m_pct"), "BACKLOG_12M"
    else:
        return None
    if pct is not None:
        return amount, pct, src, "DISCLOSED"
    if last_pct is not None:
        return amount, last_pct, src, "CARRIED"
    return amount, scoring["backlog_draw"]["default_12m_pct"], "RPO_DEFAULT_PCT", "DEFAULT"


def _learned_rate(snap, hist, last, events, scoring, weights):
    """직전 분기 말 잔고 대비 분기 매출의 비율. 최근 분기들의 중앙값."""
    rates = []
    for before, m in zip(hist, hist[1:]):
        q, d = quarters_after(snap, before["fiscal_quarter"], 1)[0], last[before["fiscal_quarter"]]
        if q["fiscal_quarter"] == m["fiscal_quarter"] and d and d[0]:
            fresh = sum(p["new"]["base"] - p["cut"] for p in contract_parts(events, before["period_end"], q, scoring, weights))
            rates.append(max(0.0, m["actual"] - fresh) / d[0])
    return median(rates[-scoring["non_rpo"]["lookback_quarters"]:]) if rates else None


def default_weights(scoring):
    return {t: {s: scoring["tiers"][t][s]["value"] for s in SCN} for t in (1, 2, 3)}


def raw_forecast(snap, as_of, scoring, weights=None, slip=None):
    """as_of까지 알 수 있던 자료만으로 다음 분기를 추정한다. 보정은 하지 않는다."""
    cutoff = to_cutoff(as_of)
    weights = weights or default_weights(scoring)
    prior = scoring["calibration"]["prior_slip"]
    slip = prior["alpha"] / (prior["alpha"] + prior["beta"]) if slip is None else slip
    hist = known_quarters(snap, cutoff)
    if not hist:
        raise NoForecast("승인된 분기 실적이 없습니다")
    n = hist[-1]
    target = quarters_after(snap, n["fiscal_quarter"], 1)[0]
    share = scoring["backlog_draw"]["first_quarter_share"]
    events = [e for e in snap.events if e["review_status"] in OK_EVENT and e["filing_or_pub_date"] <= cutoff]
    flags = []

    last, pct = {}, None
    for m in hist:
        last[m["fiscal_quarter"]] = _draw(m, pct, scoring)
        pct = m.get("rpo_12m_pct", pct)
    mine = last[n["fiscal_quarter"]]
    parts = contract_parts(events, n["period_end"], target, scoring, weights)
    if mine:
        amount, p12, source, how = mine
        draw = {s: amount * p12 * share[s] for s in SCN}
        if how == "DEFAULT":  # 비율을 밝히지 않는 회사는 지난 분기들의 (매출 ÷ 직전 잔고)로 배운다
            rate = _learned_rate(snap, hist, last, events, scoring, weights)
            if rate is not None:
                how, source, p12 = "LEARNED", "LEARNED_RATE", rate / share["base"]
                draw = {s: amount * p12 * share[s] for s in SCN}
        if how != "DISCLOSED":
            flags.append(f"P12_{how}")
        if source == "BACKLOG_12M":
            flags.append("BACKLOG_USED")
    else:
        draw = {s: sum(p["ledger"][s] for p in parts) for s in SCN}
        amount, p12, source = None, None, "CONTRACT_LEDGER" if draw["bull"] else "NONE"
        flags.append("NO_RPO")

    # 수주잔고에 없는 매출: 지난 분기들의 (실제 - 잔고 인식분 - 그 분기에 새로 센 계약 몫)
    residuals = []
    for before, m in zip(hist, hist[1:]):
        q = quarters_after(snap, before["fiscal_quarter"], 1)[0]
        if q["fiscal_quarter"] != m["fiscal_quarter"]:
            continue  # 중간 분기가 비었다
        past = contract_parts(events, before["period_end"], q, scoring, weights)
        d = last[before["fiscal_quarter"]]
        if mine and not d:
            continue
        drawn = d[0] * d[1] * share["base"] if mine else sum(p["ledger"]["base"] for p in past)
        fresh = sum(p["new"]["base"] - p["cut"] for p in past)
        residuals.append((m["fiscal_quarter"], m["actual"] - drawn - fresh))
    if not residuals and not mine:
        residuals = [(n["fiscal_quarter"], n["actual"] - 0.0)]
    if source == "LEARNED_RATE":
        residuals = []  # 배운 비율이 매출 전체를 이미 설명한다
    rule = scoring["non_rpo"]
    use = residuals[-rule["lookback_quarters"]:]
    non_rpo = max(float(rule["floor"]), median(r for _, r in use)) if use else 0.0
    if len(use if source != "LEARNED_RATE" else hist[1:]) < rule["lookback_quarters"]:
        flags.append("LOW_DATA")

    late = {s: 1 - slip * scoring["delay"][s] for s in SCN}
    cut = sum(p["cut"] for p in parts)
    comp = {}
    for s in SCN:
        for p in parts:
            p.setdefault("contribution", {})[s] = p["new"][s] * late[s] - p["cut"]
        comp[s] = {"non_rpo": non_rpo, "backlog_draw": draw[s], "new_contract": sum(p["new"][s] for p in parts) * late[s], "haircut": -cut}
    hidden = sum(p["widens_bull"] for p in parts)
    rule = scoring["undisclosed_bull_widen"]
    widen = min(rule["max_pct"], hidden * rule["per_event_pct"])
    comp["bull"]["new_contract"] += widen * sum(comp["bull"].values())

    g = guidance_for(snap, cutoff, target["fiscal_quarter"])
    guide = g and {"low": g["guidance_low"] or g["guidance_mid"], "mid": g["guidance_mid"], "high": g["guidance_high"] or g["guidance_mid"],
                   "published": g["filing_or_pub_date"]}
    raw = {s: max(0.0, sum(comp[s].values())) for s in SCN}
    if any(e["event_class"] == "M_AND_A" and _day(e) > n["period_end"] for e in events):
        flags.append("M_AND_A")
    elif any(e["event_class"] == "M_AND_A" and e["review_status"] == "PENDING_REVIEW" and n["period_end"] < _day(e) and e["filing_or_pub_date"] <= cutoff for e in snap.events):
        flags.append("M_AND_A_PENDING")
    return {"ticker": snap.ticker, "as_of_date": cutoff, "target": target, "baseline": n, "components": comp, "raw": raw, "contracts": parts,
            "draw_source": source, "draw_inputs": {"amount": amount, "pct_12m": p12}, "residuals": residuals, "guidance": guide,
            "undisclosed_widen_pct": widen, "slip": slip, "flags": flags}


def anchored(snap, as_of, scoring, weights=None, slip=None):
    """기준 예측. 수주잔고 식의 결과는 reference에 참고로만 담는다."""
    f = raw_forecast(snap, as_of, scoring, weights, slip)
    n, g, slip = f["baseline"], f["guidance"], f["slip"]
    f["reference"] = {"range": f["raw"], "components": f["components"], "draw_source": f["draw_source"], "draw_inputs": f["draw_inputs"], "flags": f["flags"]}
    f["anchor_source"] = "GUIDANCE" if g else "LAST_QUARTER"
    f["raw"] = {s: float(g[k] if g else n["revenue"]) for s, k in zip(SCN, ("low", "mid", "high"))}
    f["components"] = {s: {"anchor": f["raw"][s]} for s in SCN}
    # 전망치 발표일까지 나온 계약은 전망치에 이미 들어 있다고 본다. 전망치가 없으면 기준 분기 말 뒤의 계약을 센다
    since = max(n["period_end"], ny_date(g["published"])) if g else n["period_end"]
    events = [e for e in snap.events if e["review_status"] in OK_EVENT and e["filing_or_pub_date"] <= f["as_of_date"]]
    weights = weights or default_weights(scoring)
    worth = lambda p: {s: p["new"][s] * (1 - slip * scoring["delay"][s]) - p["cut"] for s in SCN}
    # 전망치에 이미 든 몫(발표일까지의 기록으로 계산한 값)을 빼서, 그 뒤에 달라진 만큼만 센다
    known = {p["contract_id"]: worth(p) for p in contract_parts([e for e in events if _day(e) <= since], since, f["target"], scoring, weights)}
    f["contracts"] = contract_parts(events, since, f["target"], scoring, weights)
    for p in f["contracts"]:
        now, had = worth(p), known.get(p["contract_id"])
        p["contribution"] = {s: now[s] - (had[s] if had else 0) for s in SCN}
    before = {e.get("contract_id") for e in events if _day(e) <= since}
    f["contract_line"] = {"since": since, "usd": {s: sum(p["contribution"][s] for p in f["contracts"]) for s in SCN},
                          "undisclosed": sum(p["widens_bull"] and p["contract_id"] not in before for p in f["contracts"])}
    f["flags"] = [x for x in f["flags"] if x.startswith("M_AND_A")] + ([] if g else ["NO_GUIDANCE"])
    return f
