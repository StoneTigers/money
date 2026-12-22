"""Claude 연결. 새 라이브러리를 들이지 않으려고 HTTP로 직접 부른다."""
import os

from .base import BaseLLM, LLMError, parse, post_json


class AnthropicLLM(BaseLLM):
    name = "anthropic"

    def complete_json(self, prompt, schema, model):
        base = os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com"
        r = post_json(base.rstrip("/") + "/v1/messages",
                      {"x-api-key": self.api_key, "anthropic-version": "2026-10-21"},
                      {"model": model, "max_tokens": 16000, "messages": [{"role": "user", "content": prompt}],
                       "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}}})
        # 정상 종료가 아니면(거절, 길이 초과, 형식 실패) 답이 잘렸을 수 있어 쓰지 않는다
        if r.get("stop_reason") != "end_turn":
            raise LLMError(f"답이 끝까지 오지 않음: {r.get('stop_reason')}")
        return parse("".join(b.get("text", "") for b in r["content"] if b.get("type") == "text"))
