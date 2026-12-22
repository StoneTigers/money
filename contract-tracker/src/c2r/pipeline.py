"""수집 한 번: 새 공시·뉴스를 찾아 후보를 대기함에 넣고 분기 기준점을 갱신한다."""
import datetime as dt
import hashlib

from .collectors import press, sec
from .collectors.baseline import build_baselines
from .collectors.http import HttpClient, HttpError, NotFound
from .extract.extractor import Extractor
from .extract.llm import LLMError
from .timeutil import now_utc

EVENT_FORMS = {"8-K", "8-K/A"}
BACKFILL_DAYS = 7


def _event_rows(ticker, doc, events):
    late = dt.datetime.fromisoformat(doc["recorded_at"][:10]) - dt.datetime.fromisoformat(doc["filing_or_pub_date"][:10])
    return [{**e, "event_key": hashlib.sha256(f"{doc['doc_id']}|{i}".encode()).hexdigest()[:16], "ticker": ticker,
             "doc_id": doc["doc_id"], "filing_or_pub_date": doc["filing_or_pub_date"], "recorded_at": doc["recorded_at"],
             "is_backfill": int(late.days > BACKFILL_DAYS)} for i, e in enumerate(events)]


def _save(ledger, ticker, doc, events):
    # 사건을 먼저 쓴다. 중간에 꺼져도 문서가 '처리됨'으로 남아 사건이 사라지는 일이 없다
    new = ledger.append(ticker, "events", _event_rows(ticker, doc, events))
    ledger.append(ticker, "documents", [doc])
    return len(new)


def collect_filings(cfg, client, ledger, extractor, t, since, log):
    tk = t["ticker"]
    done = {d["doc_id"] for d in ledger.read(tk, "documents")}
    count = 0
    filings = sec.list_filings(client, tk, t["cik"], since, EVENT_FORMS)
    for f in sorted(filings, key=lambda f: f.accepted):
        doc_id = f"sec:{f.accession}:{f.primary_doc}"
        if doc_id in done:
            continue
        if extractor.exhausted:
            log(f"{tk}: LLM 호출 한도에 닿았거나 LLM 서버가 응답하지 않아 나머지는 다음 실행으로 넘깁니다")
            break
        urls = [f.primary_url]
        if {"1.01", "1.02", "2.02", "7.01", "8.01"} & set(f.items):
            urls += [d["url"] for d in sec.list_documents(client, f) if d["kind"] == "EX99"]
        text = "\n".join(sec.html_to_text(client.get_text(u)) for u in dict.fromkeys(urls) if u.lower().endswith((".htm", ".html", ".txt")))
        try:
            result, reason, events = extractor.run(tk, f.form, f.items, text, f.accepted, f"SEC {f.form} {','.join(f.items)}")
        except LLMError as e:
            log(f"{tk} {f.accession}: LLM 실패, 다음에 다시 시도합니다 ({e})")
            continue
        doc = {"doc_id": doc_id, "ticker": tk, "source_type": "SEC_8K", "form_items": ",".join(f.items), "url": f.primary_url,
               "filing_or_pub_date": f.accepted, "pub_precision": "SECOND", "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
               "triage_result": result, "triage_reason": reason, "recorded_at": now_utc()}
        n = _save(ledger, tk, doc, events)
        count += n
        log(f"{tk} {f.accepted[:10]} 8-K {','.join(f.items)}: {reason} → 후보 {n}건")
    return count


def collect_press(cfg, client, ledger, extractor, t, since, log):
    if not t.get("ir_rss_url"):
        return 0
    tk, count = t["ticker"], 0
    done = {d["doc_id"] for d in ledger.read(tk, "documents")}
    for item in press.fetch_feed(client, t["ir_rss_url"]):
        doc_id = "pr:" + hashlib.sha256((item.get("guid") or item["url"]).encode()).hexdigest()[:16]
        if doc_id in done or not item.get("published") or item["published"][:10] < since or extractor.exhausted:
            continue
        try:
            text = item["title"] + "\n" + sec.html_to_text(client.get_text(item["url"]))
            result, reason, events = extractor.run(tk, "PR", (), text, item["published"], "보도자료")
        except (LLMError, HttpError, NotFound) as e:
            log(f"{tk} 보도자료 실패, 다음에 다시 시도합니다 ({e})")
            continue
        doc = {"doc_id": doc_id, "ticker": tk, "source_type": "IR_RSS", "form_items": None, "url": item["url"],
               "filing_or_pub_date": item["published"], "pub_precision": "SECOND", "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
               "triage_result": result, "triage_reason": reason, "recorded_at": now_utc()}
        count += _save(ledger, tk, doc, events)
    return count


def collect_baselines(client, ledger, t, quarters, log):
    tk, stamp = t["ticker"], now_utc()
    cal, rows = build_baselines(client, tk, t["cik"], quarters)
    ledger.append(tk, "calendar", [{k: r[k] for k in ("fiscal_quarter", "period_start", "period_end", "is_estimated")} for r in cal])
    old, skip, fresh = ledger.read(tk, "baselines"), {"version", "recorded_at"}, []
    body = lambda r: {k: v for k, v in r.items() if k not in skip}
    for r in rows:
        same = [o for o in old + fresh if o["fiscal_quarter"] == r["fiscal_quarter"]]
        if any(body(o) == body(r) for o in same):
            continue
        fresh.append({**r, "version": max((o["version"] for o in same), default=0) + 1, "recorded_at": stamp})
    n = len(ledger.append(tk, "baselines", fresh))
    log(f"{tk}: 분기 기준점 {n}건 추가")
    return n


def collect(cfg, ledger, llm, user_agent, tickers=None, since=None, quarters=8, log=print):
    s = cfg.settings["sec"]
    client = HttpClient(user_agent, s["max_requests_per_second"], cfg.root / s["cache_dir"], s["retries"])
    extractor = Extractor(cfg, llm)
    today = now_utc()[:10]
    extractor.calls = sum(d["triage_result"] == "SEND_TO_LLM" and d["recorded_at"][:10] == today
                          for tk in ledger.tickers() for d in ledger.read(tk, "documents"))
    since = since or (dt.date.fromisoformat(today) - dt.timedelta(days=120)).isoformat()
    failed = []
    for t in cfg.active(tickers):
        if t["filer_type"] == "FOREIGN":
            log(f"{t['ticker']}: 외국 기업은 아직 지원하지 않아 건너뜁니다")
            continue
        for name, job in (("기준점", lambda: collect_baselines(client, ledger, t, quarters, log)),
                          ("공시", lambda: collect_filings(cfg, client, ledger, extractor, t, since, log)),
                          ("뉴스", lambda: collect_press(cfg, client, ledger, extractor, t, since, log))):
            try:
                job()
            except (HttpError, NotFound, OSError, ValueError, KeyError) as e:  # 한 종목이 실패해도 나머지는 계속한다
                failed.append(f"{t['ticker']} {name}")
                log(f"{t['ticker']} {name} 수집 실패: {type(e).__name__}: {e}")
    return failed
