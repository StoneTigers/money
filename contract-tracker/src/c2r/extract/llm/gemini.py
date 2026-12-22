"""Gemini 연결."""
from .base import BaseLLM, LLMError, parse, post_json


class GeminiLLM(BaseLLM):
    name = "gemini"

    def complete_json(self, prompt, schema, model):
        r = post_json(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                      {"x-goog-api-key": self.api_key},
                      {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                       "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema}})
        cand = (r.get("candidates") or [{}])[0]
        if cand.get("finishReason") != "STOP":
            raise LLMError(f"답이 끝까지 오지 않음: {cand.get('finishReason') or r.get('promptFeedback')}")
        return parse("".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought")))
