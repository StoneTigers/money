"""알림 보내기. 기본은 화면에 찍기만 하고, NOTIFY_ENABLED=true일 때만 텔레그램으로 보낸다."""
import json
import os
import time
import urllib.error
import urllib.request

LIMIT = 4000        # 텔레그램은 한 글에 4,096자까지


class NotifyError(Exception):
    pass


class Console:
    def send(self, text):
        print(f"--- 알림 (보내기 꺼짐, 화면에만 표시)\n{text}\n---", flush=True)


class Telegram:
    def __init__(self, token, chat_id, tries=3, wait=3.0):
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"      # 비밀값이 들어 있으니 어디에도 찍지 않는다
        self._chat, self.tries, self.wait = chat_id, tries, wait

    def send(self, text):
        while text:
            cut = len(text) if len(text) <= LIMIT else text.rfind("\n", 1, LIMIT)
            cut = cut if cut > 0 else LIMIT
            self._post(text[:cut])
            text = text[cut:].lstrip("\n")

    def _post(self, text):
        body = json.dumps({"chat_id": self._chat, "text": text, "link_preview_options": {"is_disabled": True}}).encode()
        for left in range(self.tries - 1, -1, -1):
            req = urllib.request.Request(self._url, body, {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    r.read()
                return
            except urllib.error.HTTPError as e:
                if left and (e.code == 429 or e.code >= 500):
                    time.sleep(self.wait)
                    continue
                hint = {401: "봇 토큰이 맞는지", 404: "봇 토큰이 맞는지", 400: "대화방 번호가 맞는지",
                        403: "봇에게 먼저 말을 걸었는지"}.get(e.code, "텔레그램이 되는지")
                raise NotifyError(f"텔레그램으로 보내지 못했습니다(오류 {e.code}). {hint} 확인해 주세요") from None
            except OSError as e:        # 이미 전달됐을 수도 있어 바로 다시 보내지 않는다
                raise NotifyError(f"텔레그램에 연결하지 못했습니다({type(e).__name__})") from None


def from_env(env=os.environ):
    if env.get("NOTIFY_ENABLED", "").strip().lower() != "true":
        return Console()
    channel = env.get("NOTIFY_CHANNEL", "").strip() or "telegram"
    if channel != "telegram":
        raise NotifyError(f"모르는 알림 방법입니다: {channel}")
    token, chat = (env.get(k, "").strip() for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"))
    if not token or not chat:
        raise NotifyError("알림을 켰지만 TELEGRAM_BOT_TOKEN이나 TELEGRAM_CHAT_ID가 비어 있습니다")
    return Telegram(token, chat)
