"""SEC 등 외부 서버에 예의 바르게 요청하는 HTTP 클라이언트.

rate limiter(초당 요청 수 제한), 디스크 캐시(받은 파일 저장), 재시도를 담당한다.
"""
import gzip
import hashlib
import http.client
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path

MAX_RPS_LIMIT = 5
_MAX_WAIT = 120.0

# 프로세스 전체가 함께 쓰는 제한기. 클라이언트를 여러 개 만들어도 합쳐서 제한한다.
_lock = threading.Lock()
_next_slot = 0.0


class HttpError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class NotFound(HttpError):
    pass


def _wait_turn(max_rps):
    """다음 요청 차례가 올 때까지 기다린다."""
    global _next_slot
    with _lock:
        now = time.monotonic()
        slot = max(now, _next_slot)
        _next_slot = slot + 1.0 / max_rps
    if slot > now:
        time.sleep(slot - now)


def _retry_after(value):
    """Retry-After 헤더(초 또는 날짜)를 초로 바꾼다."""
    if not value:
        return 0.0
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return 0.0


class HttpClient:
    def __init__(self, user_agent, max_rps=5, cache_dir=None, retries=4):
        if not user_agent or "@" not in user_agent:
            # 값 자체는 개인 연락처일 수 있어 오류 문구에 넣지 않는다.
            raise ValueError("user_agent에는 연락처 이메일(@ 포함)이 있어야 합니다")
        if not 0 < max_rps <= MAX_RPS_LIMIT:
            raise ValueError("max_rps는 0보다 크고 %d 이하여야 합니다" % MAX_RPS_LIMIT)
        self._user_agent = user_agent
        self.max_rps = max_rps
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.retries = retries

    def _cache_path(self, url):
        return self.cache_dir / hashlib.sha256(url.encode("utf-8")).hexdigest()

    def get(self, url, ttl=None):
        """ttl=None 영구 캐시, 0 캐시 읽지 않음, 그 외는 유효 시간(초)."""
        path = self._cache_path(url) if self.cache_dir else None
        if path is not None and ttl != 0:
            try:
                if ttl is None or time.time() - path.stat().st_mtime < ttl:
                    return path.read_bytes()
            except OSError:
                pass
        data = self._fetch(url)
        if path is not None:
            self._write(path, data)
        return data

    def _write(self, path, data):
        """임시 파일에 쓴 뒤 이름을 바꿔, 반쯤 쓴 캐시가 남지 않게 한다."""
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _fetch(self, url):
        last, status = "", None
        for attempt in range(self.retries + 1):
            _wait_turn(self.max_rps)
            req = urllib.request.Request(
                url, headers={"User-Agent": self._user_agent, "Accept-Encoding": "gzip"})
            wait = 0.0
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    raw = resp.read()
                    encoding = resp.headers.get("Content-Encoding")
                if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                return raw
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise NotFound("404: %s" % url, 404) from None
                if e.code != 429 and e.code < 500:
                    raise HttpError("HTTP %d: %s" % (e.code, url), e.code) from None
                last, status = "HTTP %d" % e.code, e.code
                wait = _retry_after(e.headers.get("Retry-After") if e.headers else None)
            except (OSError, EOFError, ValueError, http.client.HTTPException) as e:
                last, status = type(e).__name__, None
            if attempt < self.retries:
                time.sleep(min(_MAX_WAIT, max(wait, 2.0 * 2 ** attempt)))
        raise HttpError("요청 실패(%s): %s" % (last, url), status)

    def get_text(self, url, ttl=None):
        data = self.get(url, ttl)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("cp1252", "replace")

    def get_json(self, url, ttl=None):
        return json.loads(self.get(url, ttl).decode("utf-8"))
