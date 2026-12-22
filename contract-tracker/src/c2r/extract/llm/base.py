"""LLM 연결의 공통 모양. 새 회사 모델을 붙일 때는 complete_json만 만들면 된다."""
import json
import time
import urllib.error
import urllib.request


class LLMError(Exception):
    """답을 쓸 수 없음. 이 문서는 기록하지 않고 다음 실행 때 다시 시도한다."""


class BaseLLM:
    name = "base"

    def __init__(self, api_key, models):
        self.api_key, self.models = api_key, models

    def complete_json(self, prompt, schema, model):
        raise NotImplementedError


def post_json(url, headers, body, tries=3):
    """실패해도 키가 오류 문구에 섞이지 않게, 주소와 헤더는 출력하지 않는다."""
    data = json.dumps(body).encode()
    for n in range(tries):
        req = urllib.request.Request(url, data=data, headers={"content-type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            if (e.code != 429 and e.code < 500) or n == tries - 1:
                raise LLMError(f"HTTP {e.code}: {detail}") from None
            wait = e.headers.get("retry-after", "")
            time.sleep(min(60, float(wait)) if wait.replace(".", "", 1).isdigit() else 2 ** (n + 1))
        except (OSError, ValueError) as e:
            if n == tries - 1:
                raise LLMError(f"연결 실패: {type(e).__name__}") from None
            time.sleep(2 ** (n + 1))


def parse(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        raise LLMError("답이 JSON이 아님") from None
