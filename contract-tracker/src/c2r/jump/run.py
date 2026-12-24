"""새 분기보고서가 나온 회사만 다시 계산해 순위를 고치고, 이익이 크게 뛴 회사가 새로 생기면 알림 글을 쌓는다.

505곳을 매번 다 받지 않는다. SEC가 밤마다 올리는 그날의 공시 목록에서 우리 회사의 보고서만 골라 그 회사만 받는다.
"""
import json
import re
from datetime import date, timedelta
from pathlib import Path

import yaml

from ..bigmoney import alerts
from ..collectors.http import HttpError
from ..collectors.xbrl import FACTS_URL
from ..config import ConfigError
from ..timeutil import now_utc
from . import calc

INDEX = "https://www.sec.gov/Archives/edgar/daily-index/%d/QTR%d/"
REPORT_LIST = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=%010d&type=10-Q"
REPORTS = {"10-Q", "10-K", "10-KT"}
TIERS = (50, 20)            # 매출 100원당 늘어난 이익(원). 화면의 초초초, 초초와 같다
WAIT_DAYS = 10              # 보고서가 나왔는데 숫자 자료가 이만큼 안 오면 포기하고 알린다
OLD_DAYS = 170              # 분기 말이 이보다 오래된 줄은 순위에서 뺀다
CYCLIC = {"석유·가스", "소재", "전기·가스 공급", "생활필수품"}
MEASURE = {"op": ("영업이익", "영업손실"), "pt": ("세금 내기 전 이익", "세금 내기 전 손실"), "ni": ("순이익", "순손실")}


def settings(root):
    root = Path(root)
    try:
        c = yaml.safe_load((root / "config" / "jump.yaml").read_text(encoding="utf-8"))
        return dict(page=root / c["page_data"], state=root / c["state"], lens=root / c["lens_page"], cik=root / c["lens_cik"],
                    by_hand=set(c["by_hand"]), old_cik={k: int(v) for k, v in c["old_cik"].items()}, sectors=c["sectors"],
                    names=c["names"], app_url=c["app_url"],
                    oneoffs=json.loads((root / c["oneoffs"]).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as e:
        raise ConfigError(f"jump.yaml을 읽지 못했습니다: {type(e).__name__} {e}") from e


def companies(cfg):
    """Earning Lens 화면에서 회사 목록과 발표문 숫자를 읽는다. 목록이 바뀌면 여기도 따라 바뀐다."""
    found = re.search(r'<script type="application/json" id="d500">(.*?)</script>', cfg["lens"].read_text(encoding="utf-8"), re.S)
    if not found:
        raise ConfigError("Earning Lens 화면에서 회사 목록(d500)을 찾지 못했습니다. 화면 구조가 바뀐 것 같습니다")
    out = {}
    for x in json.loads(found[1]):
        known = {k: {q[1]: q[i] if len(q) > i else None for q in x["Q"]} for k, i in (("rev", 3), ("ni", 4), ("op", 7))}
        out[x["tk"]] = dict(cik=int(re.search(r"data/(\d+)/", x["url"])[1]), ko=x["ko"], sec=x["sec"], known=known,
                             merged=x["Q"][-1][1] if x.get("quiet") == "합침" else None)
    for tk, x in json.loads(cfg["cik"].read_text(encoding="utf-8")).items():
        row = out.setdefault(tk, dict(ko=cfg["names"].get(tk, tk), sec=cfg["sectors"].get(tk, "기술"), known={}))
        row["cik"] = x["cik"]
    return out


def new_reports(client, after, ciks):
    """after 다음 날부터 올라온 목록을 읽는다. ({회사 번호: (제출일, 주소)}, 마지막으로 읽은 날)."""
    out, last, d = {}, after, date.fromisoformat(after)
    today = date.fromisoformat(now_utc()[:10])
    quarters, names = [], []
    while (d.year, (d.month - 1) // 3) <= (today.year, (today.month - 1) // 3):
        quarters.append((d.year, (d.month - 1) // 3 + 1))
        d = date(d.year + d.month // 10, (d.month - 1) // 3 * 3 % 12 + 4 if d.month < 10 else 1, 1)
    for y, q in quarters:
        base = INDEX % (y, q)
        try:
            listing = client.get_json(base + "index.json", ttl=0)
        except HttpError as e:
            if e.status in (403, 404) and (y, q) == quarters[-1] and len(quarters) > 1:
                continue        # 새 분기 첫날에는 폴더가 아직 없다
            raise
        names += [(m[1], base + x["name"]) for x in listing["directory"]["item"] if (m := re.fullmatch(r"form\.(\d{8})\.idx", x["name"]))]
    for day, url in sorted(names):
        day = f"{day[:4]}-{day[4:6]}-{day[6:]}"
        if day <= after:
            continue
        for line in client.get_text(url, ttl=0).splitlines():
            if line[:17].strip() in REPORTS and len(part := line.split()) >= 4 and part[-3].isdigit() and int(part[-3]) in ciks:
                accession = part[-1].split("/")[-1].removesuffix(".txt")
                out[int(part[-3])] = (day, "https://www.sec.gov/Archives/edgar/data/%s/%s/%s-index.htm"
                                      % (part[-3], accession.replace("-", ""), accession))
        last = day
    return out, last


def compute(tk, co, facts, cfg):
    """(Book, 최신 분기 비교, 점수). 비교할 수 없으면 뒤 둘은 None."""
    b = calc.Book(tk, facts, co["known"], cfg["oneoffs"].get(tk))
    j = b.jump(b.last) if b.last in b.rows else None
    return b, j, j and calc.score(j)


def _already_in(facts, day, last):
    """그 보고서까지 숫자 자료에 들어왔고, 더 새로운 분기가 없나."""
    rows = [x for f in facts for t in calc.FLOWS["ni"]
            for x in f["facts"].get("us-gaap", {}).get(t, {}).get("units", {}).get("USD", [])]
    return bool(rows) and max(x["filed"] for x in rows) >= day and max(x["end"] for x in rows) <= (last or "")


def page_row(tk, co, b, j, sc, filed, url, rates):
    """화면 자료 한 줄. 사람이 원문을 읽고 적는 설명(이유, 한 번뿐인 항목)은 새 분기에는 비워 둔다."""
    x, y, s = j["now"], j["ago"], calc.size(j)
    m = lambda v: None if v is None else round(v / 1e6)
    row = dict(tk=tk, ko=co["ko"], sec=co["sec"], e=x["end"], filed=filed, cur="$",
               sc=[round(sc["size"], 1), round(sc["core"], 1), round(sc["last"], 1)], j=round(s * 100, 1), raw=round(j["raw"] * 100, 1),
               v=[y["rev"], x["rev"], y["p"], x["p"], y["core"], x["core"], y["ni"], x["ni"]], m=b.measure, lv=sc["level"],
               f=[j["facts"][k] for k in ("rev", "run", "cash", "margin", "rpo")],
               q=[[a["end"][:7], m(a["rev"]), m(a["p"]), m(a["core"])] for n in range(12, -1, -1) if (a := b.back(x["end"], n))],
               u=url, rep=1)
    if s >= .05:
        row["rate"] = rates[("20" if s >= .2 else "10" if s >= .1 else "5") + sc["level"]]
    if co["sec"] in CYCLIC:
        row["cy"] = 1
    if co.get("merged") == x["end"]:
        row["acq"] = "인수나 합병으로 커진 몫이 섞여 있어요."
    if (rec := b.record())[1]:
        row["rec"] = rec
    return row


def tier(row):
    return next((t for t in TIERS if row["j"] >= t), 0)


def text(row):
    """회사 한 곳의 알림 글."""
    r0, r1, p0, p1 = row["v"][:4]
    good, bad = MEASURE[row["m"]]
    _, m, d = row["e"].split("-")
    before = f"1년 전 {alerts.money(p0)}" if p0 >= 0 else f"1년 전에는 {bad} {alerts.money(-p0)}"
    lines = [f"{row['ko']}({row['tk']}), {int(m)}월 {int(d)}일에 끝난 분기",
             f"• {good} {alerts.money(p1)} ({before})",
             f"• 매출 {alerts.money(r1)} (1년 전 {alerts.money(r0)})",
             f"• 1년 전 매출 100원마다 본업 이익이 {row['j']:g}원 늘었어요"]
    if row.get("rate"):
        lines.append(f"• 과거 비슷한 경우 100번 중 {row['rate'][0]}번만 1년 뒤에도 그 수준을 지켰어요")
    if row["m"] != "op":
        lines.append(f"• 영업이익을 따로 내지 않아 {good}으로 셌어요. 자산을 판 돈처럼 한 번뿐인 이익이 섞였을 수 있어요")
    return "\n".join([*lines, f"공시 원문(영어): {row['u']}"])


DOUBTS = {
    "tags": "1년 전 매출과 이번 매출이 같은 기준인지 확인이 필요해요",
    "cost": "이익이 매출보다 더 많이 늘었어요. 자산을 판 이익이나 1년 전 큰 손실 때문일 수 있어요",
    "base": "1년 전 그 분기만 유독 나빴을 수 있어요",
    "hedge": "가격 변동에 대비한 계약의 평가이익이 섞였을 수 있어요",
    "bank": "주식이나 자산을 판 이익이 섞였을 수 있어요",
}


def message(rows, app_url):
    sure, unsure = [r for r in rows if not r.get("doubt")], [r for r in rows if r.get("doubt")]
    parts = []
    if sure:
        parts += ["[실적 급증] 이익이 매출에 견줘 크게 뛴 회사가 새로 나왔어요", *(text(r) for r in sure)]
    if unsure:
        parts += [("" if sure else "[실적 급증] ") + "확인 필요: 숫자는 크게 뛰었지만 한 번뿐일 수 있는 회사예요",
                  *(f"{r['ko']}({r['tk']}): {DOUBTS[r['doubt'][0]]}\n공시 원문(영어): {r['u']}" for r in unsure)]
    return "\n\n".join([*parts, f"순위 보기: {app_url}\n공시 숫자를 자동으로 계산했고 원문은 아직 확인하지 않았어요. "
                        f"지난 자료로 원문과 맞춰 보니 급증으로 알린 30건 중 2건은 한 번뿐인 이익 때문이었어요. {alerts.FOOT}"])


def _write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(data + "\n", encoding="utf-8")
    tmp.replace(p)


def update(root, client, everything=False, log=print, now=None):
    """everything: 모든 회사를 다시 계산한다(처음 만들 때나 규칙을 고쳤을 때). 이때는 알리지 않는다."""
    cfg, today = settings(root), (now or now_utc())[:10]
    listed = companies(cfg)
    page = json.loads(cfg["page"].read_text(encoding="utf-8"))
    if not cfg["state"].exists() and not everything:
        raise ConfigError("실적 급증 기록 파일이 없습니다. 처음에는 jump-update --all로 만들어 주세요")
    state = json.loads(cfg["state"].read_text(encoding="utf-8")) if cfg["state"].exists() else {}
    known, waiting = state.get("companies", {}), state.get("waiting", {})
    rows = {r["tk"]: r for r in page["rows"]}
    cik = {co["cik"]: tk for tk, co in listed.items()}
    found, last = new_reports(client, state.get("last_index") or (date.fromisoformat(today) - timedelta(days=7)).isoformat(), cik)
    for number, (day, url) in found.items():
        waiting[cik[number]] = [day, url]
    todo = set(listed) if everything else set(waiting) | (set(listed) - set(known))
    news, given_up = [], []
    for tk in sorted(todo - cfg["by_hand"]):
        if tk not in listed:            # 목록에서 빠진 회사
            waiting.pop(tk, None)
            continue
        co, old = listed[tk], known.get(tk)
        filed, url = waiting.get(tk) or ("", "")
        try:
            facts = [client.get_json(FACTS_URL % n, ttl=None if everything else 0)
                     for n in (co["cik"], cfg["old_cik"].get(tk)) if n]
            b, j, sc = compute(tk, co, facts, cfg)
        except Exception as e:          # 한 회사 때문에 나머지까지 멈추지 않게 한다. 기다리는 목록에 남아 다음에 다시 한다
            log(f"{tk}: 실패했습니다. {type(e).__name__}")
            if tk not in waiting and not old:
                known[tk] = dict(end="", status="자료 없음", tier=0)
            b = None
        if b and (everything or not old or (b.last or "") > old["end"]):
            why = "자료 없음" if not j else calc.status(j, sc)
            mine = rows.get(tk)
            if why:
                if not (mine and mine["e"] == b.last):
                    rows.pop(tk, None)
            elif not (mine and mine["e"] == b.last and mine.get("ok")):     # 원문을 확인한 줄은 그 분기 동안 그대로 둔다
                if not url and mine and mine["e"] == b.last:
                    filed, url = mine["filed"], mine["u"]
                rows[tk] = page_row(tk, co, b, j, sc, filed, url or REPORT_LIST % co["cik"], page["rates"])
                if mine and mine["e"] == b.last:        # 같은 분기를 다시 계산할 때 인수 설명은 화면에 있던 그대로 둔다
                    rows[tk].pop("acq", None)
                    rows[tk].update({"acq": mine["acq"]} if mine.get("acq") else {})
            now_tier = tier(rows[tk]) if tk in rows else 0
            why_unsure = calc.doubts(b, j, co["sec"], now_tier / 100) if now_tier and not rows[tk].get("ok") else []
            if old and not everything and (now_tier > old["tier"] or now_tier and old.get("doubt") and not why_unsure):
                news.append({**rows[tk], "doubt": why_unsure})
            if not everything or not old:
                page["look"] = [r for r in page["look"] if r["tk"] != tk or r["e"] == b.last]
            known[tk] = dict(end=b.last or "", status=why, tier=now_tier, **(dict(doubt=why_unsure) if why_unsure else {}))
            waiting.pop(tk, None)
            log(f"{tk}: {b.last} {why or rows[tk]['j']}")
        elif b and tk in waiting and _already_in(facts, waiting[tk][0], b.last):
            waiting.pop(tk)             # 이미 아는 분기의 보고서였다
        elif tk in waiting and (date.fromisoformat(today) - date.fromisoformat(waiting[tk][0])).days >= WAIT_DAYS:
            given_up.append(co["ko"])
            waiting.pop(tk)
    limit = (date.fromisoformat(today) - timedelta(days=OLD_DAYS)).isoformat()
    kept = sorted((r for tk, r in rows.items() if tk in listed and r["e"] >= limit),
                  key=lambda r: (-round(sum(r["sc"]), 1), -r["j"]))
    for i, r in enumerate(kept, 1):
        r.update(rk=i, tot=int(round(sum(r["sc"]), 1) + .5))
    known = {tk: x for tk, x in known.items() if tk in listed}
    count = lambda why: sum(x["status"] == why for x in known.values())
    page.update(rows=kept, asof=last, out=dict(
        total=len(listed), down=count("감소"), loss=count("적자"), one=count("일회성"), small=count("매출 작음"),
        na=sorted(tk for tk in set(listed) - {r["tk"] for r in kept}
                  if known.get(tk, {}).get("status", "") in ("", "자료 없음", "자료 부족"))))
    _write(cfg["page"], json.dumps(page, ensure_ascii=False, separators=(",", ":")))
    _write(cfg["state"], json.dumps(dict(last_index=last, companies=known, waiting=waiting), ensure_ascii=False, indent=0, sort_keys=True))
    messages = [message(sorted(news, key=lambda r: -r["j"]), cfg["app_url"])] if news else []
    if given_up:
        messages.append(f"[실적 급증] 새 보고서가 나온 지 {WAIT_DAYS}일이 넘었는데 숫자를 받지 못했어요: {', '.join(given_up)}\n"
                        "순위에는 지난 분기 자료가 그대로 보여요.")
    if messages:
        path, _ = alerts.state_path(root)
        box = alerts.load_state(path)
        box["queue"] += messages
        alerts.save_state(path, box)
    log(f"목록은 {last}까지 읽음, 새 보고서 {len(found)}건, 새로 뛴 회사 {len(news)}곳, 기다리는 회사 {len(waiting)}곳")
    return news
