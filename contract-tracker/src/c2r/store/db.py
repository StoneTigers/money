"""ledger를 읽어 작업용 SQLite를 처음부터 다시 만든다."""
import json
import os
import sqlite3
from pathlib import Path

from ..ledger.fold import CONTRACT_COLUMNS, fold_contracts
from ..timeutil import now_utc

SCHEMA = Path(__file__).with_name("schema.sql")
CAPITAL = {"FINANCING", "M_AND_A", "DEBT"}


def _insert(con, table, row):
    cols = [c[1] for c in con.execute(f"PRAGMA table_info({table})")]
    use = [c for c in cols if c in row]
    vals = [json.dumps(row[c], ensure_ascii=False) if isinstance(row[c], (list, dict)) else row[c] for c in use]
    return con.execute(f"INSERT INTO {table} ({','.join(use)}) VALUES ({','.join('?' * len(use))})", vals).lastrowid


def latest_reviews(reviews):
    """대상별 마지막 검토만 남긴다. RESET은 검토 전으로 되돌린 것."""
    last = {}
    for r in sorted(reviews, key=lambda r: (r["reviewed_at"], r["review_id"])):
        last[r["target"]] = r
    return {k: r for k, r in last.items() if r["action"] != "RESET"}


def reviewed_events(events, reviews):
    """후보 사건에 검토 결과를 입힌다. 수정하면 원본(revision 1)은 REJECTED로 남기고 revision 2를 만든다."""
    out = []
    last = latest_reviews(reviews)
    for e in events:
        r = last.get(e["event_key"])
        base = {**e, "revision": 1, "review_status": "PENDING_REVIEW"}
        if not r:
            out.append(base)
            continue
        meta = {"reviewed_at": r["reviewed_at"], "review_channel": r["channel"], "review_note": r.get("note")}
        link = {k: r.get(k) for k in ("contract_id", "parent_contract_id", "relation_to_parent")}
        if r["action"] == "REJECT":
            out.append({**base, **meta, "review_status": "REJECTED"})
        elif r.get("edits"):
            out.append({**base, **meta, "review_status": "REJECTED", "review_note": "수정본으로 대체"})
            out.append({**base, **r["edits"], **link, **meta, "revision": 2, "review_status": "EDITED"})
        else:
            out.append({**base, **link, **meta, "review_status": "APPROVED"})
    return out


def rebuild(cfg, ledger, path=None):
    """새 파일에 만든 뒤 바꿔치기한다. 중간에 실패하면 이전 DB가 그대로 남는다."""
    path = Path(path or cfg.sqlite_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        for t in cfg.watchlist:
            _fill_ticker(con, t, ledger)
        con.commit()
        bad = con.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise RuntimeError(f"연결이 끊긴 기록이 있습니다: {bad[:3]}")
    finally:
        con.close()
    os.replace(tmp, path)
    return path


def _fill_ticker(con, t, ledger):
    tk, stamp = t["ticker"], now_utc()
    _insert(con, "tickers", {**t, "company_name": t["name"], "sector_tags": t["tags"], "active": int(t["active"]), "recorded_at": stamp})
    cal = {}
    for r in ledger.read(tk, "calendar"):  # 추정 날짜는 확정 날짜로 바뀐다
        old = cal.get(r["fiscal_quarter"])
        if not old or old["is_estimated"] or not r["is_estimated"]:
            cal[r["fiscal_quarter"]] = r
    for r in cal.values():
        _insert(con, "fiscal_calendar", {**r, "ticker": tk})
    for r in ledger.read(tk, "documents"):
        _insert(con, "source_documents", r)

    reviews = ledger.read(tk, "reviews")
    last = latest_reviews(reviews)
    for r in ledger.read(tk, "baselines"):
        rv = last.get(f"baseline:{tk}:{r['fiscal_quarter']}:{r['version']}")
        if rv:
            r = {**r, **(rv.get("edits") or {})}
            r["review_status"] = "REJECTED" if rv["action"] == "REJECT" else ("EDITED" if rv.get("edits") else "APPROVED")
        _insert(con, "earnings_baselines", r)

    events = reviewed_events(ledger.read(tk, "events"), reviews)
    contracts = fold_contracts(events, list(cal.values()))
    pending = list(contracts.values())
    con.execute("PRAGMA defer_foreign_keys = ON")
    for c in pending:
        _insert(con, "contracts", {**{k: c.get(k) for k in CONTRACT_COLUMNS}, "ticker": tk, "updated_at": c["updated_at"]})
    prev = {}
    for e in events:
        row = dict(e)
        if row["revision"] > 1:
            row["supersedes_event_id"] = prev[e["event_key"]]
        eid = _insert(con, "contract_events", row)
        prev[e["event_key"]] = eid
        if e.get("contract_id") and e["review_status"] in ("APPROVED", "EDITED"):
            if contracts[e["contract_id"]]["last_event_key"] == e["event_key"]:
                con.execute("UPDATE contracts SET last_event_id=? WHERE contract_id=?", (eid, e["contract_id"]))
        if e["event_class"] in CAPITAL and e.get("capital_kind") and e["review_status"] in ("APPROVED", "EDITED"):
            _insert(con, "capital_events", {"event_id": eid, "kind": e["capital_kind"], "amount_usd": e.get("amount_usd"),
                                            "is_ceiling": int(e.get("amount_type") == "CEILING"), "closing_date": e.get("closing_date")})


def connect(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con
