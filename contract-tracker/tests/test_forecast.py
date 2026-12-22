import math
from pathlib import Path

import pytest

from c2r.config import load_config
from c2r.forecast import calibrate
from c2r.forecast.engine import NoForecast, Snapshot, anchored, raw_forecast
from c2r.forecast.run import forecast, summary, walk
from c2r.timeutil import day_before, ny_date, to_cutoff

ROOT = Path(__file__).resolve().parents[1]
SC = load_config(ROOT).scoring
M = 1_000_000


def quarter(name, start, end):
    return {"fiscal_quarter": name, "period_start": start, "period_end": end, "is_estimated": 0}


CAL = [quarter("2026Q1", "2026-01-01", "2026-03-31"), quarter("2026Q2", "2026-04-01", "2026-06-30"), quarter("2026Q3", "2026-07-01", "2026-09-30")]


def base(q, published, revenue, version=1, **kw):
    return {"ticker": "X", "fiscal_quarter": q, "version": version, "revenue": revenue, "rpo": None, "rpo_12m_pct": None, "backlog": None,
            "backlog_12m_pct": None, "guidance_quarter": None, "guidance_low": None, "guidance_mid": None, "guidance_high": None,
            "filing_or_pub_date": published, "review_status": "APPROVED", **kw}


def ev(key, cid, published, kind="NEW", **kw):
    return {"event_key": key, "contract_id": cid, "ticker": "X", "event_class": "CUSTOMER_CONTRACT", "event_type": kind, "event_date": published[:10],
            "filing_or_pub_date": published + "T20:00:00Z", "tier": 1, "amount_type": "TCV", "amount_usd": None, "review_status": "APPROVED", **kw}


def hand_example():
    """스펙 3-3의 손계산 예시."""
    b = [base("2026Q1", "2026-05-06T20:00:00Z", 45 * M, rpo=200 * M, rpo_12m_pct=0.6),
         base("2026Q2", "2026-08-06T20:10:00Z", 50 * M, rpo=200 * M, rpo_12m_pct=0.6, backlog=260 * M, deferred_rev_current=22 * M)]
    e = [ev("d1", "D", "2025-06-02", amount_usd=40 * M, service_start="2025-08-20", service_end="2027-08-19"),
         ev("a1", "A", "2026-05-10", tier=3, amount_usd=40 * M),
         ev("b1", "B", "2026-07-15", tier=2, amount_type="CEILING", amount_usd=50 * M, service_start="2026-07-15", service_end="2031-07-14"),
         ev("c1", "C", "2026-07-20", tier=3, amount_usd=3 * M, recognition_pattern="POINT_IN_TIME", service_end="2026-07-20"),
         ev("a2", "A", "2026-08-01", "UPGRADE", amount_usd=36.5 * M, service_start="2026-08-01", service_end="2027-07-31"),
         ev("a3", "A", "2026-08-06", "RE_MENTION", amount_usd=36.5 * M),
         ev("d2", "D", "2026-08-20", "TERMINATION", amount_type="TERMINATION", amount_usd=12 * M)]
    return Snapshot("X", CAL, b, e)


def test_hand_example_matches_the_spec():
    f = raw_forecast(hand_example(), "2026-11-04", SC)
    c = {s: {k: v / M for k, v in f["components"][s].items()} for s in f["components"]}
    near = lambda v: pytest.approx(v, abs=0.001)
    assert [c[s]["non_rpo"] for s in c] == [near(20)] * 3
    assert [c[s]["backlog_draw"] for s in c] == [near(26.4), near(30), near(34.8)]
    assert [c[s]["new_contract"] for s in c] == [near(3.694), near(5.844), near(8.228)]
    assert [c[s]["haircut"] for s in c] == [near(-1.381)] * 3
    assert [f["raw"][s] / M for s in c] == [near(48.713), near(54.463), near(61.648)]


def test_hand_example_calibration():
    f = raw_forecast(hand_example(), "2026-11-04", SC)
    adj = calibrate.adjustment([-0.06, -0.02, -0.04], [], [], SC)
    assert (round(adj["bias"], 4), round(adj["sigma"], 3)) == (-0.0171, 0.082)
    done = calibrate.apply(f["raw"], adj, SC)
    assert [round(done[s]) for s in ("bear", "base", "bull")] == [47885382, 53537073, 60599711]  # 스펙 예시 JSON과 같은 값
    e = math.log(51.0 / (f["raw"]["base"] / M))
    assert round(calibrate.adjustment([-0.06, -0.02, -0.04, e], [], [], SC)["bias"], 3) == -0.023


def test_components_add_up_to_the_dollar():
    f = forecast(hand_example(), "2026-11-04", SC)
    for s, comp in f["components"].items():
        assert sum(comp.values()) == f["range"][s]
    assert f["range"]["bear"] <= f["range"]["base"] <= f["range"]["bull"]


def test_future_records_do_not_change_past_forecast():
    snap = hand_example()
    before = forecast(snap, "2026-08-10", SC)
    late = Snapshot("X", CAL, snap.baselines + [base("2026Q3", "2026-11-05T21:00:00Z", 99 * M, rpo=900 * M, rpo_12m_pct=0.9),
                                                base("2026Q2", "2026-08-11T21:00:00Z", 70 * M, version=2)],
                    snap.events + [ev("z1", "Z", "2026-08-12", amount_usd=500 * M), ev("a9", "A", "2026-08-13", "TERMINATION")])
    after = forecast(late, "2026-08-10", SC)
    assert after["range"] == before["range"] and after["components"] == before["components"]
    assert forecast(late, "2026-08-14", SC)["range"] != before["range"]


def test_walk_forward_uses_only_earlier_errors():
    cal = [quarter(f"2025Q{i}", a, b) for i, (a, b) in enumerate([("2025-01-01", "2025-03-31"), ("2025-04-01", "2025-06-30"), ("2025-07-01", "2025-09-30"), ("2025-10-01", "2025-12-31")], 1)]
    pubs = ["2025-05-08", "2025-08-07", "2025-11-10", "2026-02-26"]
    make = lambda revs: Snapshot("X", cal, [base(q["fiscal_quarter"], p + "T21:00:00Z", r * M, rpo=400 * M, rpo_12m_pct=0.5) for q, p, r in zip(cal, pubs, revs)], [])
    now = to_cutoff("2026-12-01")
    a, b = walk(make([50, 55, 60, 65]), SC, now), walk(make([50, 55, 60, 200]), SC, now)
    assert [r["fiscal_quarter"] for r in a] == ["2025Q2", "2025Q3", "2025Q4"]
    assert [r["as_of"] for r in a] == ["2025-08-06", "2025-11-09", "2026-02-25"]
    assert [r["base"] for r in a] == [r["base"] for r in b]  # 마지막 실적이 달라도 그 전 예측은 같다
    assert a[0]["forecast"]["adjustment"]["n"] == 0 and a[2]["forecast"]["adjustment"]["n"] == 2


def snap_with(*events, rpo=True):
    kw = {"rpo": 200 * M, "rpo_12m_pct": 0.6} if rpo else {}
    return Snapshot("X", CAL, [base("2026Q1", "2026-05-06T20:00:00Z", 45 * M, **kw), base("2026Q2", "2026-08-06T20:10:00Z", 50 * M, **kw)], list(events))


def new_money(*events, s="base", **kw):
    return raw_forecast(snap_with(*events, **kw), "2026-11-04", SC)["components"][s]["new_contract"] / M


YEAR = {"service_start": "2026-07-01", "service_end": "2027-06-30"}


def test_contract_signed_by_quarter_end_is_already_in_rpo():
    assert new_money(ev("a", "A", "2026-06-30", amount_usd=365 * M, **YEAR)) == 0
    assert new_money(ev("a", "A", "2026-07-01", amount_usd=365 * M, **YEAR)) > 80


def test_mou_before_quarter_end_still_counts():
    assert new_money(ev("a", "A", "2026-06-01", tier=3, amount_usd=365 * M, **YEAR)) == pytest.approx(92 * 0.075 * 0.9)


def test_only_the_increase_counts_after_absorbed_contract_grows():
    grown = [ev("a", "A", "2026-06-01", amount_usd=365 * M, **YEAR), ev("b", "A", "2026-08-01", "AMENDMENT", amount_usd=730 * M)]
    assert new_money(*grown) == pytest.approx(92 * 0.975 * 0.9)


def test_task_order_is_not_counted_twice_with_its_parent():
    parent = ev("p", "P", "2026-07-01", amount_type="CEILING", amount_usd=365 * M, **YEAR)
    child = ev("c", "C", "2026-07-01", amount_usd=100 * M, parent_contract_id="P", relation_to_parent="TASK_ORDER", **YEAR)
    want = (265 * 92 / 365 * 0.3 + 100 * 92 / 365) * 0.975 * 0.9
    assert new_money(parent, child) == pytest.approx(want)


def test_learning_funded_part_later_is_not_new_money():
    a = ev("a", "A", "2026-06-01", amount_type="CEILING", amount_usd=365 * M, **YEAR)
    b = ev("b", "A", "2026-08-01", "AMENDMENT", amount_type="CEILING", amount_usd=365 * M, funded_usd=365 * M)
    assert new_money(a, b) == pytest.approx(0)


def test_delay_moves_money_out_of_the_quarter():
    a = ev("a", "A", "2026-06-01", amount_usd=365 * M, **YEAR)
    f = raw_forecast(snap_with(a, ev("b", "A", "2026-08-01", "DELAY", delay_quarters=2)), "2026-11-04", SC)
    assert f["components"]["base"]["haircut"] / M == pytest.approx(-92)
    assert f["contracts"][0]["cut_kind"] == "DELAY_SHIFT"


def test_termination_of_unknown_contract_is_cut_and_never_added():
    f = raw_forecast(snap_with(ev("t", "T", "2026-08-20", "TERMINATION", amount_type="TERMINATION", amount_usd=12 * M, service_end="2027-08-19")), "2026-11-04", SC)
    assert f["components"]["base"]["haircut"] / M == pytest.approx(-12 * 42 / 365)
    assert f["components"]["base"]["new_contract"] == 0


def test_undisclosed_widens_only_bull_and_has_a_cap():
    many = [ev(f"u{i}", f"U{i}", "2026-07-10", amount_type="UNDISCLOSED") for i in range(9)]
    plain, f = raw_forecast(snap_with(), "2026-11-04", SC)["raw"], raw_forecast(snap_with(*many), "2026-11-04", SC)["raw"]
    assert (f["bear"], f["base"]) == (plain["bear"], plain["base"])
    assert f["bull"] / plain["bull"] == pytest.approx(1.05)


def test_no_rpo_company_uses_contract_ledger():
    old = ev("a", "A", "2026-01-05", amount_usd=365 * M, service_start="2026-01-01", service_end="2026-12-31")
    f = raw_forecast(snap_with(old, rpo=False), "2026-11-04", SC)
    assert f["draw_source"] == "CONTRACT_LEDGER" and "NO_RPO" in f["flags"]
    assert f["components"]["base"]["backlog_draw"] / M == pytest.approx(92 * 0.975)
    assert f["components"]["base"]["non_rpo"] == 0  # 분기 매출 50은 이미 이 계약으로 설명된다


def test_headline_backlog_and_previous_percent_fill_the_gap_before_10q():
    snap = Snapshot("X", CAL, [base("2026Q1", "2026-05-06T20:00:00Z", 45 * M, rpo=200 * M, rpo_12m_pct=0.6),
                               base("2026Q2", "2026-08-06T20:10:00Z", 50 * M, backlog=220 * M)], [])
    f = raw_forecast(snap, "2026-08-07", SC)
    assert f["draw_inputs"] == {"amount": 220 * M, "pct_12m": 0.6} and {"BACKLOG_USED", "P12_CARRIED"} <= set(f["flags"])


def test_unapproved_numbers_are_not_used():
    snap = snap_with(ev("a", "A", "2026-08-01", amount_usd=365 * M, review_status="PENDING_REVIEW", **YEAR))
    assert raw_forecast(snap, "2026-11-04", SC)["contracts"] == []
    for b in snap.baselines:
        b["review_status"] = "PENDING_REVIEW"
    with pytest.raises(NoForecast):
        raw_forecast(snap, "2026-11-04", SC)


def test_shrinkage_limits_and_width():
    one = calibrate.adjustment([0.5], [False], [], SC)
    assert one["bias"] == pytest.approx(0.1)  # 1/5만 반영
    assert calibrate.adjustment([0.9] * 20, [False] * 20, [], SC)["bias"] == pytest.approx(math.log(1.15))
    assert calibrate.adjustment([0] * 9, [False] * 9, [], SC)["width"] == 1.3
    assert calibrate.adjustment([0] * 9, [True] * 9, [], SC)["width"] < 1


def test_global_prior_needs_enough_companies_and_ignores_one_odd_company():
    prior = lambda rows: calibrate.adjustment([], [], rows, SC)["bias"]
    assert prior([("A", 0.1)] * 9 + [("B", 0.1)] * 9) == 0
    assert prior([(t, 0.05) for t in "ABCDE"]) == 0  # 5종목이지만 10건이 안 된다
    assert prior([(t, 0.05) for t in "ABCD"] * 2 + [("E", 0.9)] * 8) == pytest.approx(0.05)


def test_slippage_and_reliability_move_within_limits():
    e = [ev("a", "A", "2026-01-01", tier=3, amount_usd=10 * M), ev("b", "A", "2026-03-01", "UPGRADE", amount_usd=5 * M),
         ev("c", "B", "2026-01-01", tier=3, amount_usd=10 * M), ev("d", "B", "2026-03-01", "TERMINATION"),
         ev("f", "C", "2026-01-01", amount_usd=10 * M), ev("g", "C", "2026-03-01", "DELAY", delay_quarters=2)]
    slip, pr = calibrate.learned(e, SC)
    assert slip["n"] == 3 and slip["applied"] == pytest.approx(2 / 8) and slip["avg_quarters"] == 2
    assert pr["n"] == 2 and pr["score"] == pytest.approx(0.25)
    for t in (1, 2, 3):
        for s in ("bear", "base", "bull"):
            lo, hi = SC["tiers"][t][s]["range"]
            assert lo <= pr["weights"][t][s] <= hi
    assert pr["weights"][3]["base"] == 0.1  # 시작값 0.075에서 한계까지


def guided(revs, mids, events=()):
    """분기마다 다음 분기 전망치를 함께 발표한 회사. mids의 None은 전망치 없음."""
    ends = [("2025-01-01", "2025-03-31"), ("2025-04-01", "2025-06-30"), ("2025-07-01", "2025-09-30"), ("2025-10-01", "2025-12-31"), ("2026-01-01", "2026-03-31")]
    cal = [quarter(f"{b[:4]}Q{int(b[5:7]) // 3}", a, b) for a, b in ends]
    pubs = ["2025-05-08", "2025-08-07", "2025-11-10", "2026-02-26", "2026-05-07"]
    names = [q["fiscal_quarter"] for q in cal] + ["2026Q2"]
    rows = [base(n, p + "T21:00:00Z", r * M, rpo=400 * M, rpo_12m_pct=0.5, **({"guidance_quarter": nx, "guidance_low": (g - 2) * M, "guidance_mid": g * M, "guidance_high": (g + 2) * M} if g else {}))
            for n, nx, p, r, g in zip(names, names[1:], pubs, revs, mids)]
    return Snapshot("X", cal[:len(revs)], rows, list(events))


def test_base_is_guidance_plus_the_habit_learned_from_guided_quarters():
    f = forecast(guided([50, 55, 66, 77], [50, 60, 70, 80]), "2026-05-01", SC)
    assert f["anchor_source"] == "GUIDANCE" and f["components"]["base"]["anchor"] == 80 * M
    habit = 3 / 7 * math.log(1.1)  # 세 번 모두 10% 넘겼고, 자료가 적어 3/7만 반영
    assert f["range"]["base"] / M == pytest.approx(80 * math.exp(habit), abs=1e-3)


def test_quarters_without_guidance_do_not_teach_the_habit():
    f = forecast(guided([50, 55, 110, 77], [50, None, 70, 80]), "2026-05-01", SC)
    assert f["adjustment"]["n"] == 2  # 전망치 없이 두 배로 뛴 2025Q3는 세지 않는다
    assert f["range"]["base"] / M == pytest.approx(80 * math.exp(2 / 6 * math.log(1.1)), abs=1e-3)


def test_without_guidance_base_is_last_quarter_unchanged():
    f = forecast(guided([50, 55, 66, 77], [None] * 4), "2026-05-01", SC)
    assert f["anchor_source"] == "LAST_QUARTER" and f["range"]["base"] == 77 * M and "NO_GUIDANCE" in f["flags"]
    assert f["range"]["bear"] < 77 * M < f["range"]["bull"] and f["adjustment"]["n"] == 3


def test_contract_after_guidance_is_shown_but_never_added():
    year = {"service_start": "2026-01-01", "service_end": "2026-12-31"}
    line = lambda day: forecast(guided([50, 55, 66, 77], [50, 60, 70, 80], [ev("a", "A", day, amount_usd=365 * M, **year)]), "2026-05-01", SC)
    before, after = line("2026-02-20"), line("2026-03-02")  # 전망치 발표는 2026-02-26
    assert before["contract_line"]["usd"]["base"] == 0 and after["contract_line"]["usd"]["base"] / M == pytest.approx(90 * 0.975 * (1 - 1 / 6 * 0.5))
    assert before["range"] == after["range"]


def test_old_ceiling_contract_is_not_counted_again_after_guidance():
    year = {"service_start": "2026-01-01", "service_end": "2026-12-31"}
    old = ev("a", "A", "2025-12-18", amount_type="CEILING", amount_usd=365 * M, funded_usd=73 * M, **year)
    f = forecast(guided([50, 55, 66, 77], [50, 60, 70, 80], [old]), "2026-05-01", SC)
    assert f["contract_line"]["usd"] == {"bear": 0, "base": 0, "bull": 0}


def test_backlog_formula_is_reference_only():
    s = guided([50, 55, 66, 77], [50, 60, 70, 80])
    f, g = anchored(s, "2026-05-01", SC), raw_forecast(s, "2026-05-01", SC)
    assert f["reference"]["range"] == g["raw"] and f["raw"]["base"] == 80 * M


def test_scorecard_compares_same_quarters():
    rows = [{"actual": 100, "base": 90, "ape": 0.1, "in_band": True, "guidance_ape": 0.05}, {"actual": 100, "base": 50, "ape": 0.5, "in_band": False, "guidance_ape": None}]
    s = summary(rows)
    assert (s["mape"], s["mape_vs_guidance"], s["guidance_mape"], s["beats_guidance"], s["coverage"]) == (0.3, 0.1, 0.05, False, 0.5)


def test_new_york_dates():
    assert ny_date("2026-08-10T03:30:00Z") == "2026-08-09" and ny_date("2026-11-09T21:06:21Z") == "2026-11-09"
    assert day_before("2026-03-01T12:00:00Z") == "2026-02-28"


def test_undisclosed_percent_is_learned_from_past_quarters():
    snap = Snapshot("X", CAL, [base("2026Q1", "2026-05-06T20:00:00Z", 45 * M, rpo=1000 * M), base("2026Q2", "2026-08-06T20:10:00Z", 50 * M, rpo=1200 * M)], [])
    first, f = raw_forecast(snap, "2026-05-10", SC), raw_forecast(snap, "2026-11-04", SC)
    assert first["draw_source"] == "RPO_DEFAULT_PCT" and first["raw"]["base"] == pytest.approx(100 * M)
    assert f["draw_source"] == "LEARNED_RATE" and f["raw"]["base"] == pytest.approx(60 * M)  # 50/1000 × 1200


def test_pending_acquisition_is_flagged():
    e = {**ev("m", None, "2026-08-01"), "event_class": "M_AND_A", "review_status": "PENDING_REVIEW"}
    assert "M_AND_A_PENDING" in raw_forecast(snap_with(e), "2026-11-04", SC)["flags"]
