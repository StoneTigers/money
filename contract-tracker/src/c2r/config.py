"""설정 파일을 읽고 잘못된 값을 실행 전에 막는다."""
import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml


class ConfigError(Exception):
    pass


@dataclass
class Config:
    root: Path
    watchlist: list
    scoring: dict
    settings: dict

    @property
    def ledger_dir(self):
        return self.root / self.settings["storage"]["ledger_dir"]

    @property
    def sqlite_path(self):
        return self.root / self.settings["storage"]["sqlite_path"]

    def active(self, only=None):
        rows = [t for t in self.watchlist if t["active"]]
        if only:
            want = {x.upper() for x in only}
            unknown = want - {t["ticker"] for t in self.watchlist}
            if unknown:
                raise ConfigError(f"watchlist.yaml에 없는 종목: {', '.join(sorted(unknown))}")
            rows = [t for t in self.watchlist if t["ticker"] in want]
        return rows


def load_env(root: Path):
    """.env를 읽는다. 이미 있는 환경변수가 우선이다."""
    p = root / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def _yaml(p: Path):
    try:
        return yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"{p.name}을 읽지 못했습니다: {e}") from e


def _watchlist(raw):
    out, seen = [], set()
    for i, t in enumerate(raw.get("tickers") or [], 1):
        row = {"active": True, "filer_type": "DOMESTIC", "reporting_currency": "USD", "tags": [],
               "aliases": [], "ir_rss_url": None, **(raw.get("defaults") or {}), **t}
        tk = row.get("ticker")
        if not isinstance(tk, str):  # YAML은 따옴표 없는 ON, NO 같은 티커를 참/거짓으로 바꾼다
            raise ConfigError(f"watchlist {i}번째 줄: ticker를 따옴표로 감싸 주세요 ({tk!r})")
        row["ticker"] = tk = tk.upper()
        if not re.fullmatch(r"\d{10}", str(row.get("cik", ""))) or not isinstance(row["cik"], str):
            raise ConfigError(f"{tk}: cik는 따옴표로 감싼 10자리 숫자여야 합니다")
        if not row.get("name"):
            raise ConfigError(f"{tk}: name이 비어 있습니다")
        if tk in seen:
            raise ConfigError(f"{tk}가 두 번 들어 있습니다")
        seen.add(tk)
        row["config_hash"] = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        out.append(row)
    if not out:
        raise ConfigError("watchlist.yaml에 종목이 없습니다")
    return out


def _check_scoring(s):
    for tier in (1, 2, 3):
        for sc in ("bear", "base", "bull"):
            v = s["tiers"][tier][sc]
            lo, hi = v["range"]
            if not (0 <= lo <= v["value"] <= hi <= 1):
                raise ConfigError(f"scoring.yaml Tier {tier} {sc}: 값이 range 밖입니다")
        b = [s["tiers"][tier][x]["value"] for x in ("bear", "base", "bull")]
        if b != sorted(b):
            raise ConfigError(f"scoring.yaml Tier {tier}: Bear ≤ Base ≤ Bull 순서여야 합니다")
    if abs(sum(s["dedupe"]["weights"].values()) - 1) > 1e-9:
        raise ConfigError("scoring.yaml dedupe.weights의 합은 1이어야 합니다")


def load_config(root) -> Config:
    root = Path(root)
    load_env(root)
    c = root / "config"
    try:
        cfg = Config(root, _watchlist(_yaml(c / "watchlist.yaml")), _yaml(c / "scoring.yaml"), _yaml(c / "settings.yaml"))
        _check_scoring(cfg.scoring)
        rps = cfg.settings["sec"]["max_requests_per_second"]
    except (KeyError, TypeError) as e:
        raise ConfigError(f"설정에 빠진 항목이 있습니다: {e}") from e
    if not 0 < rps <= 5:
        raise ConfigError("sec.max_requests_per_second는 0보다 크고 5 이하여야 합니다")
    return cfg


def sec_user_agent() -> str:
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if "@" not in ua:
        raise ConfigError("SEC_USER_AGENT가 비어 있거나 이메일이 없습니다. .env에 '이름 이메일' 형식으로 적어 주세요. SEC가 요구하는 연락처입니다.")
    return ua
