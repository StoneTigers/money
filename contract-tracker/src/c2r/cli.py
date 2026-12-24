"""명령줄 도구. python -m c2r <명령>"""
import argparse
import os
import sys
from pathlib import Path

from . import notify
from .config import ConfigError, load_config, sec_user_agent
from .export.bundle import ExportError
from .notify import NotifyError
from .ledger.dedupe import propose
from .ledger.fold import FoldError
from .review.base import ReviewError, ReviewService
from .store import pit
from .store.db import connect, rebuild
from .store.ledger import Ledger, LedgerError


def usd(v):
    if v is None:
        return "비공개"
    return f"${v / 1e9:,.2f}B" if abs(v) >= 1e9 else f"${v / 1e6:,.1f}M"


def show_event(e, prop=None, full=False):
    print(f"[{e['event_key'][:8]}] {e['ticker']} {e['filing_or_pub_date'][:10]}  {e['event_class']}/{e['event_type']}"
          f"  Tier {e.get('tier') or '?'}  {usd(e.get('amount_usd'))} ({e.get('amount_type')})  확신 {e['confidence']:.2f}")
    print(f"    상대방: {e.get('counterparty') or '미상'}   사업: {e.get('program_name') or '-'}")
    q = e["quote"] if full else e["quote"][:220]
    print(f"    원문: {q}")
    for a in e.get("assumptions") or []:
        print(f"    가정: {a}")
    if prop and prop["verdict"] != "NEW":
        word = "같은 계약으로 보임" if prop["verdict"] == "LINK" else "같은 계약일 수 있음"
        print(f"    {word}: {prop['contract_id']} (점수 {prop['score']:.2f}, {', '.join(prop['reasons'])})")


def cmd_collect(a, cfg, led):
    from .extract.llm import make_llm
    from .pipeline import collect
    llm = None if a.no_llm else make_llm(cfg.settings)
    if llm is None:
        print("LLM 키가 없거나 꺼져 있어 규칙으로만 후보를 찾습니다")
    failed = collect(cfg, led, llm, sec_user_agent(), a.ticker, a.since, a.quarters,
                     log=lambda m: print(m, flush=True))
    rebuild(cfg, led)
    n = sum(len(svc_p) for t in led.tickers() for svc_p in ReviewService(led).pending(t))
    print(f"검토를 기다리는 항목 {n}건. 'python -m c2r review'로 볼 수 있습니다")
    if failed:
        print("실패한 작업: " + ", ".join(failed))
        return 1


def cmd_review(a, cfg, led):
    svc, rules = ReviewService(led), cfg.scoring["dedupe"]
    edits = {}
    for kv in a.set or []:
        if "=" not in kv:
            raise ReviewError(f"--set은 항목=값 모양이어야 합니다: {kv}")
        k, v = kv.split("=", 1)
        edits[k] = v
    action = "APPROVE" if a.approve else "REJECT" if a.reject else "RESET" if a.reset else None
    if a.id and a.id.startswith("baseline:") and a.id.endswith(":all"):
        if action != "APPROVE" or edits:
            raise ReviewError("한꺼번에 할 수 있는 것은 --approve뿐입니다")
        tk = a.id.split(":")[1].upper()
        rows = svc.pending(tk)[1]
        for b in rows:
            svc.decide_baseline(tk, b["fiscal_quarter"], b["version"], action, note=a.note)
        print(f"{tk} 기준점 {len(rows)}건을 승인했습니다")
    elif a.id and a.id.startswith("baseline:"):
        try:
            _, tk, q, v = a.id.split(":")
            v = int(v)
        except ValueError:
            raise ReviewError("기준점은 baseline:RKLB:2026Q3:2 모양으로 적어 주세요") from None
        if not action:
            raise ReviewError("--approve, --reject, --reset 가운데 하나를 골라 주세요")
        svc.decide_baseline(tk.upper(), q, v, action, edits, note=a.note)
    elif a.id and action:
        tk, _ = svc.find(a.id)
        rec = svc.decide(a.id, action, a.contract, a.parent, a.relation, edits, note=a.note)
        if rec.get("contract_id"):
            print(f"계약 {rec['contract_id']}에 연결했습니다")
    elif a.id:
        if edits:
            raise ReviewError("--set은 --approve와 함께 써 주세요")
        tk, e = svc.find(a.id)
        show_event(e, propose(e, svc.contracts(tk).values(), rules), full=True)
        doc = next(d for d in led.read(tk, "documents") if d["doc_id"] == e["doc_id"])
        print(f"    링크: {doc['url']}")
        return
    else:
        total = 0
        for tk in led.tickers():
            if a.ticker and tk not in [x.upper() for x in a.ticker]:
                continue
            ev, base = svc.pending(tk)
            known = list(svc.contracts(tk).values())
            for e in ev:
                show_event(e, propose(e, known, rules))
            for b in base:
                print(f"[baseline:{tk}:{b['fiscal_quarter']}:{b['version']}] 매출 {usd(b.get('revenue'))}  RPO {usd(b.get('rpo'))}"
                      f"  12개월 비율 {b.get('rpo_12m_pct')}  가이던스 {usd(b.get('guidance_low'))}~{usd(b.get('guidance_high'))} ({b.get('guidance_quarter')})")
            total += len(ev) + len(base)
        print(f"검토 대기 {total}건")
        return
    rebuild(cfg, led)
    print("저장했습니다")


def cmd_contracts(a, cfg, led):
    con = connect(rebuild(cfg, led))
    try:
        for t in cfg.active(a.ticker):
            for c in pit.contracts_as_of(con, t["ticker"], a.as_of).values():
                print(f"{c['contract_id']}  {c['stage']}  Tier {c['tier']}  {usd(c['amount_usd'])} ({c['amount_type']})  "
                      f"{c['counterparty'] or '미상'}  체결 {c['signed_date'] or '?'}  RPO 포함 {c['rpo_absorbed_quarter'] or '아님'}  사건 {len(c['event_keys'])}건")
    finally:
        con.close()


def cmd_baselines(a, cfg, led):
    con = connect(rebuild(cfg, led))
    try:
        for t in cfg.active(a.ticker):
            b = pit.baseline_as_of(con, t["ticker"], a.as_of, include_pending=True)
            if not b:
                print(f"{t['ticker']}: 그 시점에 알 수 있던 기준점이 없습니다")
                continue
            print(f"{t['ticker']} {b['fiscal_quarter']} v{b['version']} ({b['review_status']}, 공표 {b['filing_or_pub_date']})")
            for k in ("revenue", "revenue_ltm", "guidance_low", "guidance_high", "rpo", "backlog", "deferred_rev_current", "deferred_rev_noncurrent"):
                print(f"    {k}: {usd(b[k]) if b[k] is not None else '-'}")
            print(f"    rpo_12m_pct: {b['rpo_12m_pct']}")
    finally:
        con.close()


def _snap(con, cfg, t, pending):
    from .forecast.run import snapshot
    return snapshot(con, t["ticker"], pending)


ANCHOR = {"GUIDANCE": "회사 전망치 중간값", "LAST_QUARTER": "직전 분기 매출 (회사 전망치 없음, 참고용)"}


def cmd_forecast(a, cfg, led):
    from .forecast.engine import NoForecast
    from .forecast.run import forecast, other_errors
    from .timeutil import to_cutoff
    con = connect(rebuild(cfg, led))
    try:
        snaps = {t["ticker"]: _snap(con, cfg, t, a.include_pending) for t in cfg.active()}
        if a.include_pending:
            print("미리보기: 승인 전 분기 기준값까지 써서 계산했습니다")
        for t in cfg.active(a.ticker):
            snap = snaps.get(t["ticker"]) or _snap(con, cfg, t, a.include_pending)
            try:
                f = forecast(snap, a.as_of, cfg.scoring, other_errors(snaps, t["ticker"], cfg.scoring, to_cutoff(a.as_of)))
            except NoForecast as e:
                print(f"{t['ticker']}: 예측하지 못했습니다. {e}")
                continue
            r, g = f["range"], f["guidance"]
            print(f"{t['ticker']} {f['target']['fiscal_quarter']}  Bear {usd(r['bear'])}  Base {usd(r['base'])}  Bull {usd(r['bull'])}"
                  + (f"  회사 전망치 중간값 {usd(g['mid'])}" if g else "  회사 전망치 없음"))
            c, line = f["components"]["base"], f["contract_line"]
            print(f"    {ANCHOR[f['anchor_source']]}: {usd(c['anchor'])}")
            if c["calibration"]:
                print(f"    버릇 보정(지난 분기들에 회사가 전망치를 넘기거나 밑돈 만큼): {usd(c['calibration'])}")
            if f["contracts"]:
                print(f"    따로 봄, 위 숫자에 넣지 않음: {line['since']} 뒤에 생기거나 바뀐 계약 {usd(round(line['usd']['base']))}")
            print(f"    참고, 수주잔고 식: {usd(round(f['reference']['range']['base']))}")
            if f["flags"]:
                print("    표시: " + ", ".join(f["flags"]))
    finally:
        con.close()


def cmd_backtest(a, cfg, led):
    from .forecast.run import other_errors, summary, walk
    from .timeutil import now_utc
    con = connect(rebuild(cfg, led))
    sc = cfg.scoring
    try:
        now = now_utc()
        snaps = {t["ticker"]: _snap(con, cfg, t, a.include_pending) for t in cfg.active()}
        for t in cfg.active(a.ticker):
            snap = snaps.get(t["ticker"]) or _snap(con, cfg, t, a.include_pending)
            rows = walk(snap, sc, now, other_errors(snaps, t["ticker"], sc, now))[-a.quarters:]
            if not rows:
                print(f"{t['ticker']}: 비교할 승인된 분기 실적이 부족합니다")
                continue
            print(t["ticker"])
            for r in rows:
                print(f"  {r['fiscal_quarter']} (기준일 {r['as_of']})  [{usd(r['bear'])} / {usd(r['base'])} / {usd(r['bull'])}]  실제 {usd(r['actual'])}"
                      f"  오차 {r['ape']:.1%}  범위 {'안' if r['in_band'] else '밖'}  회사 전망치 오차 {'-' if r['guidance_ape'] is None else format(r['guidance_ape'], '.1%')}")
            s = summary(rows)
            print(f"  평균 오차 {s['mape']:.1%}, 범위 안에 든 비율 {s['coverage']:.0%}"
                  + (f", 회사 전망치가 있던 분기만 비교하면 {s['mape_vs_guidance']:.1%} 대 {s['guidance_mape']:.1%}"
                     f" ({'이 툴이 더 정확' if s['beats_guidance'] else '회사 전망치가 더 정확'})" if s["guidance_mape"] is not None else ""))
    finally:
        con.close()


def cmd_export(a, cfg, led):
    from .export.bundle import build, save_live, write
    from .forecast.run import scoring_hash
    from .store.db import save_allocations, save_results
    con = connect(rebuild(cfg, led))
    try:
        files, records, every, now = build(con, cfg, led, include_pending=a.include_pending)
        if a.include_pending and not a.out:
            raise ConfigError("승인 전 값으로 만든 미리보기는 --out 폴더를 따로 정해 주세요")
        saved = 0 if a.include_pending else save_live(led, records)
        for tk, rows in every.items():
            save_results(con, tk, led.read(tk, "forecasts"), rows, scoring_hash(cfg.scoring))
        for tk, f in now.items():
            save_allocations(con, tk, f["contracts"], f["target"]["fiscal_quarter"])
        out = Path(a.out) if a.out else cfg.root / cfg.settings["export"]["out_dir"]
        write(files, out)
        print(f"{out}에 파일 {len(files)}개를 만들었습니다. 새로 기록한 예측 {saved}건")
    finally:
        con.close()


def _sec_client(cfg):
    from .collectors.http import HttpClient
    sec = cfg.settings["sec"]
    return HttpClient(sec_user_agent(), sec["max_requests_per_second"], cfg.root / sec["cache_dir"], sec["retries"])


def cmd_bigmoney(a, cfg, led):
    from .bigmoney.build import run
    failed = run(cfg.root, _sec_client(cfg), a.ticker, a.out, log=lambda m: print(m, flush=True))
    if failed:
        print("실패한 종목: " + ", ".join(failed))
        return 1


def cmd_bigmoney_update(a, cfg, led):
    """3: 일부 회사 실패(알림 글에 들어감). 1, 2: 실행 자체가 실패."""
    from .bigmoney.alerts import update
    failed = update(cfg.root, _sec_client(cfg), log=lambda m: print(m, flush=True))
    if a.send:
        cmd_bigmoney_send(a, cfg, led)
    return 3 if failed else 0


def cmd_bigmoney_send(a, cfg, led):
    from .bigmoney.alerts import send
    print(f"알림 {send(cfg.root, notify.from_env())}건 처리")


def cmd_jump_update(a, cfg, led):
    from .jump.run import update
    update(cfg.root, _sec_client(cfg), a.all, log=lambda m: print(m, flush=True))


def cmd_notify(a, cfg, led):
    notify.from_env().send({"test": "[큰돈 추적] 시험 알림이에요. 이 글이 보이면 연결이 잘 된 거예요.",
                            "failed": "[큰돈 추적] 자동 확인이 중간에 멈췄어요. 앱에는 전에 받은 자료가 보여요. "
                                      "다음 확인도 실패할 수 있으니 Claude에게 '자동 확인 고쳐 줘'라고 해 주세요."}[a.kind]
                           + (f"\n기록: {a.link}" if a.link else ""))


def cmd_rebuild(a, cfg, led):
    print(f"다시 만들었습니다: {rebuild(cfg, led)}")


def parser():
    p = argparse.ArgumentParser(prog="c2r", description="대형계약 매출 예측 툴")
    p.add_argument("--root", default=os.environ.get("C2R_ROOT", str(Path(__file__).resolve().parents[2])))
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("collect", help="새 공시와 뉴스를 모아 대기함에 넣기")
    c.add_argument("--ticker", action="append")
    c.add_argument("--since", help="이 날짜부터 (YYYY-MM-DD). 기본은 최근 120일")
    c.add_argument("--quarters", type=int, default=8)
    c.add_argument("--no-llm", action="store_true")
    r = s.add_parser("review", help="대기함 보기, 승인, 수정, 제외")
    r.add_argument("id", nargs="?")
    g = r.add_mutually_exclusive_group()
    for x in ("approve", "reject", "reset"):
        g.add_argument(f"--{x}", action="store_true")
    r.add_argument("--contract", help="new 또는 기존 계약번호")
    r.add_argument("--parent")
    r.add_argument("--relation")
    r.add_argument("--set", action="append", metavar="항목=값")
    r.add_argument("--note")
    r.add_argument("--ticker", action="append")
    for name, text in (("contracts", "계약 목록"), ("baselines", "분기 기준점")):
        q = s.add_parser(name, help=text + " (--as-of로 과거 시점)")
        q.add_argument("--ticker", action="append")
        q.add_argument("--as-of")
    f = s.add_parser("forecast", help="다음 분기 매출 예측 (--as-of로 과거 시점)")
    f.add_argument("--as-of")
    k = s.add_parser("backtest", help="과거 분기마다 발표 하루 전으로 돌아가 예측하고 실제와 비교")
    k.add_argument("--quarters", type=int, default=8)
    x = s.add_parser("export", help="화면용 JSON 만들기")
    x.add_argument("--out")
    for q in (f, k):
        q.add_argument("--ticker", action="append")
    for q in (f, k, x):
        q.add_argument("--include-pending", action="store_true", help="승인 전 분기 기준값도 써서 미리보기")
    b = s.add_parser("bigmoney", help="큰돈 추적 자료 만들기 (매출 예측과 별개)")
    b.add_argument("--ticker", action="append")
    b.add_argument("--out")
    u = s.add_parser("bigmoney-update", help="큰돈 추적 자료를 새로 만들고 새로 생긴 큰 변화를 알림 글로 적기")
    u.add_argument("--send", action="store_true", help="적은 글을 바로 보내기")
    ju = s.add_parser("jump-update", help="새 분기보고서가 나온 회사의 실적 급증 순위를 고치고 알림 글로 적기")
    ju.add_argument("--all", action="store_true", help="모든 회사를 다시 계산하기 (알림 없음)")
    s.add_parser("bigmoney-send", help="적어 둔 알림 글 보내기")
    n = s.add_parser("notify", help="시험 알림이나 실패 알림 한 건 보내기")
    n.add_argument("kind", choices=["test", "failed"])
    n.add_argument("--link")
    s.add_parser("rebuild", help="원본 기록으로 SQLite 다시 만들기")
    return p


def main(argv=None):
    for out in (sys.stdout, sys.stderr):  # Windows 콘솔에서 한글이 깨지지 않게
        if hasattr(out, "reconfigure"):
            out.reconfigure(encoding="utf-8")
    a = parser().parse_args(argv)
    try:
        cfg = load_config(a.root)
        return globals()["cmd_" + a.cmd.replace("-", "_")](a, cfg, Ledger(cfg.ledger_dir)) or 0
    except (ConfigError, ReviewError, LedgerError, FoldError, ExportError, NotifyError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
