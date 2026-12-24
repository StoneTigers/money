"""설정 읽기, SEC에서 받기, JSON 쓰기."""
import json
import re
from datetime import date, timedelta
from pathlib import Path

import yaml

from ..collectors.http import HttpError
from ..collectors.sec import ARCHIVES_URL, SUBMISSIONS_URL, SUBMISSIONS_TTL, list_filings
from ..collectors.xbrl import fetch_facts
from ..config import ConfigError
from ..timeutil import now_utc
from . import caution, dilution
from .compute import OFFERING_FORMS, SCHEMA_VERSION, STATED_KEYS, Company, NoData, deal_events
from .facts import Facts

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FORMS = ["10-Q", "10-K", "10-Q/A", "10-K/A", "10-KT", "8-K", "8-K/A", *sorted(OFFERING_FORMS), *sorted(dilution.SHELF_FORMS)]
STALE_AFTER = 200       # 최신 분기 말이 이보다 오래됐으면 경고
OVERRIDE_KEYS = {"debt_sum", "exclude_tags", "other_investing_is_capex", "notes", "operating_expenses_tag", "stated"}
DISCLAIMER = "정보 제공용이며 투자 권유가 아닙니다"


def load(root):
    p = Path(root) / "config" / "outflow.yaml"
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
        big, n = raw["big_pct_of_assets"], raw["quarters"]
        out, rows = raw["out_dir"], raw["companies"]
        overrides = raw.get("overrides") or {}
    except (OSError, yaml.YAMLError, KeyError, TypeError) as e:
        raise ConfigError(f"outflow.yaml을 읽지 못했습니다: {e}") from e
    if not 0 < big < 1 or not 1 <= n <= 40:
        raise ConfigError("outflow.yaml: big_pct_of_assets는 0~1, quarters는 1~40이어야 합니다")
    companies, names = {}, {}
    for row in rows or []:
        row = row if isinstance(row, dict) else {"ticker": row}
        tk, cik = row.get("ticker"), row.get("cik")
        if not isinstance(tk, str) or not re.fullmatch(r"[A-Za-z0-9.\-]{1,10}", tk):
            raise ConfigError(f"outflow.yaml: 티커가 잘못됐습니다. 따옴표로 감싸 주세요 ({tk!r})")
        if cik is not None and not (isinstance(cik, str) and re.fullmatch(r"\d{10}", cik)):
            raise ConfigError(f"outflow.yaml {tk}: cik는 따옴표로 감싼 10자리 숫자여야 합니다")
        if tk.upper() in companies:
            raise ConfigError(f"outflow.yaml: {tk.upper()}가 두 번 들어 있습니다")
        companies[tk.upper()] = cik
        names[tk.upper()] = row.get("ko") or tk.upper()
    if not companies:
        raise ConfigError("outflow.yaml에 회사가 없습니다")
    for tk, ov in overrides.items():
        if tk not in companies or set(ov) - OVERRIDE_KEYS:
            raise ConfigError(f"outflow.yaml overrides {tk}: 회사 목록에 없거나 모르는 항목이 있습니다")
        said = ov.get("stated")
        if said is not None and not _good_stated(said):
            raise ConfigError(f"outflow.yaml overrides {tk}: stated는 따옴표로 감싼 period와 항목마다 정수 value, note가 필요합니다")
    return dict(big=big, quarters=n, out_dir=out, companies=companies, overrides=overrides, names=names,
                dilution=_load_dilution(root))


def _load_dilution(root):
    """config/dilution.yaml. 없으면 모든 회사가 "판단 못 함"이 된다."""
    p = Path(root) / "config" / "dilution.yaml"
    if not p.exists():
        return {}
    need = {"period_end", "report_filed", "report_accession", "calculated_at", "s3_within_3y", "raised_within_12m"}
    try:
        rows = yaml.safe_load(p.read_text(encoding="utf-8"))["companies"]
        for tk, x in rows.items():
            if need - set(x) or not all(type(x[k]) is bool for k in ("s3_within_3y", "raised_within_12m")):
                raise ConfigError(f"dilution.yaml {tk}: 항목이 빠졌거나 참/거짓이 아닙니다")
    except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError) as e:
        raise ConfigError(f"dilution.yaml을 읽지 못했습니다: {e}") from e
    return rows


def _good_stated(said):
    rows = {k: v for k, v in said.items() if k != "period"} if isinstance(said, dict) else {}
    return bool(rows and isinstance(said.get("period"), str) and not set(rows) - STATED_KEYS
                and all(isinstance(v, dict) and type(v.get("value")) is int and isinstance(v.get("note"), str)
                        for v in rows.values()))


def _find_cik(client, ticker):
    for row in client.get_json(TICKERS_URL, ttl=86400).values():
        if row["ticker"].upper() == ticker.replace(".", "-"):
            return "%010d" % row["cik_str"]
    raise NoData("SEC 목록에서 티커를 찾지 못했습니다. 설정에 cik를 적어 주세요")


def make(raw_facts, filings, ticker, cik, name, cfg, today, sic=None):
    """받은 자료로 회사 한 곳의 JSON 내용을 만든다."""
    docs = {x.accession: x.primary_url for x in filings if x.primary_doc}

    def link(accn):
        if not accn:
            return None
        return docs.get(accn) or "%s%d/%s/%s-index.htm" % (ARCHIVES_URL, int(cik), accn.replace("-", ""), accn)

    facts = Facts(raw_facts)
    co = Company(facts, link, cfg["overrides"].get(ticker), cfg["big"], cfg["quarters"])
    end = co.now.end
    body = co.build(deal_events(filings, end))
    written = cfg.get("dilution", {}).get(ticker)
    if not written or written["period_end"] != end:
        written = dilution.from_filings(filings, end)
    body["dilution"] = dilution.make(body, facts, dilution.public_float(raw_facts), written, link)
    care = caution.evaluate(raw_facts, sic)
    if care["status"] == "ok":
        care["report_url"] = link(care["accession"])
    body["caution"] = care
    reports = [x.report_date for x in filings if x.form in ("10-Q", "10-K") and x.report_date]
    warnings = []
    if reports and max(reports) > end:
        warnings.append(f"더 새로운 보고서({max(reports)})가 나왔지만 SEC 숫자 자료에는 아직 없어요")
    if (date.fromisoformat(today) - date.fromisoformat(end)).days > STALE_AFTER:
        warnings.append(f"최신 자료가 {end} 기준이라 오래됐어요")
    return dict(schema_version=SCHEMA_VERSION, ticker=ticker, name=name, cik=cik, currency="USD", unit="dollar",
                big_pct_of_assets=cfg["big"], warnings=warnings, **body, disclaimer=DISCLAIMER)


def summary(d):
    def big(items):
        return [k for k, v in items.items() if v.get("big")]
    return dict(ticker=d["ticker"], name=d["name"], file=f"{d['ticker']}.json", period=d["period"],
                rpo=d["incoming"]["rpo"]["value"], lease_receipts=d["incoming"]["lease_receipts"]["value"],
                liquid=d["position"]["liquid"]["value"],
                total_assets=d["position"]["total_assets"]["value"], total_debt=d["position"]["total_debt"]["value"],
                status=d["affordability"]["status"], remaining=d["affordability"]["remaining"],
                changed_after_period=d["affordability"]["changed_after_period"],
                big_items=big(d["last_year"]) + big({"total_debt": d["position"]["total_debt"]}) + big(d["obligations"]), warnings=d["warnings"])


def _read(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(p, data, stamp):
    """내용이 그대로면 만든 시각도 그대로 둔다."""
    old = _read(p)
    if old and {**old, "generated_at": 0} == {**data, "generated_at": 0}:
        return
    p.write_text(json.dumps({**data, "generated_at": stamp}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _why(e):
    if isinstance(e, HttpError):
        return "SEC에서 자료를 받지 못했어요"
    return str(e) if isinstance(e, NoData) else "받은 자료의 모양이 예상과 달라요"


def run(root, client, only=None, out=None, log=print, now=None):
    """설정된 회사들의 JSON을 만든다. {실패한 회사: 이유}를 돌려준다. 실패한 회사는 전에 만든 파일을 그대로 둔다."""
    cfg = load(root)
    stamp = now or now_utc()
    today = stamp[:10]
    unknown = {t.upper() for t in only or []} - set(cfg["companies"])
    if unknown:
        raise ConfigError(f"outflow.yaml에 없는 종목: {', '.join(sorted(unknown))}")
    folder = Path(out) if out else (Path(root) / cfg["out_dir"]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    since = (date.fromisoformat(today) - timedelta(days=366 * (cfg["quarters"] // 4 + 3))).isoformat()
    failed = {}
    for tk, cik in cfg["companies"].items():
        if only and tk not in {t.upper() for t in only}:
            continue
        try:
            cik = cik or _find_cik(client, tk)
            about = client.get_json(SUBMISSIONS_URL + f"CIK{cik}.json", ttl=SUBMISSIONS_TTL)
            data = make(fetch_facts(client, cik), list_filings(client, tk, cik, since, FORMS), tk, cik, about["name"],
                        cfg, today, about.get("sic"))
            old = _read(folder / f"{tk}.json")
            if old and old["period"]["end"] > data["period"]["end"]:
                raise NoData(f"받은 자료가 {data['period']['end']} 기준이라 지난번보다 옛것이에요")
        except Exception as e:      # 한 회사의 이상한 자료 때문에 다른 회사까지 멈추지 않게 한다
            failed[tk] = _why(e)
            log(f"{tk}: 실패했습니다. {type(e).__name__}: {e}")
            continue
        _write(folder / f"{tk}.json", data, stamp)
        log(f"{tk}: {data['period']['end']} 기준, {data['affordability']['status']}")
    made = [d for d in (_read(folder / f"{tk}.json") for tk in cfg["companies"]) if d]
    _write(folder / "index.json", dict(schema_version=SCHEMA_VERSION, big_pct_of_assets=cfg["big"],
                                       companies=[summary(d) for d in made], disclaimer=DISCLAIMER), stamp)
    return failed
