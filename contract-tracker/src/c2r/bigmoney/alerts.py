"""새로 생긴 큰 변화만 골라 알림 글을 만든다. AI는 부르지 않는다.

무엇이 "큰 변화"인지는 화면(bigmoney/index.html의 bigChanges, CARE)과 같다. 한쪽을 고치면 다른 쪽도 고친다.
이미 알린 것은 alert_state 파일에 남긴다. 글은 먼저 queue에 적어 두고, 보낸 뒤에 지운다.
"""
import json
import re
from datetime import date, timedelta
from pathlib import Path

import yaml

from ..collectors.http import HttpError
from ..collectors.sec import list_documents, list_filings
from ..timeutil import now_utc
from . import build, contracts, issuance

DEALS = {"2.01": "인수나 매각을 마쳤어요", "2.03": "새 빚이 생겼어요", "2.04": "빚을 일찍 갚아야 할 사유가 생겼어요"}
LAG_DAYS = 5            # 새 보고서가 숫자 자료에 이만큼 늦으면 알린다
REMIND_DAYS = 7         # 같은 문제가 이어지면 이 간격으로 다시 알린다
SAME_DEAL_DAYS = 7      # 같은 종류의 발행 서류가 이 안에 또 나오면 같은 발행의 뒤 절차로 본다(가안, 확정안, 완료 보고)
SAME_PRICE_DAYS = 30    # 같은 금액의 계약이 이 안에 또 나오면 같은 계약으로 본다
FOOT = "공개된 공시를 정리한 것이고 투자 권유가 아니에요."
ODDS = {
    "earnings_drop": "과거 이런 회사 100곳 중 47곳은 1년 안에 실적이 크게 나빠졌고 53곳은 아니었어요. 비슷한 회사는 22곳이었어요.",
    "unpaid_or_stock": "과거 이런 회사 100곳 중 30곳은 1년 안에 실적이 크게 나빠졌고 70곳은 아니었어요. 비슷한 회사는 19곳이었어요.",
    "dilution": "새 주식이 늘어 내 몫이 줄 수 있다는 뜻이에요. 과거에 이 표시 10번 중 6번은 헛경고였어요.",
}


def money(v):
    """index.html의 money()와 같은 모양."""
    sign, a = "-" if v < 0 else "", abs(v)
    if a >= 99995000:
        n = int(a / 1e7 + 0.5)
        eok, r = divmod(n, 10)
        return f"{sign}{eok:,}억{f' {r}천만' if r and eok < 1000 else ''} 달러"
    return f"{sign}{int(a / 1e4 + 0.5):,}만 달러" if a >= 1e4 else f"{sign}{int(a + 0.5):,}달러"


def _jumped(now, old, up, down):
    return now is not None and bool(old) and (now / old >= up or now / old <= down)


def _ratio(now, old):
    r = now / old
    return f"1년 전의 {r:.1f}배" if r >= 1 else f"1년 전의 {round(r * 100)}% 수준"


def _year_ago_rpo(d):
    m = re.fullmatch(r"FY(\d+) Q(\d)", d["trend"][-1]["label"])
    label = m and f"FY{int(m[1]) - 1} Q{m[2]}"
    return next((r["rpo"] for r in d["trend"] if r["label"] == label), None)


def _ago(x):
    return x["year_ago"] and x["year_ago"]["value"]


def big_numbers(d):
    """{이름: 글}. 최신 분기를 1년 전 같은 분기와 비교한다."""
    out, r, o = {}, d["income"]["revenue"], d["income"]["operating_income"]
    now, was = r["value"], _ago(r)
    if _jumped(now, was, 1.5, 0.5):
        out["revenue"] = f"매출 {money(now)}, {_ratio(now, was)}"
    now, was = o["value"], _ago(o)
    if now is not None and was is not None:
        name = "영업손실" if now < 0 else "영업이익"
        if (now < 0) != (was < 0):
            before = f"손실 {money(-was)}" if was < 0 else f"이익 {money(was)}"
            out["operating_income"] = f"{name} {money(abs(now))}로 바뀜 (1년 전에는 {before})"
        elif _jumped(now, was, 2, 0.5):
            out["operating_income"] = f"{name} {money(abs(now))}, {_ratio(now, was)}"
    now, was = d["incoming"]["rpo"]["value"], _year_ago_rpo(d)
    if _jumped(now, was, 1.5, 0.5):
        out["rpo"] = f"남은 일감(계약했지만 아직 매출이 아닌 돈) {money(now)}, {_ratio(now, was)}"
    return out


def flags(d):
    """{이름: (켜짐/꺼짐/모름, 제목)}. 모름(None)은 꺼짐과 다르다."""
    c = d.get("caution") or {}
    drop, stock = c.get("earnings_drop") or {}, c.get("unpaid_or_stock") or {}
    names = [n for k, n in (("receivables", "외상 부담"), ("inventory", "재고 부담")) if stock.get(k)]
    status = (d.get("dilution") or {}).get("status")
    return {"earnings_drop": (drop.get("on"), "매출·이익 둔화"),
            "unpaid_or_stock": (stock.get("on"), ", ".join(names) or "외상·재고 부담"),
            "dilution": ({"caution": True, "none": False}.get(status), "지분 희석 가능성")}


def _odds(d, key):
    x = d.get("dilution") or {}
    more = ""
    if key == "dilution" and x.get("mid_size"):
        more = " 이 정도 크기의 회사에서는 잘 맞지 않아 100번 중 14번만 일어났어요."
    elif key == "dilution" and x.get("outside_tested_size"):
        more = " 시험한 회사들보다 커서 맞는지 확인하지 못했어요."
    return ODDS[key] + more


def deals(d):
    """[(열쇠들, 글, 주소)]. 정정 공시(8-K/A)가 같은 날 같은 일을 다시 말하면 같은 열쇠가 된다."""
    out = []
    for e in reversed(d["events_after_period"]):
        items = [i for i in DEALS if i in e["items"]]
        if items:
            _, m, day = e["date"].split("-")
            accession = "" if e["form"].endswith("/A") else e["url"].split("/")[-2]
            out.append(([f"{e['date']}|{i}|{accession}" for i in items],
                        f"{int(m)}월 {int(day)}일: " + ". ".join(DEALS[i] for i in items), e["url"]))
    return out


def share_issues(d, seen, read):
    """주식 수를 늘리는 발행 공시. [(글, 주소)], 새 열쇠, {종류: 마지막 날}, 읽지 못한 주소. seen이 None이면 읽지 않고 기록만 한다."""
    keys, last = set(seen["keys"]) if seen else set(), dict(seen.get("issued", {})) if seen else {}
    news, unread = [], []
    for e in reversed(d["events_after_period"]):
        item = next((i for i in ("3.02", "424B") if i in e["items"]), None)
        for url in [e["url"], *e.get("others", [])] if item else []:
            key = f"{e['date']}|{item}|{url.split('/')[-2]}"
            if key in keys:
                continue
            if not seen:
                keys.add(key)
                continue
            try:
                kinds = issuance.kinds(e["form"], read(url))
            except HttpError:
                unread.append(url)      # 열쇠를 남기지 않아 다음에 다시 읽는다
                continue
            keys.add(key)
            _, m, day = e["date"].split("-")
            start = (date.fromisoformat(e["date"]) - timedelta(days=SAME_DEAL_DAYS)).isoformat()
            fresh = [k for k in kinds if last.get(k, "") < start]
            last.update({k: max(e["date"], last.get(k, "")) for k in kinds})
            if fresh:
                news.append((f"{int(m)}월 {int(day)}일: " + ". ".join(issuance.NAMES[k] for k in fresh), url))
            elif item == "3.02" and not kinds and not e["form"].endswith("/A"):
                news.append((f"{int(m)}월 {int(day)}일: 새 주식을 따로 내줬거나 내주기로 했어요. 인수 대가 같은 이유는 원문에 있어요", url))
    return news, keys, last, unread


def new_deals(d, filings, seen, client, today):
    """새로 딴 계약과 중요한 계약 공시. [(글, 주소)], 기록할 것 {"keys", "deals_to", "amounts"}, 읽지 못한 주소.

    seen이 None이거나 전에 이 확인을 한 적이 없으면 읽지 않고 오늘부터 본다."""
    start = (seen or {}).get("deals_to")
    amounts, keys, news, unread = dict((seen or {}).get("amounts", {})), set(), [], []
    oldest = today
    if start:       # SEC 목록에 늦게 오르는 공시가 있어 사흘 전까지 다시 본다. 본 공시는 keys로 거른다
        oldest = max(start, (date.fromisoformat(today) - timedelta(days=3)).isoformat())
        year = 4 * (d["income"]["revenue"]["value"] or 0)
        for x in sorted((x for x in filings if x.form == "8-K" and x.filed >= start), key=lambda x: x.accepted):
            key = f"{x.filed}|deal|{x.accession}"
            if key in seen["keys"] or "2.02" in x.items or not {"1.01", "7.01", "8.01"} & set(x.items):
                continue        # 실적 발표문에는 옛 계약이 다시 적혀 있어 읽지 않는다
            try:
                papers = [(p["kind"], p["url"], issuance.plain(client.get_text(p["url"]))) for p in list_documents(client, x)
                          if p["kind"] in ("PRIMARY", "EX99") and p["name"].lower().endswith((".htm", ".html"))]
            except HttpError:
                unread.append(x.primary_url)
                oldest = min(oldest, x.filed)
                continue
            keys.add(key)
            day = f"{int(x.filed[5:7])}월 {int(x.filed[8:])}일: "
            won = next(((v[0], url) for _, url, t in papers if (v := contracts.customer_deal(t, year * contracts.MIN_SHARE))), None)
            if won:
                value = str(int(won[0]))
                if amounts.get(value, "") < (date.fromisoformat(x.filed) - timedelta(days=SAME_PRICE_DAYS)).isoformat():
                    news.append((f"{day}{money(won[0])} 규모의 계약을 따냈다고 알렸어요" +
                                 (f" (최근 1년 매출로 보면 약 {won[0] / year:.1f}배)" if year and won[0] >= year else ""), won[1]))
                amounts[value] = x.filed
            elif "1.01" in x.items and not {*DEALS, "3.02"} & set(x.items):
                kind = contracts.agreement(next((t for k, _, t in papers if k == "PRIMARY"), ""))
                if kind != "share":     # 새 주식 판매 계약은 발행 서류 쪽에서 알린다
                    news.append((day + ("다른 회사를 사거나 합치기로 했어요" if kind == "buy" else
                                        "중요한 계약을 맺었어요. 고객 계약인지 대출인지는 원문에 있어요"), x.primary_url))
    return news, dict(keys=keys, deals_to=oldest, amounts=amounts), unread


def _told(key, keys):
    return key in keys or key.endswith("|") and any(k.startswith(key) for k in keys)


def company(d, seen, name, app_url, read, won=()):
    """(보낼 글 또는 None, 새 기록, 읽지 못한 공시). seen이 None이면 처음 보는 회사라 기록만 한다."""
    issues, keys, issued, unread = share_issues(d, seen, read)
    last = dict(seen["flags"]) if seen else {}
    end = d["period"]["end"]
    numbers, care, links = [], [], []
    for k, text in big_numbers(d).items():
        if (key := f"{end}|{k}") not in keys:
            keys.add(key)
            numbers.append(text)
            if k == "revenue" and d["last_year"]["acquisitions"].get("big") and d["income"]["revenue"]["value"] > _ago(d["income"]["revenue"]):
                numbers.append("지난 1년 사이 다른 회사를 사는 데 큰돈을 썼어요. 늘어난 매출에 산 회사 몫이 섞여 있을 수 있어요")
    for k, (on, title) in flags(d).items():
        key = f"{end}|{k}"
        if on and not last.get(k) and key not in keys:
            care.append(f"{title}\n  {_odds(d, k)}")
        if on:
            keys.add(key)
        if on is not None:
            last[k] = on
    if numbers or care:
        links.append(d["income"]["revenue"].get("url") or d["trend"][-1]["url"])
    happened = []
    for ks, text, url in deals(d):
        if new := [k for k in ks if not _told(k, keys)]:
            keys.update(new)
            happened.append(text)
            links.append(url)
    links += [u for _, u in [*won, *issues]]
    record = {"keys": sorted(keys), "flags": last, "issued": issued}
    if not seen or not (numbers or care or happened or issues or won):
        return None, record, unread
    _, m, day = end.split("-")
    shares = [t for t, _ in issues]
    if shares:
        shares[-1] += "\n  주식 수가 늘면 내 몫이 작아질 수 있어요. 공시 문장을 자동으로 읽은 것이라 종류는 틀릴 수 있어요."
    lines = [f"[큰돈 추적] {name}"]
    signed = [t for t, _ in won]
    if signed:
        signed[-1] += "\n  공시 문장을 자동으로 읽은 것이라 금액이나 종류가 틀릴 수 있어요."
    for title, rows in (("큰 계약 소식", signed), (f"크게 달라진 것 ({int(m)}월 {int(day)}일에 끝난 분기)", numbers),
                        ("분기가 끝난 뒤 소식", happened), ("주식 수가 늘 수 있는 소식", shares), ("눈여겨볼 변화", care)):
        if rows:
            lines += ["", title, *(f"• {r}" for r in rows)]
    lines += [""] + [f"공시 원문(영어): {u}" for u in dict.fromkeys(u for u in links if u)]
    if app_url:
        lines.append(f"앱에서 보기: {app_url}#{d['ticker']}")
    return "\n".join([*lines, "", FOOT]), record, unread


def expired_notes(d, *periods):
    """사람이 원문을 읽고 적어 둔 값 가운데 분기가 지나 안 쓰이게 된 것의 분기 말. 없으면 None."""
    return max((p for p in periods if p and p < d["period"]["end"]), default=None)


def _page_periods(root):
    try:
        page = (Path(root).parent / "bigmoney" / "index.html").read_text(encoding="utf-8")
    except OSError:
        return {}
    return dict(re.findall(r"^  ([A-Z0-9.\-]+): \{period:'(\d{4}-\d\d-\d\d)'", page, re.M))


def troubles(failed, companies, late, unread, today, name):
    """{열쇠: 글}. late: {회사: 새 보고서가 숫자 자료에 없는 것을 처음 본 날} (여기서 고친다)."""
    out = {f"{tk}|failed": f"{name(tk)}: {why}" for tk, why in failed.items()}
    out.update({f"{tk}|unread": f"{name(tk)}: 공시 원문을 열지 못했어요" for tk in unread})
    for tk, d in companies.items():
        text = " ".join(d["warnings"])
        if "더 새로운 보고서" not in text:
            late.pop(tk, None)
        elif (date.fromisoformat(today) - date.fromisoformat(late.setdefault(tk, today))).days >= LAG_DAYS:
            out[f"{tk}|late"] = f"{name(tk)}: 새 보고서가 나온 지 {LAG_DAYS}일이 넘었는데 SEC 숫자 자료에 아직 없어요"
        if "오래됐어요" in text:
            out[f"{tk}|stale"] = f"{name(tk)}: 새 분기 자료가 너무 오래 안 나오고 있어요"
    return out


def _trouble_messages(now, told, today):
    """새 문제와 일주일 넘게 이어진 문제만 알리고, 풀리면 한 번 알린다."""
    again = (date.fromisoformat(today) - timedelta(days=REMIND_DAYS)).isoformat()
    fresh = [t for k, t in now.items() if k not in told or told[k]["last"] <= again]
    solved = [v["text"].split(":")[0] for k, v in told.items() if k not in now]
    keep = {k: {"text": t, "last": today if t in fresh else told[k]["last"]} for k, t in now.items()}
    out = []
    if fresh:
        out.append("\n".join(["[큰돈 추적] 자료를 새로 받지 못한 회사가 있어요", "", *(f"• {t}" for t in fresh), "",
                              "앱에는 전에 받은 자료가 그대로 보여요. 다음 확인 때 다시 해 볼게요."]))
    if solved:
        out.append(f"[큰돈 추적] 다시 정상이에요: {', '.join(dict.fromkeys(solved))}")
    return out, keep


def load_state(path):
    if not path.exists():
        return {"companies": {}, "late": {}, "troubles": {}, "queue": []}
    return json.loads(path.read_text(encoding="utf-8"))      # 깨졌으면 멈춘다. 빈 것으로 치면 새 소식을 놓친다


def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def state_path(root):
    raw = yaml.safe_load((Path(root) / "config" / "outflow.yaml").read_text(encoding="utf-8"))
    return Path(root) / raw["alert_state"], raw.get("app_url")


def update(root, client, out=None, log=print, now=None):
    """자료를 새로 만들고 알릴 글을 queue에 쌓는다. 보내지는 않는다. 실패한 회사를 돌려준다."""
    cfg, (path, app_url) = build.load(root), state_path(root)
    state, stamp = load_state(path), now or now_utc()
    today = stamp[:10]
    folder = Path(out) if out else (Path(root) / cfg["out_dir"]).resolve()
    failed = build.run(root, client, out=folder, log=log, now=stamp)

    def name(tk):
        ko = cfg["names"][tk]
        return tk if ko == tk else f"{ko}({tk})"

    data = {tk: json.loads((folder / f"{tk}.json").read_text(encoding="utf-8"))
            for tk in cfg["companies"] if (folder / f"{tk}.json").exists()}
    page, expired, unread = _page_periods(root), [], []
    for tk, d in data.items():
        if tk in failed:
            continue
        seen = state["companies"].get(tk)
        since = (date.fromisoformat(today) - timedelta(days=400)).isoformat()
        won, deal_record, unopened = new_deals(d, list_filings(client, tk, d["cik"], since, ["8-K"]), seen, client, today)
        text, record, missed = company(d, seen, name(tk), app_url, client.get_text, won)
        record.update(keys=sorted({*record["keys"], *deal_record.pop("keys")}), **deal_record)
        if missed or unopened:
            unread.append(tk)
        stated = (cfg["overrides"].get(tk, {}).get("stated") or {}).get("period")
        old = expired_notes(d, stated, page.get(tk))
        if old and f"{old}|notes" not in record["keys"]:
            record["keys"].append(f"{old}|notes")
            if seen:
                expired.append(name(tk))
        state["companies"][tk] = record
        if text:
            state["queue"].append(text)
    if expired:
        state["queue"].append("\n".join([
            "[큰돈 추적] 새 분기라 다시 확인할 것이 있어요", "", ", ".join(expired), "",
            "보고서 본문을 읽고 적어 둔 설명이나 금액이 지난 분기 것이라 앱에서 자동으로 빠졌어요. "
            "틀린 값이 보이지는 않지만 빈칸이 생길 수 있어요. Claude에게 '새 분기 확인해 줘'라고 하면 다시 채울 수 있어요."]))
    messages, state["troubles"] = _trouble_messages(
        troubles(failed, {t: d for t, d in data.items() if t not in failed}, state["late"], unread, today, name),
        state["troubles"], today)
    state["queue"] += messages
    if len(failed) < len(cfg["companies"]):
        _write_status(folder / "status.json", stamp, sorted(failed))
    save_state(path, state)
    log(f"새로 알릴 글 {len(state['queue'])}건")
    return failed


def _write_status(p, stamp, failed):
    """하루에 한 번만 바뀌게 한다."""
    old = build._read(p) or {}
    if old.get("checked_at", "")[:10] != stamp[:10] or old.get("failed") != failed:
        p.write_text(json.dumps({"checked_at": stamp, "failed": failed}, ensure_ascii=False) + "\n", encoding="utf-8")


def send(root, notifier):
    """queue를 차례로 보낸다. 한 건 보낼 때마다 지우므로 중간에 멈춰도 보낸 글을 또 보내지 않는다."""
    path, _ = state_path(root)
    state, n = load_state(path), 0
    while state["queue"]:
        notifier.send(state["queue"][0])
        state["queue"].pop(0)
        save_state(path, state)
        n += 1
    return n
