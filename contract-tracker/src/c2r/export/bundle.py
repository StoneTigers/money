"""화면이 읽는 정적 JSON 묶음을 만든다. 하나라도 검사를 통과하지 못하면 아무 파일도 바꾸지 않는다."""
import hashlib
import json
import os

from ..forecast import calibrate
from ..forecast.engine import OK_BASE, OK_EVENT, SCN, NoForecast, known_quarters, quarters_after
from ..forecast.allocate import firm_and_optional, spread
from ..forecast.run import forecast, other_errors, scoring_hash, snapshot, summary, walk
from ..ledger.dedupe import propose
from ..ledger.fold import FoldError, fold_contracts
from ..timeutil import ny_date, now_utc, to_cutoff

VERSION = "2.0.0"
NOTE = "정보 제공용이며 투자 권유가 아닙니다."
COMPONENTS = ("anchor", "calibration")
REFERENCE = ("non_rpo", "backlog_draw", "new_contract", "haircut")


class ExportError(Exception):
    pass


def _js(v):
    return json.loads(v) if isinstance(v, str) else v


def _pct(a, b):
    return round(a / b, 4) if a is not None and b else None


def _baseline(b, cal):
    q = cal[b["fiscal_quarter"]]
    keep = {"guidance_quarter": b.get("guidance_quarter"), "low": b.get("guidance_low"), "mid": b.get("guidance_mid"), "high": b.get("guidance_high")}
    return {"fiscal_quarter": b["fiscal_quarter"], "period_start": q["period_start"], "period_end": q["period_end"],
            "revenue_usd": b["revenue"], "revenue_ltm_usd": b.get("revenue_ltm"),
            "guidance": {"quarter": keep.pop("guidance_quarter"), **keep} if keep["mid"] is not None else None,
            "rpo_usd": b.get("rpo"), "rpo_12m_pct": b.get("rpo_12m_pct"), "backlog_usd": b.get("backlog"), "backlog_definition": b.get("backlog_definition"),
            "backlog_equals_rpo": None if b.get("backlog_equals_rpo") is None else bool(b["backlog_equals_rpo"]),
            "deferred_revenue_current_usd": b.get("deferred_rev_current"), "deferred_revenue_noncurrent_usd": b.get("deferred_rev_noncurrent"),
            "filing_or_pub_date": b["filing_or_pub_date"], "field_sources": _js(b.get("field_sources"))}


def _allocations(c, part, quarters, terms):
    out = []
    firm, optional = firm_and_optional(c, (c["amount_usd"] or 0) - (c["exclusive_amount_usd"] or 0))
    for q in quarters:
        gross, n, total = spread((firm or 0) + optional, c, q, terms)
        if gross and not (c["terminated_on"] and c["terminated_on"] <= q["period_start"]):
            out.append({"fiscal_quarter": q["fiscal_quarter"], "component": "NEW_CONTRACT", "gross_usd": round(gross), "overlap_days": n, "total_days": total})
    if part["cut"]:
        out.append({"fiscal_quarter": quarters[0]["fiscal_quarter"], "component": part["cut_kind"] or "TERMINATION_CUT", "gross_usd": -round(part["cut"]),
                    "overlap_days": part["overlap_days"], "total_days": part["total_days"]})
    return out


def _contract(part, ltm, quarters, terms, ids):
    c = part["contract"]
    return {"contract_id": c["contract_id"], "parent_contract_id": c["parent_contract_id"], "counterparty": c["counterparty"], "program_name": c["program_name"],
            "stage": c["stage"], "tier": c["tier"], "amount_type": c["amount_type"], "amount_usd": c["amount_usd"], "funded_usd": c["funded_usd"],
            "pct_of_ltm_revenue": _pct(c["amount_usd"], ltm), "signed_date": c["signed_date"], "service_start": part["term_start"], "service_end": part["term_end"],
            "term_is_assumed": part["term_is_assumed"], "already_in_anchor": part["in_rpo"], "allocations": _allocations(c, part, quarters, terms),
            "contribution_usd": {s: round(part["contribution"][s]) for s in SCN},
            "cancel_risk": {"can_cancel": c["can_cancel"], "termination_fee_usd": c["termination_fee_usd"],
                            "next_quarter_at_risk_usd": max(0, round(part["contribution"]["base"])),
                            "note": f"{c['terminated_on']} 해지" if c["terminated_on"] else c["cancel_risk_note"]},
            "event_ids": [ids[k] for k in c["event_keys"]]}


def _event(e, docs):
    d = docs[e["doc_id"]]
    keys = ("event_id", "contract_id", "event_class", "event_type", "event_date", "filing_or_pub_date", "fiscal_quarter", "recorded_at", "tier",
            "amount_type", "amount_usd", "amount_original", "quote", "confidence", "review_status")
    acc = e["doc_id"].split(":")[1] if e["doc_id"].startswith("sec:") else None
    return {**{k: e[k] for k in keys}, "assumptions": _js(e["assumptions"]), "is_backfill": bool(e["is_backfill"]),
            "source": {"type": d["source_type"], "form_items": (d["form_items"] or "").split(",") if d["form_items"] else [], "accession": acc, "url": d["url"]}}


def live_rows(snap, records, cutoff):
    """미리 저장해 둔 실시간 예측을 실적과 비교한다. 발표 전에 저장된 마지막 예측만 채점한다."""
    out = []
    for m in known_quarters(snap, cutoff):
        mine = [r for r in records if r["target_quarter"] == m["fiscal_quarter"] and r["recorded_at"] < m["first_pub"]]
        if mine:
            r = max(mine, key=lambda r: r["recorded_at"])
            a, g = m["actual"], r["guidance_mid"]
            out.append({"fiscal_quarter": m["fiscal_quarter"], "published": m["first_pub"], "actual": a, "bear": r["bear_usd"], "base": r["base_usd"], "bull": r["bull_usd"],
                        "ape": abs(a - r["base_usd"]) / a, "in_band": r["bear_usd"] <= a <= r["bull_usd"], "guidance_mid": g, "guidance_ape": abs(a - g) / a if g else None})
    return out


def _history(rows, kind):
    return [{"fiscal_quarter": r["fiscal_quarter"], "run_type": kind, "bear": r["bear"], "base": r["base"], "bull": r["bull"], "actual": r["actual"],
             "guidance_mid": r["guidance_mid"], "ape": round(r["ape"], 4), "in_band": bool(r["in_band"])} for r in rows]


def _if_approved(snap, e, prop, scoring, as_of, others, now_base):
    """이 후보를 승인하면 '따로 보는 계약' 금액이 얼마나 바뀌는지. 기준 예측은 바뀌지 않는다. 모르면 None."""
    if now_base is None or e["event_class"] != "CUSTOMER_CONTRACT":
        return 0 if now_base is not None else None
    cid = prop["contract_id"] or f"{e['ticker']}-{e['event_key'][:6]}"
    if e["event_type"] == "DELAY" and not prop["contract_id"]:
        return None
    trial = [{**x, "review_status": "APPROVED", "contract_id": cid} if x["event_id"] == e["event_id"] else x for x in snap.events]
    try:
        return round(forecast(snap.with_events(trial), as_of, scoring, others)["contract_line"]["usd"]["base"] - now_base)
    except (NoForecast, FoldError):
        return None


def _headline(e):
    kind = {"NEW": "새 계약", "UPGRADE": "본계약 전환", "AMENDMENT": "조건 변경", "OPTION_EXERCISE": "옵션 행사", "RE_MENTION": "재언급", "DELAY": "일정 지연",
            "TERMINATION": "해지", "REDUCTION": "축소"}[e["event_type"]]
    if e["event_class"] != "CUSTOMER_CONTRACT":
        return {"FINANCING": "주식 발행·자금 조달", "M_AND_A": "인수합병", "DEBT": "부채"}.get(e["event_class"], "기타")
    return f"{e['counterparty'] or e['program_name'] or '상대방 미상'}: {kind}" + (" (금액 비공개)" if e["amount_usd"] is None else "")


def build(con, cfg, led, as_of=None, include_pending=False):
    """{상대 경로: 내용}과 저장할 예측 목록을 돌려준다. every는 과거 검증, now는 현재 예측."""
    scoring, stamp, cutoff = cfg.scoring, now_utc(), to_cutoff(as_of)
    head = {"schema_version": VERSION, "generated_at": stamp, "is_sample": False, "is_preview": include_pending}
    snaps = {t["ticker"]: snapshot(con, t["ticker"], include_pending) for t in cfg.active()}
    files, index, queue, report, records, every, now = {}, [], [], [], {}, {}, {}
    for t in cfg.active():
        tk, snap = t["ticker"], snaps[t["ticker"]]
        others = other_errors(snaps, tk, scoring, cutoff)
        f, reason = None, None
        try:
            f = forecast(snap, as_of, scoring, others)
        except NoForecast as x:
            reason = str(x)
        known = known_quarters(snap, cutoff)
        rows = walk(snap, scoring, cutoff, others)
        live = live_rows(snap, led.read(tk, "forecasts"), cutoff)
        every[tk] = rows
        base = known[-1] if known else None
        ltm = base and base.get("revenue_ltm")
        docs = {r["doc_id"]: dict(r) for r in con.execute("SELECT * FROM source_documents WHERE ticker=?", (tk,))}
        visible = [e for e in snap.events if e["filing_or_pub_date"] <= cutoff]
        good = [e for e in visible if e["review_status"] in OK_EVENT]
        pend = [e for e in visible if e["review_status"] == "PENDING_REVIEW"]
        waiting = sum(1 for b in snap.baselines if b["review_status"] not in OK_BASE + ("REJECTED",))
        ids = {e["event_key"]: e["event_id"] for e in good}
        cal = {q["fiscal_quarter"]: q for q in snap.calendar}
        flags = f["flags"] if f else ["NO_FORECAST"]
        body = None
        if f:
            body = {"target_quarter": f["target"]["fiscal_quarter"], "as_of_date": ny_date(f["as_of_date"]), "anchor_source": f["anchor_source"], "range_usd": f["range"],
                    "components_usd": {s: {k: f["components"][s][k] for k in COMPONENTS} for s in SCN},
                    "guidance_mid_usd": f["guidance"] and f["guidance"]["mid"], "flags": flags, "scoring_hash": scoring_hash(scoring),
                    "contracts_not_included": {"since": f["contract_line"]["since"], "usd": {s: round(f["contract_line"]["usd"][s]) for s in SCN},
                                               "undisclosed_count": f["contract_line"]["undisclosed"]},
                    "reference_backlog_formula": {"range_usd": {s: round(f["reference"]["range"][s]) for s in SCN}, "draw_source": f["reference"]["draw_source"],
                                                  "components_usd": {s: {k: round(f["reference"]["components"][s][k]) for k in REFERENCE} for s in SCN},
                                                  "flags": f["reference"]["flags"]}}
            now[tk] = f
            records[tk] = _record(tk, f, scoring, stamp)
        ahead = quarters_after(snap, base["fiscal_quarter"], 4) if base else []
        files[f"tickers/{tk}.json"] = {
            **head, "ticker": tk, "cik": t["cik"], "company_name": t["name"], "sector_tags": t["tags"], "baseline": _baseline(base, cal) if base else None,
            "forecast": body, "no_forecast_reason": reason,
            "contracts": [_contract(p, ltm, ahead, scoring["default_term_days"], ids) for p in f["contracts"]] if f else [],
            "events": [_event(e, docs) for e in reversed(good)],
            "capital_events": [{"event_id": r["event_id"], "kind": r["kind"], "amount_usd": r["amount_usd"], "is_ceiling": bool(r["is_ceiling"]), "dilution_pct": r["dilution_pct"],
                                "filing_or_pub_date": r["filing_or_pub_date"], "url": docs[r["doc_id"]]["url"]}
                               for r in con.execute("SELECT c.*, e.filing_or_pub_date, e.doc_id FROM capital_events c JOIN contract_events e USING (event_id) "
                                                    "WHERE e.ticker=? AND e.filing_or_pub_date<=? ORDER BY e.filing_or_pub_date DESC", (tk, cutoff))],
            "history": _history(rows, "BACKTEST") + _history(live, "LIVE")}
        g = body and body["guidance_mid_usd"]
        index.append({"ticker": tk, "cik": t["cik"], "company_name": t["name"], "sector_tags": t["tags"], "active": t["active"],
                      "target_quarter": body and body["target_quarter"], "as_of_date": body and body["as_of_date"], "forecast": body and body["range_usd"],
                      "guidance_mid_usd": g, "base_vs_guidance_pct": round(body["range_usd"]["base"] / g - 1, 4) if g else None, "ltm_revenue_usd": ltm,
                      "pending_count": len(pend), "pending_baselines": waiting, "flags": flags, "detail_path": f"tickers/{tk}.json"})
        contracts = list(fold_contracts(good).values())
        for e in pend:
            prop = propose(e, contracts, scoring["dedupe"])
            link = prop["contract_id"] or "new"
            how = "" if e["event_class"] != "CUSTOMER_CONTRACT" else " --set event_class=OTHER" if e["event_type"] == "DELAY" and link == "new" else f" --contract {link}"
            queue.append({"event_id": e["event_id"], "event_key": e["event_key"], "ticker": tk, "event_class": e["event_class"], "event_type": e["event_type"], "headline": _headline(e),
                          "tier": e["tier"], "amount_type": e["amount_type"], "amount_usd": e["amount_usd"], "pct_of_ltm_revenue": _pct(e["amount_usd"], ltm),
                          "event_date": e["event_date"], "filing_or_pub_date": e["filing_or_pub_date"], "quote": e["quote"], "confidence": e["confidence"],
                          "assumptions": _js(e["assumptions"]), "proposed_contract_id": prop["contract_id"], "match_score": prop["score"] or None,
                          "contracts_change_if_approved_usd": _if_approved(snap, e, prop, scoring, as_of, others, f and f["contract_line"]["usd"]["base"]),
                          "source_url": docs[e["doc_id"]]["url"], "review_url": None,
                          "cli_command": f"python -m c2r review {e['event_key'][:8]} --approve{how}"})
        for kind, rs in (("BACKTEST", rows), ("LIVE", live)):
            if rs:
                report.append(_card(tk, kind, rs, f, scoring))
    files["index.json"] = {**head, "tickers": index, "totals": {"active_tickers": len(index), "pending_events": len(queue)}, "disclaimer": NOTE}
    files["pending_queue.json"] = {**head, "count": len(queue), "items": sorted(queue, key=lambda x: x["filing_or_pub_date"], reverse=True)}
    s = summary([r for rs in every.values() for r in rs])
    files["calibration_report.json"] = {**head, "global": {"n_quarters": s["n"], "mape": s["mape"], "bias": s["bias"], "band_coverage": s["coverage"], "guidance_mape": s["guidance_mape"]},
                                        "tickers": report}
    _check(files)
    return files, records, every, now


def _card(tk, kind, rows, f, scoring):
    s, a = summary(rows), f and f["adjustment"]
    pr = f and f["pr"]
    r4 = lambda v: v if v is None else round(v, 4)
    return {"ticker": tk, "through_quarter": rows[-1]["fiscal_quarter"], "run_type": kind, "n_quarters": s["n"], "mape": r4(s["mape"]), "bias": r4(s["bias"]),
            "band_coverage": r4(s["coverage"]), "guidance_mape": r4(s["guidance_mape"]), "mape_vs_guidance": r4(s["mape_vs_guidance"]), "beats_guidance": s["beats_guidance"],
            "slippage": f and {k: f["slippage"][k] for k in ("n", "rate", "avg_quarters")}, "pr_reliability": pr and {"n": pr["n"], "score": pr["score"]},
            "applied": a and {"bias_shift": r4(a["bias"]), "sigma": r4(a["sigma"]), "width_multiplier": r4(a["width"]), "slip": r4(f["slip"]),
                              "tier_weights": "기본값" if pr["weights"] == calibrate.default_weights(scoring) else pr["weights"]}}


def _record(tk, f, scoring, stamp):
    b = f["components"]["base"]
    row = {"ticker": tk, "target_quarter": f["target"]["fiscal_quarter"], "baseline_quarter": f["baseline"]["fiscal_quarter"], "baseline_version": f["baseline"]["version"],
           "as_of_date": f["as_of_date"], "run_type": "LIVE", **{f"{s}_usd": f["range"][s] for s in SCN}, "comp_anchor": b["anchor"], "comp_non_rpo": 0, "comp_backlog_draw": 0,
           "comp_new_contract": 0, "comp_haircut": 0, "comp_guidance": 0, "comp_calibration": b["calibration"],
           "components_json": f["components"], "draw_source": f["draw_source"], "guidance_mid": f["guidance"] and f["guidance"]["mid"], "scoring_hash": scoring_hash(scoring),
           "flags": f["flags"], "recorded_at": stamp}
    row["forecast_key"] = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:16]
    return row


def _check(files):
    for name, d in files.items():
        f = d.get("forecast") if name.startswith("tickers/") else None
        if not f:
            continue
        for s in SCN:
            if sum(f["components_usd"][s].values()) != f["range_usd"][s]:
                raise ExportError(f"{name}: {s} 항목의 합이 예측값과 다릅니다")
        r = f["range_usd"]
        if not 0 <= r["bear"] <= r["base"] <= r["bull"]:
            raise ExportError(f"{name}: Bear ≤ Base ≤ Bull 순서가 아닙니다")


def write(files, out):
    texts = {out / n: json.dumps(d, ensure_ascii=False, indent=1, allow_nan=False) + "\n" for n, d in files.items()}
    for p, text in texts.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.with_suffix(".tmp").write_text(text, encoding="utf-8", newline="\n")
    for p in texts:
        os.replace(p.with_suffix(".tmp"), p)


def save_live(led, records):
    """숫자가 바뀐 예측만 덧붙인다. 나중에 고칠 수 없는 실시간 성적의 근거다."""
    n = 0
    for tk, r in records.items():
        old = [x for x in led.read(tk, "forecasts") if x["target_quarter"] == r["target_quarter"]]
        same = ("bear_usd", "base_usd", "bull_usd", "scoring_hash")
        if not old or any(old[-1][k] != r[k] for k in same):
            n += len(led.append(tk, "forecasts", [r]))
    return n
