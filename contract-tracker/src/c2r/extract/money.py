"""영어 원문의 금액 표기를 달러 정수로 바꾼다. LLM이 단위를 틀렸는지 확인하는 데도 쓴다."""
import re
from decimal import Decimal

UNIT = {"thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12, "k": 10**3, "m": 10**6, "mm": 10**6, "b": 10**9, "bn": 10**9}
MONEY = re.compile(r"(?:US\s?)?\$\s?(\d[\d,]*(?:\.\d+)?)[\s-]*((?:thousand|million|billion|trillion|mm|bn|[kmb])(?![a-z]))?", re.I)  # '$397 million1'처럼 각주 번호가 붙기도 한다


def find_money(text):
    """[(원문 표기, 달러)]"""
    out = []
    for m in MONEY.finditer(text or ""):
        n = Decimal(m.group(1).replace(",", ""))
        out.append((m.group(0).strip(), int(n * UNIT.get((m.group(2) or "").lower(), 1))))
    return out
