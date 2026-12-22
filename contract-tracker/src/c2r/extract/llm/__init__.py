"""설정과 키를 보고 쓸 LLM을 고른다. 키가 없으면 None(직접 입력 모드)."""
import os

from .anthropic import AnthropicLLM
from .base import BaseLLM, LLMError
from .gemini import GeminiLLM

PROVIDERS = {"anthropic": (AnthropicLLM, "ANTHROPIC_API_KEY"), "gemini": (GeminiLLM, "GEMINI_API_KEY")}


def make_llm(settings):
    name = settings["llm"]["provider"]
    if name == "manual":
        return None
    if name == "auto":  # 키가 있는 쪽을 쓴다. 둘 다 있으면 먼저 적힌 anthropic
        name = next((n for n, (_, env) in PROVIDERS.items() if os.environ.get(env, "").strip()), None)
        if name is None:
            return None
    if name not in PROVIDERS:
        raise ValueError(f"settings.yaml의 llm.provider가 잘못됨: {name}")
    cls, env = PROVIDERS[name]
    key = os.environ.get(env, "").strip()
    return cls(key, settings["llm"]["models"][name]) if key else None
