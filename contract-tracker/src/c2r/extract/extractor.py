"""문서 1건 → 후보 사건들."""
import re
from pathlib import Path

from .llm.base import LLMError
from .money import find_money
from .triage import capital_event, is_lead, paragraphs, passages, triage
from .validate import RESPONSE_SCHEMA, check_event


class Extractor:
    def __init__(self, cfg, llm):
        self.s, self.llm, self.calls, self.fails = cfg.settings["llm"], llm, 0, 0
        raw = (Path(cfg.root) / self.s["prompt_file"]).read_text(encoding="utf-8")
        _, head, self.template = raw.split("---", 2)
        self.version = re.search(r"prompt_version:\s*(\S+)", head).group(1)

    @property
    def exhausted(self):
        """하루 한도에 닿았거나 LLM 서버가 연달아 2번 실패했으면 이번 실행에서는 그만 부른다."""
        return self.llm is not None and (self.calls >= self.s["daily_call_limit"] or self.fails >= 2)

    def _ask(self, prompt, source, published, level):
        model = self.llm.models[level]
        self.calls += 1
        try:
            raw = self.llm.complete_json(prompt, RESPONSE_SCHEMA, model)
        except LLMError:
            self.fails += 1
            raise
        self.fails = 0
        out = []
        for r in raw.get("events", []):
            e, bad = check_event(r, source, published)
            if e is None:  # 버리지 않고 사람이 보게 남긴다
                e = {"event_class": "OTHER", "event_type": "NEW", "quote": str(r.get("quote") or "(인용문 없음)"),
                     "assumptions": [f"[자동 검사] {b}" for b in bad], "confidence": 0.0, "amount_type": "UNDISCLOSED"}
            out.append({**e, "extractor": f"{model}@{self.version}"})
        return out

    def run(self, ticker, form, items, text, published, source_label):
        """(걸러낸 결과, 이유, 사건들)"""
        result, reason = triage(form, items, text)
        if result == "SKIPPED":
            return result, reason, []
        # 실적 발표문에는 예전 증자·인수가 줄줄이 나와 새 사건으로 치지 않는다
        cap = None if "2.02" in items else capital_event(text)
        events = [{**cap, "extractor": "rule:v1"}] if cap else []
        if result == "RULE_ONLY":
            return result, reason, events
        if self.llm is None:
            return "RULE_ONLY", reason + " (LLM 없이 규칙으로만 찾음)", events + [self._manual(text)]
        body, dropped = passages(text, self.s["max_input_chars"])
        if dropped:
            reason += f", 길이 제한으로 문단 {dropped}개 제외"
        # 원문이 </document>로 자료 구역을 빠져나가지 못하게 막는다
        body = re.sub(r"</?\s*document", "[document", body, flags=re.I)
        prompt = self.template
        for k, v in {"ticker": ticker, "published": published, "source": source_label, "text": body}.items():
            prompt = prompt.replace("{{%s}}" % k, v)
        got = self._ask(prompt, text, published, "extract")
        limit = self.s["escalate_below_confidence"]
        if any(e["confidence"] < limit and e["event_class"] == "CUSTOMER_CONTRACT" for e in got) and not self.exhausted:
            try:
                got = self._ask(prompt, text, published, "escalate") or got
            except LLMError:  # 두 번째 확인만 실패했으면 첫 답을 살린다
                got = [{**e, "assumptions": e["assumptions"] + ["[자동 검사] 상위 모델 재확인 실패"]} for e in got]
        # 인수·증자는 규칙이 이미 찾았으면 LLM 것을 버려 두 번 쌓이지 않게 한다
        got = [e for e in got if e["event_class"] in ("CUSTOMER_CONTRACT",) or (e["event_class"] in ("FINANCING", "M_AND_A", "DEBT") and not cap)]
        return result, reason, events + got

    @staticmethod
    def _manual(text):
        ps = [p for p in paragraphs(text) if is_lead(p)]
        best = next((p for p in ps if find_money(p)), ps[0])[:600]
        return {"event_class": "CUSTOMER_CONTRACT", "event_type": "NEW", "amount_type": "UNDISCLOSED", "quote": best,
                "assumptions": ["LLM 없이 규칙으로 찾음. 상대방·금액·Tier를 직접 채워야 함",
                                "문단에 나온 금액: " + (", ".join(m for m, _ in find_money(best)) or "없음")],
                "confidence": 0.3, "extractor": "rule:v1"}
