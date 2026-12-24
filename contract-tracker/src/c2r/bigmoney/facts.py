"""companyfacts에서 특정 날짜의 잔액, 분기 값, 최근 1년 값을 꺼낸다.

모르는 값은 None이다. 0은 회사가 0이라고 신고했을 때만 나온다.
현금흐름표는 연초부터 누적이므로 앞 분기 누적을 빼서 분기 값을 만든다.
"""
from dataclasses import dataclass
from datetime import date, timedelta

from ..collectors.xbrl import FIN_FORMS

OCF = ["NetCashProvidedByUsedInOperatingActivities",
       "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"]


def day(s):
    return date.fromisoformat(s)


def days(start, end):
    return (day(end) - day(start)).days


@dataclass(frozen=True)
class Value:
    value: int
    tags: tuple
    end: str
    start: str | None = None
    accession: str | None = None
    filed: str = ""
    derived: bool = False


@dataclass(frozen=True)
class Quarter:
    start: str
    end: str
    fy_start: str
    prev_end: str | None      # 같은 회계연도의 앞 분기 말. 1분기면 None
    number: int
    fiscal_year: int

    @property
    def label(self):
        return f"FY{self.fiscal_year} Q{self.number}"


def _zeros(v):
    s = str(abs(int(v)))
    return len(s) - len(s.rstrip("0"))


def _pick(entries):
    """가장 최근 서류의 값. 같은 서류 안에서 값이 1% 넘게 다르면 모호하므로 None."""
    last = max(entries, key=lambda e: (e["filed"], e.get("accn", "")))
    same = [e for e in entries if e.get("accn") == last.get("accn")]
    vals = [e["val"] for e in same]
    if max(vals) - min(vals) > 0.01 * max(abs(v) for v in vals):
        return None
    return min(same, key=lambda e: _zeros(e["val"]))   # 본문의 반올림 값보다 표의 자세한 값


class Facts:
    def __init__(self, raw):
        self._instant, self._flow = {}, {}
        for tag, body in ((raw.get("facts") or {}).get("us-gaap") or {}).items():
            groups = {}
            for unit in ("USD", "pure"):
                for e in (body.get("units") or {}).get(unit) or []:
                    if e.get("form") in FIN_FORMS and e.get("val") is not None and e.get("filed"):
                        groups.setdefault((e.get("start"), e["end"]), []).append(e)
            for (start, end), es in groups.items():
                hit = _pick(es)
                if hit is None:
                    continue
                if start is None:
                    self._instant.setdefault(tag, {})[end] = hit
                else:
                    self._flow.setdefault(tag, {})[(start, end)] = hit
        self.quarters = self._calendar()

    def tags(self):
        return set(self._instant) | set(self._flow)

    # 잔액
    def at(self, tag, end):
        e = self._instant.get(tag, {}).get(end)
        if e is None:
            return None
        return Value(e["val"], (tag,), end, None, e.get("accn"), e["filed"])

    def first_at(self, tags, end):
        return next((v for v in (self.at(t, end) for t in tags) if v), None)

    def last_instant(self, tags):
        """꼬리표가 끊겼을 때 보여 줄 마지막 값."""
        found = [self.at(t, max(self._instant[t])) for t in tags if self._instant.get(t)]
        return max(found, key=lambda v: v.end, default=None)

    def commitment(self, tag, end):
        """기간 꼬리표로 적힌 약정 잔액. 같은 날에 끝나는 가장 긴 기간의 값."""
        rows = [(k, e) for k, e in self._flow.get(tag, {}).items() if k[1] == end]
        if not rows:
            return None
        (start, _), e = min(rows, key=lambda r: r[0][0])
        return Value(e["val"], (tag,), end, start, e.get("accn"), e["filed"])

    # 달력
    def _calendar(self):
        """영업현금흐름의 누적 기간에서 회사의 분기 달력을 만든다."""
        spans = {k for t in OCF for k in self._flow.get(t, {})}
        ytd = {}
        for start, end in spans:
            n = days(start, end)
            if n <= 380 and (end not in ytd or start < ytd[end]):
                ytd[end] = start
        years = {}
        for end, start in ytd.items():
            years.setdefault(start, []).append(end)
        out = []
        for start, ends in years.items():
            fy = (day(start) + timedelta(days=357)).year   # 52/53주 회계연도도 같은 해로
            by_no = {}
            for end in sorted(ends):
                no = round(days(start, end) / 91.25)
                if 1 <= no <= 4 and abs(days(start, end) - no * 91.25) <= 12:
                    by_no[no] = end
            for no, end in by_no.items():
                prev = by_no.get(no - 1)
                if no > 1 and prev is None:
                    # 앞 분기 자료가 없으면 분기 값은 못 만들지만 달력에는 남긴다
                    out.append(Quarter(start, end, start, "", no, fy))
                    continue
                q_start = start if no == 1 else (day(prev) + timedelta(days=1)).isoformat()
                out.append(Quarter(q_start, end, start, prev, no, fy))
        return sorted(out, key=lambda q: q.end)

    def prior_year(self, q):
        """1년 전 같은 분기."""
        return next((p for p in self.quarters if p.number == q.number and p.fiscal_year == q.fiscal_year - 1), None)

    # 흐름
    def _raw(self, tag, start, end):
        e = self._flow.get(tag, {}).get((start, end))
        return e and Value(e["val"], (tag,), end, start, e.get("accn"), e["filed"])

    def span(self, rule, start, end):
        """한 기간의 항목 값. rule은 FlowRule."""
        first = next((v for v in (self._raw(t, start, end) for t in rule.first) if v), None)
        parts = [v for v in (self._raw(t, start, end) for t in rule.parts) if v]
        if first is None and not parts:
            return None
        if first is not None:
            total = sum(v.value for v in parts)
            # 세부 합이 더 크면 first는 전체가 아니라 한 줄일 뿐이다. 아니면 이미 들어 있다고 보고 안 더한다
            if total <= first.value:
                return first
            parts = [first] + parts
        if len(parts) == 1:
            return parts[0]
        newest = max(parts, key=lambda v: v.filed)
        nonzero = tuple(sorted(v.tags[0] for v in parts if v.value)) or parts[0].tags
        return Value(sum(v.value for v in parts), nonzero, end, start, newest.accession, newest.filed, True)

    def minus(self, longer, shorter, start, one_way=False):
        """누적끼리 빼기. 앞 누적에 있던 꼬리표가 뒤 누적에서 사라졌으면 비교할 수 없다.

        one_way(음수가 될 수 없는 항목)가 뚜렷한 음수로 나오면 줄의 뜻이 바뀐 것이라 버린다.
        """
        if longer is None or shorter is None:
            return None
        if shorter.value and not set(shorter.tags) <= set(longer.tags):
            return None
        if one_way and longer.value - shorter.value < -0.02 * abs(longer.value):
            return None
        return Value(longer.value - shorter.value, longer.tags, longer.end, start,
                     longer.accession, longer.filed, True)

    def quarter(self, rule, q):
        if q.number == 1:
            return self.span(rule, q.fy_start, q.end)
        if q.prev_end:
            got = self.minus(self.span(rule, q.fy_start, q.end), self.span(rule, q.fy_start, q.prev_end), q.start,
                             rule.one_way)
            if got:
                return got
            return self.span(rule, q.start, q.end)   # 3개월 값을 직접 적은 회사
        return None

    def year(self, rule, q):
        """q까지 최근 1년 = 지난 회계연도 - 작년 같은 기간 누적 + 올해 누적."""
        cur = self.span(rule, q.fy_start, q.end)
        if cur is None or q.number == 4:
            return cur
        p = self.prior_year(q)
        full = p and next((x for x in self.quarters if x.fy_start == p.fy_start and x.number == 4), None)
        if not full:
            return None
        start = (day(p.end) + timedelta(days=1)).isoformat()
        rest = self.minus(self.span(rule, p.fy_start, full.end), self.span(rule, p.fy_start, p.end), start,
                          rule.one_way)
        if rest is None:
            return None
        return Value(rest.value + cur.value, tuple(sorted(set(rest.tags) | set(cur.tags))), q.end, start,
                     cur.accession, cur.filed, True)


@dataclass(frozen=True)
class FlowRule:
    first: tuple = ()     # 앞에서부터 처음 있는 것 하나
    parts: tuple = ()     # 서로 다른 줄이라 더하는 것
    one_way: bool = False # 음수가 될 수 없는 항목

    def without(self, tags):
        return FlowRule(tuple(t for t in self.first if t not in tags), tuple(t for t in self.parts if t not in tags),
                        self.one_way)
