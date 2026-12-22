"""과거 시점 재구성. 그날까지 공표된 기록만으로 계약과 기준점을 다시 만든다."""
from ..ledger.fold import fold_contracts
from ..timeutil import to_cutoff

OK_EVENT = ("APPROVED", "EDITED")
OK_BASE = ("AUTO_XBRL", "APPROVED", "EDITED")


def events_as_of(con, ticker, as_of=None, system_time=False):
    """system_time=True면 우리가 실제로 적재·승인한 시각까지 따진다(실시간 성적 재현용)."""
    cut = to_cutoff(as_of)
    sql = "SELECT * FROM contract_events WHERE ticker=? AND review_status IN (?,?) AND filing_or_pub_date<=?"
    args = [ticker, *OK_EVENT, cut]
    if system_time:
        sql += " AND recorded_at<=? AND reviewed_at<=?"
        args += [cut, cut]
    return [dict(r) for r in con.execute(sql + " ORDER BY filing_or_pub_date, event_id", args)]


def calendar(con, ticker):
    return [dict(r) for r in con.execute("SELECT * FROM fiscal_calendar WHERE ticker=? ORDER BY period_end", (ticker,))]


def contracts_as_of(con, ticker, as_of=None, system_time=False):
    return fold_contracts(events_as_of(con, ticker, as_of, system_time), calendar(con, ticker))


def baseline_as_of(con, ticker, as_of=None, include_pending=False):
    """그 시점에 알 수 있던 가장 최근 분기의 기준점. 없으면 None."""
    status = OK_BASE + (("PENDING_REVIEW",) if include_pending else ())
    row = con.execute(
        f"""SELECT b.* FROM earnings_baselines b JOIN fiscal_calendar f USING (ticker, fiscal_quarter)
            WHERE b.ticker=? AND b.filing_or_pub_date<=? AND b.review_status IN ({','.join('?' * len(status))})
            ORDER BY f.period_end DESC, b.filing_or_pub_date DESC, b.version DESC LIMIT 1""",
        (ticker, to_cutoff(as_of), *status)).fetchone()
    return dict(row) if row else None
