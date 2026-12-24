"""새로 딴 큰 계약 소식을 공시와 보도자료 문장에서 찾는다. 인터넷도 AI도 쓰지 않는다.

문장에 금액과 계약 표현이 함께 있을 때만 잡는다. 금액을 밝히지 않은 계약과 공시하지 않은 계약은 잡지 못한다.
"""
import re

UNIT = {"b": 1e9, "m": 1e6}
AMOUNT = r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?-?(billion|million|[BM])\b"
WON = r"(?:award(?:s|ed)|receiv(?:es|ed)|wins?|won|secur(?:es|ed)|sign(?:s|ed)|announc(?:es|ed)|entered into)"
NOT_SALES = re.compile(r"facilit(?:y|ies)|\bloans?\b|\bnotes?\b|merger|acqui(?:re|si)|offering|credit|\bshares?\b|as of |total contracted|"
                       r"backlog|will pay|purchase price|warrants?\b|\brevenues? of|private placement|funding round|contracts? to date", re.I)
PATTERNS = [      # (모양, 돈 빌리기·인수 표현이 있으면 버리나, 누적 합계 표현이 있으면 버리나)
    # 새로 따낸 "$6 billion AI cloud agreement" (제목에 흔하다)
    (re.compile(WON + r"\b[^.$]{0,60}" + AMOUNT + r"\s+(?:(?!loan|credit|purchase|equity|note|debt)[\w&,/-]+\s+){0,7}(?:agreement|contract|award|order|lease)\b", re.I), False, True),
    # "approximately $5.4 billion in base-term contracted revenue"
    (re.compile(AMOUNT + r" (?:in|of) (?:[\w-]+ ){0,3}contracted revenue", re.I), True, True),
    # "awarded a contract valued at up to $816 million"
    (re.compile(WON + r"\b[^$]{0,220}\b(?:agreement|contract|award|order|lease)\b[^$]{0,220}" + AMOUNT, re.I), True, True),
    # "OpenAI has committed to pay the Company up to approximately $6.5 billion"
    (re.compile(r"committed to pay (?:the Company|us)\b[^$]{0,60}" + AMOUNT, re.I), True, True),
    # "The total contract value ... is expected to be approximately $4.0 billion"
    (re.compile(r"(?:total|initial) (?:contract )?value\b[^$]{0,200}" + AMOUNT, re.I), True, False),
    # "prime contractor for the $515 million firm-fixed price agreement"
    (re.compile(r"prime contractor for (?:the|a) " + AMOUNT, re.I), True, True),
    # "anticipates generating approximately $7 billion in total revenue from the leases"
    (re.compile(r"generat\w+ [^$]{0,40}" + AMOUNT + r" in (?:total )?revenue from the (?:leases?|contracts?|agreements?)", re.I), True, True),
]
RUNNING_TOTAL = re.compile(r"total|exceed|bring|more than doubl|cumulative|to date|over the past", re.I)
SUBSIDY = re.compile(r"incentives (?:award|agreement|program)|\bCHIPS\b|\bgrants?\b", re.I)     # 정부 보조금은 계약 매출이 아니다
SHARE_SALE = re.compile(r"underwriting agreement|equity distribution|sales agreement|at[- ]the[- ]market|issuance and sale (?:to the investors )?of shares", re.I)
BUY = re.compile(r"plan of merger|merger agreement|membership interest purchase|stock purchase agreement|agreement to acquire", re.I)
MIN_SHARE = 0.10        # 최근 매출 1년치의 10%보다 작은 계약은 알리지 않는다


def _value(m):
    return float(m[1].replace(",", "")) * UNIT[m[2][0].lower()]


def customer_deal(text, min_value):
    """(금액, 문장) 또는 None. 앞부분(제목과 첫 문단들)만 본다. 뒤쪽 회사 소개에는 옛 계약이 섞인다."""
    for s in re.split(r"(?<=[a-z)\d][.!?]) (?=[A-Z“])", text[:6000]):
        if SUBSIDY.search(s):
            continue
        for pattern, strict, no_total in PATTERNS:
            m = pattern.search(s)
            if not m or strict and NOT_SALES.search(s) or no_total and RUNNING_TOTAL.search(s[max(0, m.start(1) - 90):m.start(1)]):
                continue
            if (v := _value(m)) >= min_value:
                return v, s.strip()[-300:]
    return None


def agreement(text):
    """8-K 1.01의 계약 종류: 'share'(주식 판매 계약), 'buy'(인수·합병), 'other'."""
    starts = [m.start() for m in re.finditer(r"(?i)item\s*1\.01", text)]
    part = text[starts[0]:starts[0] + 1500] if starts else text[:4000]
    return "share" if SHARE_SALE.search(part) else "buy" if BUY.search(part) else "other"
