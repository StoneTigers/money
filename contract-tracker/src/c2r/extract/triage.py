"""LLM에 보내기 전에 규칙으로 거른다. 인수·증자·대출은 규칙만으로 기록해 토큰을 쓰지 않는다."""
import re

from .money import find_money

# 고객에게서 돈을 받는 계약으로 볼 만한 표현
CUSTOMER = re.compile(
    r"\b(awarded|contract award|purchase orders?|task orders?|delivery orders?|statement of work|IDIQ|indefinite[- ]delivery|"
    r"supply agreement|master (services?|supply|purchase) agreement|services agreement|subscription agreement with|offtake|launch (services )?(agreement|contract)s?|"
    r"(signed|secured|won|received|entered into|announc\w+|selected)\b[^.\n]{0,120}\b(contracts?|orders?|award|agreement|MOU|memorandum of understanding|letter of intent|LOI)|"
    r"contract\b[^.\n]{0,80}\b(total value|valued at|worth|value of)|(milestone|upfront) payments?|"
    r"terminat\w+\b[^.\n]{0,80}\b(contract|purchase|supply|services?) (agreement|order|with)?)", re.I)
# 납품·발사 일정이 밀렸다는 표현. 이미 맺은 계약의 매출 시점이 늦어진다
DELAY = re.compile(
    r"\b(delay(ed|s)?|postpone[ds]?|slip(ped|s)?|push(ed)? (back|out)|shift(ed)? (in)?to|impact to|no earlier than)\b[^.\n]{0,120}\b(launch|deliver(y|ies)|schedule|milestone|next year|20\d\d)|"
    r"\b(launch|deliver(y|ies)|schedule|milestone)\b[^.\n]{0,120}\b(delay(ed|s)?|postponed|slipped|pushed (back|out)|shift(ed)? (in)?to)\b|"
    r"\b(updat(ed|ing)|revis(ed|ing)) (our|the|its)?[^.\n]{0,40}\b(schedule|timeline)\b", re.I)
# 고객 계약이 아닌 표현. 문서에서 가장 먼저 나온 것을 그 공시의 주제로 본다
CAPITAL = [
    ("FINANCING", "ATM", re.compile(r"\b(equity distribution agreement|at[- ]the[- ]market|open market sale agreement|sales agreement with[^.]{0,80}as (sales )?agent)", re.I)),
    ("DEBT", "CONVERTIBLE", re.compile(r"\bconvertible (senior )?notes?\b", re.I)),
    ("FINANCING", "FOLLOW_ON", re.compile(r"\b(underwriting agreement|registered direct offering|public offering of)\b", re.I)),
    ("FINANCING", "PRIVATE_PLACEMENT", re.compile(r"\b(private placement|securities purchase agreement)\b", re.I)),
    ("M_AND_A", "ACQUISITION", re.compile(r"\b(merger agreement|agreement and plan of merger|(completed|closing of|consummat\w+)[^.]{0,60}acquisition|stock purchase agreement|exchange offer)\b", re.I)),
    ("DEBT", "DEBT", re.compile(r"\b(credit agreement|term loan|indenture|revolving credit|guarant(y|ee) agreement)\b", re.I)),
]
# 거의 모든 공시에 붙는 상투 문구. 여기 나온 '계약'은 단서로 치지 않는다
BOILER = re.compile(r"forward[- ]looking statement|private securities litigation|undertakes? no obligation|risk factors|incorporated (herein )?by reference|"
                    r"non-gaap|not be deemed|emerging growth company|pre-commencement|written communications pursuant", re.I)
RELEVANT_ITEMS = {"1.01", "1.02", "2.01", "2.02", "3.02", "7.01", "8.01"}


def paragraphs(text):
    return [p.strip() for p in text.split("\n") if len(p.strip()) > 25]


def is_lead(p):
    """LLM이 읽어 볼 만한 문단인가"""
    return bool((CUSTOMER.search(p) or DELAY.search(p)) and not BOILER.search(p) and not any(rx.search(p) for *_, rx in CAPITAL))


def _hits(text):
    return [p for p in paragraphs(text) if is_lead(p)]


def capital_event(text):
    """유상증자·인수·부채를 규칙으로 찾는다. 금액은 증자 한도처럼 표현이 정해진 것만 적는다."""
    for p in paragraphs(text):
        if len(p) < 80:  # 제목 줄은 근거 문장이 못 된다
            continue
        found = []
        for cls, kind, rx in CAPITAL:
            m = rx.search(p)
            if m and not BOILER.search(p[max(0, m.start() - 200):m.end()]):
                found.append((m.start(), cls, kind, rx))
        if found:
            _, cls, kind, rx = min(found, key=lambda x: x[0])
            best = next((s for s in re.split(r"(?<=[a-z)”\"]\.)\s+(?=[A-Z])", p) if rx.search(s)), p)[:600]
            money, ceiling = None, False
            offer = None
            if cls == "FINANCING":
                offer = re.search(r"aggregate (?:offering|gross sales|sales|purchase) price of (up to )?(?:approximately )?(\$\s?[\d,.]+(?:\s(?:million|billion))?)", text, re.I)
            if offer:
                money, ceiling = find_money(offer.group(2))[0], bool(offer.group(1))
            again = re.search(r"previously (disclosed|announced|reported)", best, re.I)
            return {"event_class": cls, "event_type": "RE_MENTION" if again else "NEW", "capital_kind": kind, "quote": best,
                    "amount_usd": money[1] if money else None, "amount_original": offer.group(0) if offer else None,
                    "amount_type": ("CEILING" if ceiling else "TCV") if money else "UNDISCLOSED",
                    "confidence": 0.8, "assumptions": [] if money else ["금액을 규칙으로 확정하지 못함"]}
    return None


def triage(form, items, text):
    """(결과, 이유). SEND_TO_LLM / RULE_ONLY / SKIPPED. 항목 번호가 아니라 내용으로 가른다."""
    if form.startswith("8-K") and not RELEVANT_ITEMS & set(items):
        return "SKIPPED", "계약과 관계없는 8-K 항목"
    hits = _hits(text)
    if hits:
        return "SEND_TO_LLM", f"계약·일정 문단 {len(hits)}개"
    if "2.02" not in items and capital_event(text):
        return "RULE_ONLY", "인수·증자·부채 문구만 있음"
    return "SKIPPED", "계약 관련 문구 없음"


def passages(text, max_chars):
    """계약 문단과 바로 앞뒤 문단만 잘라 보낸다. 넘치면 금액이 있는 문단을 먼저 남긴다."""
    ps = paragraphs(text)
    hit = [i for i, p in enumerate(ps) if is_lead(p)]
    order = sorted(hit, key=lambda i: (not find_money(ps[i]), i))
    keep, size = set(), 0
    for i in [0, *order, *(j for i in order for j in (i - 1, i + 1))]:
        if 0 <= i < len(ps) and i not in keep and size + len(ps[i]) + 1 <= max_chars:
            keep.add(i)
            size += len(ps[i]) + 1
    dropped = sum(i not in keep for i in hit)
    return "\n".join(ps[i] for i in sorted(keep)), dropped
