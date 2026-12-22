"""분기별 기준점(baseline: 그 분기에 알려진 매출, 수주잔고, 전망)을 만든다.

한 분기에 두 판이 생길 수 있다. 1판은 실적 발표문(8-K Item 2.02)만,
2판은 10-Q/10-K까지 반영한다. 시점 재구성을 위해 각 판은 그때 알 수 있던 값만 담는다.
"""
import calendar
import json
from datetime import date, timedelta

from . import filing_text as ft
from . import sec, xbrl

TEXT_FIELDS = ("rpo", "rpo_12m_pct", "rpo_excludes_short_term", "backlog", "backlog_12m_pct",
               "backlog_definition")
VALUE_FIELDS = ("revenue", "revenue_ltm", "revenue_inorganic", "guidance_quarter", "guidance_low",
                "guidance_mid", "guidance_high", "guidance_basis", "rpo", "rpo_12m_pct",
                "rpo_excludes_short_term", "backlog", "backlog_12m_pct", "backlog_funded",
                "backlog_definition", "backlog_equals_rpo", "deferred_rev_current",
                "deferred_rev_noncurrent")


def _day(iso, delta):
    return (date.fromisoformat(iso) + timedelta(days=delta)).isoformat()


def _shift_quarter(end, steps):
    """분기 끝 날짜를 분기 단위로 옮긴 추정값."""
    d = date.fromisoformat(end)
    if d.day != calendar.monthrange(d.year, d.month)[1]:
        return _day(end, 91 * steps)
    total = d.year * 12 + d.month - 1 + 3 * steps
    y, m = divmod(total, 12)
    return date(y, m + 1, calendar.monthrange(y, m + 1)[1]).isoformat()


def _offset(a, b):
    """b에서 a까지 몇 분기인지."""
    return round((date.fromisoformat(a) - date.fromisoformat(b)).days / 91.31)


def _labeler(facts, periodic):
    """분기 끝 날짜 -> (회계연도, 분기번호). 가장 최근 연차보고서를 기준점으로 센다."""
    labels = xbrl.fiscal_labels(facts)
    known = [f for f in periodic if f.accession in labels]
    if not known:
        raise ValueError("회계분기를 알 수 있는 10-Q/10-K가 없습니다")
    annual = [f for f in known if f.form.startswith("10-K")]
    anchor = max(annual or known, key=lambda f: f.report_date)
    fy, q = labels[anchor.accession]

    def label(end):
        year, quarter = divmod(fy * 4 + q - 1 + _offset(end, anchor.report_date), 4)
        return year, quarter + 1
    return label


def _name(label):
    return "%dQ%d" % label


class _Release:
    """실적 발표 8-K와 그 첨부 보도자료."""

    def __init__(self, client, filing):
        self.client, self.filing = client, filing
        self._docs = None

    def docs(self):
        if self._docs is None:
            found = sorted((d for d in sec.list_documents(self.client, self.filing) if d["kind"] == "EX99"),
                           key=lambda d: d["name"])
            self._docs = [(d["name"], sec.html_to_text(self.client.get_text(d["url"]))) for d in found]
        return self._docs

    def for_period(self, end, near=None):
        """그 분기 끝 날짜와 매출 표가 있는 첨부 (파일이름, 본문)."""
        wanted = ft.long_date(end)
        for name, text in self.docs():
            if wanted in text or ft.quarter_end_in_release(text) == end:
                if ft.release_revenue(text, near):
                    return name, text
        return None


def _doc_id(filing, name):
    return "sec:%s:%s" % (filing.accession, name)


def _put(row, sources, field, value, method, tag, doc_id, quote=None, confidence=1.0):
    row[field] = value
    sources[field] = {"method": method, "tag": tag, "doc_id": doc_id, "quote": quote,
                      "confidence": round(confidence, 2)}


def _put_text(row, sources, field, got, doc_id):
    if got:
        _put(row, sources, field, got[0], "TEXT", None, doc_id, got[1], got[2])


def _read_text(text, end):
    """본문에서 찾을 수 있는 잔고 관련 값들."""
    out = {
        "rpo": ft.rpo_amount(text, end),
        "rpo_excludes_short_term": ft.rpo_excludes_short_term(text),
        "backlog": ft.backlog_amount(text, end),
        "backlog_12m_pct": ft.backlog_12m_pct(text, end),
        "backlog_definition": ft.backlog_definition(text),
        "rpo_12m_pct": ft.rpo_12m_pct(text, end),
    }
    return {k: v for k, v in out.items() if v}


def _assign_pct(row, sources, got, doc_id):
    """12개월 비율이 backlog를 말한 문장이면, backlog가 RPO와 같을 때만 RPO 비율로도 인정한다."""
    pct = got.get("rpo_12m_pct")
    if not pct or "rpo_12m_pct" in row:
        return
    about_rpo = "performance obligation" in pct[1].lower() or "RPO" in pct[1]
    if about_rpo or (row.get("rpo") is not None and row.get("rpo") == row.get("backlog")):
        _put_text(row, sources, "rpo_12m_pct", pct, doc_id)


def _guidance(row, sources, text, doc_id, label, end, ytd, revenue):
    """전망. 분기 전망이 있으면 그것을, 연간만 있고 한 분기 남았으면 (연간 - 누적)을 쓴다."""
    fy, q = label
    next_fy, next_q = (fy, q + 1) if q < 4 else (fy + 1, 1)
    got = ft.next_quarter_guidance(text, next_q, next_fy, _shift_quarter(end, 1), revenue)
    basis, method = "QUARTER", "TEXT"
    if got:
        low, high = got[0]
    else:
        # 3분기 보고 때만 남은 분기가 정확히 하나다.
        got = ft.full_year_guidance(text, fy, ytd, revenue) if q == 3 else None
        if not got or ytd is None or got[0][0] <= ytd:
            return
        low, high = got[0][0] - ytd, got[0][1] - ytd
        basis, method = "FULL_YEAR_REMAINDER", "DERIVED"
    _, quote, conf = got
    row["guidance_quarter"] = _name((next_fy, next_q))
    row["guidance_basis"] = basis
    for field, value in (("guidance_low", low), ("guidance_mid", (low + high) // 2),
                         ("guidance_high", high)):
        _put(row, sources, field, value, method, None, doc_id, quote, conf)


def _finish(row, sources, filing):
    if row.get("backlog") is not None and row.get("rpo") is not None:
        row["backlog_equals_rpo"] = int(row["backlog"] == row["rpo"])
    # 본문 인용이 붙은 값(계산에 쓴 경우 포함)이 하나라도 있으면 사람이 확인한다.
    needs_review = any(s["method"] == "TEXT" or s["quote"] for s in sources.values())
    row["field_sources"] = json.dumps(sources, ensure_ascii=False, sort_keys=True)
    row["filing_or_pub_date"] = filing.accepted
    row["recorded_at"] = None
    row["review_status"] = "PENDING_REVIEW" if needs_review or not sources else "AUTO_XBRL"
    return row


def _empty(ticker, label, version):
    row = {"ticker": ticker, "fiscal_quarter": _name(label), "version": version}
    row.update(dict.fromkeys(VALUE_FIELDS))
    return row


def _clean(row):
    """_assign_pct가 'row에 있음'으로 판단할 수 있도록 빈 칸을 잠시 뺀다."""
    return {k: v for k, v in row.items() if v is not None}


def _release_row(ticker, label, release, found, end, facts, near):
    """1판: 보도자료에 적힌 것만."""
    name, text = found
    filing = release.filing
    doc_id = _doc_id(filing, name)
    values, sources = {}, {}
    revenue = ft.release_revenue(text, near)
    _put_text(values, sources, "revenue", revenue, doc_id)
    got = _read_text(text, end)
    for field in TEXT_FIELDS:
        if field != "rpo_12m_pct":
            _put_text(values, sources, field, got.get(field), doc_id)
    _assign_pct(values, sources, got, doc_id)
    ytd = _ytd(facts, label, end, filing.filed, revenue[0] if revenue else None)
    _guidance(values, sources, text, doc_id, label, end, ytd, revenue and revenue[0])
    row = _empty(ticker, label, 1)
    row.update(values)
    return _finish(row, sources, filing)


def _ytd(facts, label, end, known_by, this_quarter):
    """올해 첫 분기부터 이번 분기까지의 매출 합."""
    if this_quarter is None or label[1] != 3:
        return None
    total, cursor = this_quarter, end
    for _ in range(label[1] - 1):
        cursor = _shift_quarter(cursor, -1)
        got = xbrl.lookup(facts, "revenue", cursor, known_by)
        if not got:
            return None
        total += got["value"]
    return total


def _periodic_row(client, ticker, label, filing, end, facts, release, found, version):
    """10-Q/10-K 시점의 완성판."""
    known_by = filing.filed
    values, sources = {}, {}
    for field in ("revenue", "revenue_ltm", "rpo", "rpo_12m_pct", "backlog",
                  "deferred_rev_current", "deferred_rev_noncurrent"):
        got = xbrl.lookup(facts, field, end, known_by)
        if got:
            _put(values, sources, field, got["value"], "DERIVED" if got["derived"] else "XBRL",
                 got["tag"], "sec:%s:companyfacts" % got["accession"])

    texts = [(_doc_id(filing, filing.primary_doc), sec.html_to_text(client.get_text(filing.primary_url)))]
    if found:
        texts.append((_doc_id(release.filing, found[0]), found[1]))
    for doc_id, text in texts:  # 정기보고서를 먼저, 없는 값만 보도자료에서
        got = _read_text(text, end)
        for field in TEXT_FIELDS:
            if field != "rpo_12m_pct" and field not in values:
                candidate = got.get(field)
                # 천/백만 단위를 잘못 읽은 값은 버린다
                if field == "backlog" and candidate and values.get("rpo"):
                    if not 0.01 < candidate[0] / values["rpo"] < 100:
                        continue
                _put_text(values, sources, field, candidate, doc_id)
        _assign_pct(values, sources, got, doc_id)
    if found:
        ytd = None
        if label[1] == 3 and values.get("revenue") is not None:
            ytd = _ytd(facts, label, end, known_by, values["revenue"])
        _guidance(values, sources, found[1], _doc_id(release.filing, found[0]), label, end, ytd, values.get("revenue"))
    row = _empty(ticker, label, version)
    row.update(values)
    return _finish(row, sources, filing)


def _last_revenue(facts, end, known_by):
    """직전 분기 매출. 발표문의 숫자 단위를 가리는 데 쓴다."""
    got = xbrl.lookup(facts, "revenue", _shift_quarter(end, -1), known_by)
    return got["value"] if got else None


def build_baselines(client, ticker, cik, quarters=8):
    """(회계분기 달력 행들, 기준점 행들). 오래된 분기부터."""
    since = (date.today() - timedelta(days=92 * quarters + 500)).isoformat()
    filings = sec.list_filings(client, ticker, cik, since, {"10-Q", "10-K", "8-K"})

    periodic = {}
    for f in sorted(filings, key=lambda f: f.accepted):
        if f.form in ("10-Q", "10-K") and f.report_date:
            periodic.setdefault(f.report_date, f)
    if not periodic:
        return [], []
    facts = xbrl.fetch_facts(client, cik)
    releases = [_Release(client, f) for f in filings  # 최신순
                if f.form == "8-K" and ("2.02" in f.items or tuple(f.items) == ("9.01",))]  # SEC 목록에 2.02가 빠진 실적 발표도 있다
    label = _labeler(facts, list(periodic.values()))
    ends = sorted(periodic)

    # 10-Q가 아직 없는 분기의 실적 발표
    pending_end = None
    latest = periodic[ends[-1]]
    for release in releases:
        if release.filing.accepted <= latest.accepted:
            break
        for _, text in release.docs():
            end = ft.quarter_end_in_release(text)
            if end and _offset(end, ends[-1]) == 1 and release.for_period(end, _last_revenue(facts, end, release.filing.filed)):
                pending_end = end
    all_ends = ends + ([pending_end] if pending_end else [])
    chosen = all_ends[-quarters:]

    rows = []
    for end in chosen:
        filing = periodic.get(end)
        release = found = None
        for candidate in releases:
            f = candidate.filing
            if f.filed <= end or (filing and f.accepted >= filing.accepted):
                continue
            if f.filed > _day(end, 120):
                continue
            near = _last_revenue(facts, end, f.filed)
            found = candidate.for_period(end, near)
            if found:
                release = candidate
                break
        if found:
            rows.append(_release_row(ticker, label(end), release, found, end, facts, near))
        if filing:
            rows.append(_periodic_row(client, ticker, label(end), filing, end, facts, release, found,
                                      2 if found else 1))

    days = []
    for end in chosen:
        i = all_ends.index(end)
        if i:
            days.append((end, _day(all_ends[i - 1], 1), 0))
        else:
            days.append((end, _day(_shift_quarter(end, -1), 1), 1))
    nxt = _shift_quarter(chosen[-1], 1)
    days.append((nxt, _day(chosen[-1], 1), 1))
    cal = [{"ticker": ticker, "fiscal_quarter": _name(label(end)), "period_start": start,
            "period_end": end, "is_estimated": est} for end, start, est in days]
    return cal, rows
