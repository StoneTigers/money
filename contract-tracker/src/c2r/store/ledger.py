"""원본 기록(ledger). 종목별 jsonl 파일에 덧붙이기만 한다. SQLite는 이 기록으로 다시 만든다."""
import json
import os
from pathlib import Path

# 종류별로 '같은 기록'을 판단하는 키
KEYS = {
    "documents": ("doc_id",),
    "events": ("event_key",),
    "calendar": ("fiscal_quarter", "period_start", "period_end", "is_estimated"),
    "baselines": ("fiscal_quarter", "version"),
    "reviews": ("review_id",),
    "forecasts": ("forecast_key",),
}


class LedgerError(Exception):
    pass


class Ledger:
    def __init__(self, root):
        self.root = Path(root)

    def path(self, ticker, kind):
        if kind not in KEYS:
            raise LedgerError(f"알 수 없는 기록 종류: {kind}")
        return self.root / ticker / f"{kind}.jsonl"

    def read(self, ticker, kind):
        p = self.path(ticker, kind)
        if not p.exists():
            return []
        rows = []
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError as e:
                raise LedgerError(f"{p}:{n} 줄이 깨졌습니다. git으로 되돌려 주세요") from e
        return rows

    def append(self, ticker, kind, rows):
        """이미 있는 기록은 건너뛰고 새로 쓴 기록만 돌려준다."""
        keyf = lambda r: tuple(r.get(k) for k in KEYS[kind])
        seen = {keyf(r) for r in self.read(ticker, kind)}
        new = []
        for r in rows:
            if keyf(r) not in seen:
                seen.add(keyf(r))
                new.append(r)
        if new:
            p = self.path(ticker, kind)
            p.parent.mkdir(parents=True, exist_ok=True)
            data = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in new)
            with open(p, "a", encoding="utf-8", newline="\n") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        return new

    def tickers(self):
        return sorted(p.name for p in self.root.iterdir() if p.is_dir()) if self.root.exists() else []
