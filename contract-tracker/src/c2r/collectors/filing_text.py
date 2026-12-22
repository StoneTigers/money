"""XBRL에 없는 값을 공시 본문에서 정규식으로 찾는 보조 수단.

모든 함수는 (값, 원문 인용, 확신도 0~1) 또는 None을 돌려준다.
인용은 받은 글의 일부를 그대로 잘라낸 것이다. 애매하면 추측하지 않고 None.
"""
import re
from datetime import date

_NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_UNIT = r"(?:\s?(thousand|million|billion|[MB](?![A-Za-z])))?"
MONEY = r"\$\s?" + _NUM + _UNIT
_SCALE = {"thousand": 10**3, "million": 10**6, "billion": 10**9, "m": 10**6, "b": 10**9}
_MONTHS = ("January February March April May June July August September October "
           "November December").split()
_DATE = r"(?:%s)\s+\d{1,2},\s+\d{4}" % "|".join(_MONTHS)
_ORDINAL = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_QUARTER = r"(?:(first|second|third|fourth)[- ]quarter(?:\s+of)?(?:\s+fiscal)?(?:\s+year)?(?:\s+(20\d\d))?|\bQ([1-4])\s+(?:FY\s?)?(20\d\d))"


def long_date(iso):
    d = date.fromisoformat(iso)
    return "%s %d, %d" % (_MONTHS[d.month - 1], d.day, d.year)


def _sentences(text):
    """(시작 위치, 문장). 줄바꿈과 마침표 뒤에서 나눈다."""
    for line in re.finditer(r"[^\n]+", text):
        pos = 0
        s = line.group()
        for cut in re.finditer(r"(?<=[.!?])\s+(?=[A-Z“\"•])", s):
            if re.search(r"\b(?:Inc|Corp|Co|Ltd|No|U\.S)\.$", s[:cut.start()]):
                continue
            yield line.start() + pos, s[pos:cut.start()]
            pos = cut.end()
        yield line.start() + pos, s[pos:]


def _default_scale(text):
    """표의 '(in thousands)' 같은 단위 선언. 둘 다 있거나 없으면 None."""
    found = {w.lower() for w in re.findall(r"\(?(?:unaudited;\s*)?\bin (thousands|millions)\b", text, re.I)}
    return _SCALE[found.pop()[:-1]] if len(found) == 1 else None


def _amount(number, unit, scale):
    """(정수 USD, 반올림 단위). 단위를 알 수 없으면 None."""
    digits = number.replace(",", "")
    if unit:
        mult = _SCALE[unit.lower()]
    elif scale and "," in number:
        mult = scale
    else:
        return None
    decimals = len(digits.split(".")[1]) if "." in digits else 0
    return int(round(float(digits) * mult)), mult / 10**decimals


def _wrong_date(sentence, period_end):
    """'as of 날짜'가 있는데 원하는 분기 끝 날짜가 하나도 없으면 True."""
    if not period_end:
        return False
    dates = [re.sub(r"\s+", " ", d) for d in re.findall(r"as of\s+(%s)" % _DATE, sentence, re.I)]
    return bool(dates) and long_date(period_end) not in dates


def _pick(cands):
    """후보 (값, 반올림 단위, 인용, 확신도) 중 가장 정밀한 것. 서로 어긋나면 None."""
    if not cands:
        return None
    best = min(cands, key=lambda c: c[1])
    for c in cands:
        if abs(c[0] - best[0]) > max(c[1], best[1]) / 2:
            return None
    return best[0], best[2], best[3]


def _pct(text, period_end, subject):
    pattern = (r"(\d{1,3}(?:\.\d+)?)\s*%[^%.;]{0,160}?\b(?:within|over|during|in)\s+(?:the\s+)?"
               r"(?:(?:next|following|initial|succeeding|coming)\s+)?(?:(?:12|twelve)[- ]months|one year)\b")
    cands = []
    for _, s in _sentences(text):
        if not re.search(subject, s, re.I) or _wrong_date(s, period_end):
            continue
        for m in re.finditer(pattern, s, re.I):
            value = float(m.group(1)) / 100
            if 0 <= value <= 1:
                cands.append((value, 0.001, s, 0.9))
    return _pick(cands)


def rpo_12m_pct(text, period_end=None):
    """12개월 안에 매출이 될 비율(0~1). 수행의무나 수주잔고를 말하는 문장만 본다."""
    return _pct(text, period_end, r"performance obligation|\bRPOs?\b|backlog")


def backlog_12m_pct(text, period_end=None):
    return _pct(text, period_end, r"backlog")


def rpo_amount(text, period_end=None):
    """RPO(아직 이행하지 않은 계약 금액)."""
    name = r"(?:\bRPOs?\b|remaining performance obligations?)"
    patterns = [
        MONEY + r"\s+of\s+(?:unsatisfied\s+)?" + name,
        MONEY + r"\s+of\s+revenue\s+(?:is\s+)?(?:expected\s+)?to\s+be\s+recognized\s+from\s+(?:the\s+)?" + name,
        name + r"(?:\s+\([^)]{0,20}\))?\s+(?:of|was|were|totaled|totaling)\s+(?:approximately\s+)?" + MONEY,
        name + r"\s+(?:grow|grew|increased?)s?\s[^$.]{0,50}?\bto\s+" + MONEY,
    ]
    scale = _default_scale(text)
    cands = []
    for _, s in _sentences(text):
        if _wrong_date(s, period_end):
            continue
        for pattern in patterns:
            for m in re.finditer(pattern, s, re.I):
                if re.search(r"(?:compared (?:to|with)|up from|from)\s+$", s[:m.start()], re.I):
                    continue
                got = _amount(m.group(1), m.group(2), scale)
                if got:
                    cands.append((got[0], got[1], s, 0.85))
    return _pick(cands)


def backlog_amount(text, period_end=None):
    """회사가 말하는 backlog(수주잔고) 금액. 'nearly', 'more than' 같은 어림 표현은 버린다."""
    pattern = (r"backlog\d?(?:\s+\d{1,3}%)?[^$.\d]{0,40}?\b(totaled|was|of|totals|is|stood at|reached|to)\s+"
               r"(approximately\s+|about\s+)?" + MONEY)
    scale = _default_scale(text)
    cands, totals = [], []
    for _, s in _sentences(text):
        if _wrong_date(s, period_end) or re.search(r"intangible|useful li(?:fe|ves)|fair value", s, re.I):
            continue
        for m in re.finditer(pattern, s, re.I):
            # 사업부 일부의 잔고는 회사 전체 값이 아니다
            if re.search(r"(?:launch|systems|segment)\s+$", s[:m.start()], re.I):
                continue
            # 'backlog includes RPO of $X'의 X는 backlog 금액이 아니다
            if re.search(r"includ|\bRPO|performance obligation", m.group()[:m.start(1) - m.start()], re.I):
                continue
            got = _amount(m.group(3), m.group(4), scale)
            if not got:
                continue
            conf = 0.9 if got[1] <= 10**5 else (0.7 if got[0] / got[1] >= 100 else 0.5)
            cand = (got[0], got[1], s, conf - (0.1 if m.group(2) else 0))
            cands.append(cand)
            if m.group(1).lower() == "totaled":
                totals.append(cand)
    return _pick(totals or cands)


def backlog_definition(text):
    """회사가 backlog를 어떻게 정의했는지 쓴 문장."""
    for _, s in _sentences(text):
        if re.search(r"backlog\d?\s+(?:represents|includes|consists|is defined|refers to)\b", s, re.I):
            return s, s, 0.9
    return None


def rpo_excludes_short_term(text):
    """1년 이하 계약을 RPO에서 뺐으면 1, 전부 넣었다고 밝혔으면 0, 언급이 없으면 None."""
    for _, s in _sentences(text):
        if re.search(r"all contracts, including those with expected durations? of (?:less than )?one year", s, re.I):
            return 0, s, 0.8
        if (re.search(r"performance obligation|backlog|\bRPO\b", s, re.I)
                and re.search(r"one year or less|less than one year", s, re.I)
                and re.search(r"original(?:ly)? expected (?:duration|length|term)|optional exemption", s, re.I)
                and re.search(r"\bnot\b|exclud|omit|exemption", s, re.I)):
            return 1, s, 0.8
    return None


_RANGE = (r"(?:between\s+|range\s+of\s+)?" + MONEY + r"\s*(?:and|to|-|\u2013|\u2014)\s*" + MONEY)


def _quarter_of(m):
    """분기 표현에서 (분기번호, 연도 또는 None)."""
    if m.group(1):
        return _ORDINAL[m.group(1).lower()], int(m.group(2)) if m.group(2) else None
    return int(m.group(3)), int(m.group(4))


def _guidance_ranges(text):
    """매출 전망 범위들. (분기 또는 None, 연도 또는 None, low, high, 인용)."""
    lines = [(m.start(), m.group()) for m in re.finditer(r"[^\n]+", text)]
    scale = _default_scale(text)
    for start, s in _sentences(text):
        for m in re.finditer(_RANGE, s, re.I):
            before, after = s[:m.start()], s[m.end():]
            words = list(re.finditer(r"revenues?", before, re.I))
            if not words:
                continue
            word = words[-1]
            if re.search(r"EBITDA|loss|margin|income|expense|bookings|capital|interest|compensation",
                         before[word.end():], re.I):
                continue
            if re.search(r"run[- ]rate|annualized", before[max(0, word.start() - 30):m.start()], re.I):
                continue
            if re.search(r"previous|prior|exceed|beat|outperform", before, re.I):
                continue
            unit_high = m.group(4)
            low = _amount(m.group(1), m.group(2) or unit_high, scale)
            high = _amount(m.group(3), unit_high, scale)
            if not low or not high or not 0 < low[0] <= high[0]:
                continue
            quote_start, quarter, year = start, None, None
            trailing = re.match(r"\W*(?:million\W+)?(?:for|in)\s+(?:the\s+)?" + _QUARTER, after, re.I)
            full = re.search(r"full[- ]year|fiscal\s+(?:year\s+)?20\d\d|\bFY\s?20\d\d", before, re.I)
            if trailing:
                quarter, year = _quarter_of(trailing)
            elif not full:
                hit = re.search(_QUARTER, before, re.I)
                if hit:
                    quarter, year = _quarter_of(hit)
                else:
                    # 제목이나 앞 줄에 분기가 적힌 목록 형태
                    index = max(i for i, (pos, _) in enumerate(lines) if pos <= start)
                    for pos, line in reversed(lines[max(0, index - 3):index]):
                        hit = re.search(_QUARTER, line, re.I)
                        if hit and re.search(r"guidance|outlook|expects", line, re.I):
                            quarter, year = _quarter_of(hit)
                            quote_start = pos
                            break
                    if quarter is None:
                        continue
            if year is None:
                stated = re.search(r"(?:full[- ]year|fiscal(?:\s+year)?|FY)\s?(20\d\d)", before, re.I)
                year = int(stated.group(1)) if stated else None
            yield quarter, year, low[0], high[0], text[quote_start:start + len(s)]


def _guidance(text, want, quarter, year):
    found = {}
    for q, y, low, high, quote in _guidance_ranges(text):
        if (q is None) != want or (quarter and q != quarter) or (year and y and y != year):
            continue
        found.setdefault((low, high), quote)
    if len(found) != 1:
        return None
    (value, quote), = found.items()
    return value, quote, 0.85


def next_quarter_guidance(text, quarter=None, year=None):
    """분기 매출 전망 ((low, high), 인용, 확신도). quarter/year를 주면 그 분기 것만."""
    return _guidance(text, False, quarter, year)


def full_year_guidance(text, year=None):
    """연간 매출 전망 ((low, high), 인용, 확신도)."""
    return _guidance(text, True, None, year)


def release_revenue(text):
    """보도자료 손익계산서의 첫 매출 행에서 첫 번째 열(이번 분기)."""
    scale_marks = [(m.start(), _SCALE[m.group(1).lower()[:-1]])
                   for m in re.finditer(r"\bin (thousands|millions)\b", text, re.I)]
    for m in re.finditer(r"^(?:Total )?(?:net )?[Rr]evenues? \| (?:\$ \| )?" + _NUM + r"(?= \||$)",
                         text, re.M):
        prior = [s for pos, s in scale_marks if pos < m.start()]
        if not prior or "," not in m.group(1):
            continue
        return int(round(float(m.group(1).replace(",", "")) * prior[-1])), m.group(), 0.85
    return None


def quarter_end_in_release(text):
    """'Three Months Ended 날짜' 표 머리에서 이번 분기 끝 날짜('YYYY-MM-DD')."""
    m = re.search(r"Three Months Ended\s+(%s)\s+(\d{1,2}),(?:\s*(\d{4}))?" % "|".join(_MONTHS), text, re.I)
    if not m:
        return None
    year = m.group(3)
    if not year:
        row = re.search(r"\b(20\d\d)\b", text[m.end():m.end() + 200])
        year = row.group(1) if row else None
    if not year:
        return None
    month = [x.lower() for x in _MONTHS].index(m.group(1).lower()) + 1
    return date(int(year), month, int(m.group(2))).isoformat()
