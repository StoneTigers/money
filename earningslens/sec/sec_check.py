#!/usr/bin/env python3
"""SEC EDGAR checker (stdlib only, zero AI).

Reads submissions + companyfacts for each ticker and writes:
  OUT/data/{TK}.json   quarterly XBRL table + filing events for one ticker
  OUT/events.json      all events of all tickers, newest first
  OUT/report.md        short human summary
  OUT/cik.json         ticker -> CIK cache
  OUT/last_run.txt     the only file holding a run timestamp
Output JSON is sorted + indented so an unchanged run gives identical bytes.
Usage: sec_check.py --out DIR [--tickers A,B] [--fixtures DIR] [--today YYYY-MM-DD]
"""
import argparse
import datetime as dt
import gzip
import json
import os
import sys
import time
import html as _html
import re
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

# SEC는 User-Agent에 "이름 + 이메일 형식"을 요구한다(없으면 403). 개인 정보를 넣지 않으려고 일반 주소를 쓴다.
# 실제 연락처를 넣고 싶으면 저장소 변수 SEC_UA 로 바꾼다.
UA = os.environ.get("SEC_UA") or "EarningsLens-data-check admin@example.com"
DEFAULT_TICKERS = ("LEN DHI NVDA TSM MU CRWV NBIS ETN GEV PANW CRWD NET NFLX "
                   "IONQ RKLB MRNA SPCX GOOGL AMZN").split()
SLEEP = 0.15          # seconds between requests (< 10/s)
EVENT_DAYS = 400
KEEP_QUARTERS = 12
# form -> event kind (8-K is handled separately: only Item 2.02)
FORM_KIND = {"10-Q": "q", "10-K": "k", "6-K": "foreign", "20-F": "foreign", "40-F": "foreign"}
OTHER_8K_ITEMS = {"1.01", "2.01", "5.02", "7.01"}  # info only, kind "other8k"
EPS_NOTE = "Q4 EPS: derive needs share count"

# (field, unit, [concepts in fallback order], is_cashflow_ytd)
FIELDS = [
    ("rev", "USD", ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues",
                    "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax"], False),
    ("cogs", "USD", ["CostOfRevenue", "CostOfGoodsAndServicesSold"], False),
    ("gp", "USD", ["GrossProfit"], False),
    ("rd", "USD", ["ResearchAndDevelopmentExpense"], False),
    ("sga", "USD", ["SellingGeneralAndAdministrativeExpense"], False),
    ("op", "USD", ["OperatingIncomeLoss"], False),
    ("pretax", "USD", ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                       "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"], False),
    ("tax", "USD", ["IncomeTaxExpenseBenefit"], False),
    ("ni", "USD", ["NetIncomeLoss"], False),
    ("eps_dil", "USD/shares", ["EarningsPerShareDiluted"], False),
    ("ocf", "USD", ["NetCashProvidedByUsedInOperatingActivities"], True),
    ("capex", "USD", ["PaymentsToAcquirePropertyPlantAndEquipment"], True),
    ("sbc", "USD", ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"], True),
]


class NotFound(Exception):
    pass


# ---------------------------------------------------------------- HTTP
class Fetcher:
    def __init__(self, fixtures=None):
        self.fixtures = fixtures

    def get_json(self, url):
        return self._fixture(url) if self.fixtures else self._http(url)

    def get_text(self, url):
        """press release HTML as text (fixtures: releases/<last path part>)"""
        if self.fixtures:
            path = os.path.join(self.fixtures, "releases", url.rsplit("/", 1)[1])
            if not os.path.exists(path):
                raise NotFound(url)
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read()
        return self._http(url, as_text=True)

    def _fixture(self, url):
        # map a SEC url to a file inside the fixtures dir
        if url.endswith("company_tickers.json"):
            rel = "company_tickers.json"
        elif "/submissions/" in url:
            rel = "submissions/" + url.rsplit("/", 1)[1]
        elif "/companyfacts/" in url:
            rel = "companyfacts/" + url.rsplit("/", 1)[1]
        elif "/Archives/edgar/data/" in url and url.endswith("/index.json"):
            parts = url.split("/")
            rel = "index/%s_%s.json" % (parts[-3], parts[-2])
        else:
            raise NotFound(url)
        path = os.path.join(self.fixtures, rel)
        if not os.path.exists(path):
            raise NotFound(url)
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def _http(self, url, as_text=False):
        last = None
        for attempt in range(4):  # first try + 3 retries
            time.sleep(SLEEP)
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
                        raw = gzip.decompress(raw)
                    return raw.decode("utf-8", "replace") if as_text else json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise NotFound(url)
                last = e
                if e.code != 429 and e.code < 500:
                    break  # other 4xx: do not retry
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = e
            time.sleep(2 * (2 ** attempt))  # backoff 2s, 4s, 8s, 16s
        raise RuntimeError("fetch failed %s: %s" % (url, last))


# ---------------------------------------------------------------- helpers
def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, sort_keys=True, indent=1, ensure_ascii=False)
        f.write("\n")


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def days(a, b):
    """days from ISO date a to ISO date b"""
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def next_day(s):
    return (dt.date.fromisoformat(s) + dt.timedelta(days=1)).isoformat()


# ---------------------------------------------------------------- CIK
def resolve_ciks(tickers, out, fetcher, problems):
    path = os.path.join(out, "cik.json")
    cache = load(path, {})
    if all(t in cache for t in tickers):
        return cache
    try:
        data = fetcher.get_json("https://www.sec.gov/files/company_tickers.json")
        for row in data.values():
            tk = str(row.get("ticker", "")).upper()
            if tk in tickers:
                cache[tk] = {"cik": int(row["cik_str"]), "name": row.get("title", "")}
    except Exception as e:  # keep going with whatever cache we have
        problems.append("company_tickers.json: %s" % e)
    dump(path, cache)
    return cache


# ---------------------------------------------------------------- facts -> quarters
# 재무제표가 실린 정기 보고서만 쓴다. 위임장(DEF 14A)의 '보수 대비 성과' 표 등에도 NetIncomeLoss가
# 다른 정의로 실려 있어, 그 값을 "최신 제출값"으로 고르면 4분기 계산이 틀어진다 (DHI 실측, 2026-12-15).
FIN_FORMS = {"10-Q", "10-K", "10-Q/A", "10-K/A", "10-KT", "20-F", "20-F/A", "40-F", "40-F/A"}


def index_concept(entries):
    """Per concept: best[(start,end)] = latest filed fact; first[...] = earliest filed
    fact (its fy/fp describe the period itself, later filings repeat it as comparative)."""
    best, first = {}, {}
    for f in entries:
        if "start" not in f or "end" not in f or f.get("val") is None:
            continue
        if f.get("form") not in FIN_FORMS:
            continue
        k = (f["start"], f["end"])
        fk = (f.get("filed", ""), f.get("accn", ""))
        if k not in best or fk > (best[k].get("filed", ""), best[k].get("accn", "")):
            best[k] = f
        if k not in first or fk < (first[k].get("filed", ""), first[k].get("accn", "")):
            first[k] = f
    return best, first


def mk(f, ff, concept, derived, v=None, v_first=None):
    """f = latest-filed fact, ff = first-filed fact of the same period.
    Stores both; restated = they differ by more than 0.5%."""
    v = f["val"] if v is None else v
    v1 = ff["val"] if v_first is None else v_first
    if v1 == 0:
        restated = v != 0
    else:
        restated = abs(v - v1) / abs(v1) > 0.005
    return {"v": v, "concept": concept, "accn": f.get("accn"), "filed": f.get("filed"),
            "form": f.get("form"), "derived": derived, "v_first": v1,
            "accn_first": ff.get("accn"), "filed_first": ff.get("filed"), "restated": restated}


def quarter_from(cd, concept, end, cashflow, is_eps):
    """Value of one concept for the quarter ending `end`.
    Returns (value_dict, start, fy, fp) or None."""
    best, first = cd
    keys = sorted(best)
    # 1) direct 3-month value
    for (s, e) in keys:
        if e == end and 80 <= days(s, e) <= 100:
            fi = first[(s, e)]
            return mk(best[(s, e)], fi, concept, False), s, fi.get("fy"), fi.get("fp")
    if is_eps:
        return None  # never derive EPS by subtraction
    # 2) derive by subtracting an earlier YTD value with the same start date
    for (s, e) in keys:
        if e != end:
            continue
        d = days(s, e)
        # income items: only Q4 = FY - 9M. cash-flow items: any YTD - previous YTD
        if not ((150 <= d <= 380) if cashflow else (350 <= d <= 380)):
            continue
        for (s2, e2) in keys:
            if s2 != s or not (80 <= days(e2, end) <= 100):
                continue
            if not cashflow and not (260 <= days(s2, e2) <= 285):
                continue
            a, b = best[(s, e)], best[(s2, e2)]
            newer = a if (a.get("filed", ""), a.get("accn", "")) >= (b.get("filed", ""), b.get("accn", "")) else b
            fi = first[(s, e)]
            fp = "Q4" if fi.get("fp") == "FY" else fi.get("fp")
            a1, b1 = first[(s, e)], first[(s2, e2)]
            newer1 = a1 if (a1.get("filed", ""), a1.get("accn", "")) >= (b1.get("filed", ""), b1.get("accn", "")) else b1
            return (mk(newer, newer1, concept, True, a["val"] - b["val"], a1["val"] - b1["val"]),
                    next_day(e2), fi.get("fy"), fp)
    return None


def build_quarters(facts):
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    # concept -> indexed facts (only the unit we need)
    data = {}
    for _, unit, concepts, _ in FIELDS:
        for c in concepts:
            ents = ((gaap.get(c) or {}).get("units") or {}).get(unit)
            if ents:
                data[(c, unit)] = index_concept(ents)
    # candidate quarter ends: any 3-month period end, or any fiscal-year end
    ends = set()
    for cd in data.values():
        for (s, e) in cd[0]:
            d = days(s, e)
            if 80 <= d <= 100 or 350 <= d <= 380:
                ends.add(e)
    quarters = []
    for end in sorted(ends, reverse=True):
        values, meta = {}, None
        for name, unit, concepts, cashflow in FIELDS:
            for c in concepts:
                cd = data.get((c, unit))
                r = quarter_from(cd, c, end, cashflow, name == "eps_dil") if cd else None
                if r:
                    values[name] = r[0]
                    if meta is None:
                        meta = r[1:]
                    break
        if not values:
            continue
        if "eps_dil" not in values:
            # full-year EPS exists but no direct Q4 value -> explicit null
            for c in FIELDS[9][2]:
                cd = data.get((c, "USD/shares"))
                if cd and any(e == end and 350 <= days(s, e) <= 380 for (s, e) in cd[0]):
                    values["eps_dil"] = {"v": None, "concept": None, "accn": None, "filed": None,
                                         "form": None, "derived": False, "v_first": None,
                                         "accn_first": None, "filed_first": None, "restated": False,
                                         "note": EPS_NOTE}
                    break
        quarters.append({"end": end, "start": meta[0], "fy": meta[1], "fp": meta[2], "values": values})
        if len(quarters) >= KEEP_QUARTERS:
            break
    return quarters


# ---------------------------------------------------------------- submissions -> events
def find_ex99(fetcher, cik_int, accn_nd, problems, accn):
    url = "https://www.sec.gov/Archives/edgar/data/%d/%s/index.json" % (cik_int, accn_nd)
    try:
        idx = fetcher.get_json(url)
    except NotFound:
        return None
    except Exception as e:
        problems.append("%s index.json: %s" % (accn, e))
        return None
    for it in (idx.get("directory") or {}).get("item") or []:
        n = it.get("name", "")
        low = n.lower()
        if low.endswith(".htm") and any(k in low for k in ("ex99", "991", "exhibit99")):
            return "https://www.sec.gov/Archives/edgar/data/%d/%s/%s" % (cik_int, accn_nd, n)
    return None


RELEASE_KEYS = re.compile(
    r"(total revenues?|revenues?|net sales|net income|net loss|diluted|earnings per share|EPS|gross margin|"
    r"operating (income|margin)|new orders|deliveries|backlog|guidance|outlook|expect)", re.I)


def parse_release(html, max_lines=60):
    """0-token digest of an 8-K Ex.99.1 press release: title + sentences/rows that carry numbers.
    Not an interpretation; the refresh step still checks the full text."""
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    t = re.sub(r"(?i)</(p|div|tr|li|h\d|br)\s*>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?i)</t[dh]>", " | ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t).replace("\xa0", " ")
    lines = [re.sub(r"\s+", " ", x).strip(" |") for x in t.split("\n")]
    lines = [x for x in lines if len(x) > 3]
    title = next((x for x in lines if re.search(r"report|result|announce", x, re.I) and len(x) < 200), lines[0] if lines else "")
    keep = []
    for x in lines:
        if re.search(r"[$%]|\d{1,3},\d{3}", x) and RELEASE_KEYS.search(x) and x not in keep:
            keep.append(x[:400])
        if len(keep) >= max_lines:
            break
    return {"title": title[:200], "lines": keep, "chars": len(t)}


def timing_of(accepted):
    """BMO / DURING / AMC from an acceptanceDateTime (UTC) in New York time."""
    if not accepted:
        return None
    try:
        t = dt.datetime.fromisoformat(accepted.replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        t = t.astimezone(ZoneInfo("America/New_York"))
    except ValueError:
        return None
    hm = (t.hour, t.minute)
    return "BMO" if hm < (9, 30) else ("AMC" if hm >= (16, 0) else "DURING")


def event_kind(form, items):
    """kind of a filing, or None if we do not track it"""
    its = [x.strip() for x in (items or "").split(",")]
    if form == "8-K":
        if "2.02" in its:
            return "release"
        return "other8k" if OTHER_8K_ITEMS & set(its) else None
    if form == "8-K/A":
        return "release_amend" if "2.02" in its else None
    return FORM_KIND.get(form)


def build_events(sub, cik_int, today, fetcher, old_events, problems):
    rec = ((sub.get("filings") or {}).get("recent")) or {}
    accns = rec.get("accessionNumber") or []
    n = len(accns)

    def col(name):
        v = rec.get(name) or []
        return v + [""] * (n - len(v))
    forms, filed, rep = col("form"), col("filingDate"), col("reportDate")
    items, prim, desc = col("items"), col("primaryDocument"), col("primaryDocDescription")
    acc = col("acceptanceDateTime")
    old = {e["accn"]: e for e in old_events}
    events = []
    for i in range(n):
        form = forms[i]
        if not filed[i] or (today - dt.date.fromisoformat(filed[i])).days > EVENT_DAYS:
            continue
        kind = event_kind(form, items[i])
        if not kind:
            continue
        accn = accns[i]
        nd = accn.replace("-", "")
        base = "https://www.sec.gov/Archives/edgar/data/%d/%s/" % (cik_int, nd)
        ex99 = None
        if kind in ("release", "release_amend"):
            ex99 = (old.get(accn) or {}).get("ex99_url") or find_ex99(fetcher, cik_int, nd, problems, accn)
        events.append({"form": form, "filed": filed[i], "report_date": rep[i] or None, "accn": accn,
                       "items": items[i] or None, "desc": desc[i] or None, "index_url": base,
                       "primary_url": base + prim[i] if prim[i] else None, "ex99_url": ex99,
                       "kind": kind, "accepted": acc[i] or None, "timing": timing_of(acc[i])})
    events.sort(key=lambda e: (e["filed"], e["accn"]), reverse=True)
    return events


def sanity_warnings(quarters):
    """warn on big revenue jumps and on fields that vanished in the latest quarter"""
    w = []
    for a, b in zip(quarters, quarters[1:]):  # a newer, b older
        ra, rb = a["values"].get("rev"), b["values"].get("rev")
        if ra and rb and ra["v"] is not None and rb["v"]:
            ch = (ra["v"] - rb["v"]) / abs(rb["v"])
            if abs(ch) > 0.40:
                w.append("WARN rev %+.0f%% %s vs %s" % (ch * 100, a["end"], b["end"]))
    if len(quarters) >= 2:
        miss = [k for k in quarters[1]["values"]
                if k != "eps_dil" and k not in quarters[0]["values"]]
        if miss:
            w.append("WARN missing in latest quarter %s (concept change?): %s" % (
                quarters[0]["end"], ",".join(sorted(miss))))
    return w


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tickers", default=",".join(DEFAULT_TICKERS))
    ap.add_argument("--fixtures", default=None, help="read SEC json from this dir instead of the network")
    ap.add_argument("--today", default=None, help="override today (YYYY-MM-DD), for tests")
    a = ap.parse_args()

    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(dt.timezone.utc).date()
    tickers = [t.strip().upper() for t in a.tickers.split(",") if t.strip()]
    fetcher = Fetcher(a.fixtures)
    problems_global = []
    ciks = resolve_ciks(tickers, a.out, fetcher, problems_global)

    all_events, report = [], []
    for tk in tickers:
        probs = []
        try:
            if tk not in ciks:
                report.append((tk, None, ["ticker not found in company_tickers.json"]))
                continue
            cik_int = ciks[tk]["cik"]
            cik10 = "%010d" % cik_int
            path = os.path.join(a.out, "data", tk + ".json")
            old = load(path, {})
            notes = []

            # filing events
            try:
                sub = fetcher.get_json("https://data.sec.gov/submissions/CIK%s.json" % cik10)
                events = build_events(sub, cik_int, today, fetcher, old.get("events", []), probs)
                name = sub.get("name") or ciks[tk].get("name", "")
            except Exception as e:
                probs.append("submissions: %s" % e)
                events, name = old.get("events", []), old.get("name") or ciks[tk].get("name", "")

            # quarterly financials
            try:
                facts = fetcher.get_json("https://data.sec.gov/api/xbrl/companyfacts/CIK%s.json" % cik10)
                quarters = build_quarters(facts)
                if not quarters:
                    notes.append("no us-gaap quarterly facts (foreign filer / IFRS?): use press release numbers")
            except NotFound:
                quarters = []
                notes.append("no companyfacts for this CIK")
            except Exception as e:
                probs.append("companyfacts: %s" % e)
                quarters = old.get("quarters", [])
            if not any(e["kind"] == "release" for e in events):
                notes.append("no 8-K Item 2.02 in the last %d days" % EVENT_DAYS)

            # newest source date (deterministic; wall-clock time lives only in last_run.txt)
            dates = [e["filed"] for e in events]
            for q in quarters:
                dates += [v["filed"] for v in q["values"].values() if v.get("filed")]
            doc = {"tk": tk, "cik": cik_int, "name": name, "fetched_at": max(dates) if dates else None,
                   "quarters": quarters, "events": events, "notes": sorted(notes)}
            dump(path, doc)
            for e in events:
                if e["kind"] == "release" and e.get("ex99_url"):
                    rp = os.path.join(a.out, "releases", "%s_%s.json" % (tk, e["accn"]))
                    if not os.path.exists(rp):
                        try:
                            dig = parse_release(fetcher.get_text(e["ex99_url"]))
                            dump(rp, dict(dig, tk=tk, accn=e["accn"], filed=e["filed"], url=e["ex99_url"]))
                        except Exception as ex:
                            probs.append("release text %s: %s" % (e["accn"], ex))
            for e in events:
                all_events.append(dict(e, tk=tk, id="%s:%s" % (tk, e["accn"])))
            report.append((tk, doc, probs))
        except Exception as e:  # never let one ticker kill the run
            report.append((tk, None, probs + ["unexpected: %r" % e]))

    all_events.sort(key=lambda e: (e["filed"], e["id"]), reverse=True)
    dump(os.path.join(a.out, "events.json"), all_events)

    # report.md
    lines = ["# SEC check report", ""]
    for tk, doc, probs in report:
        if doc is None:
            lines.append("- %s: NO DATA | problems: %s" % (tk, "; ".join(probs)))
            continue
        q = doc["quarters"][0] if doc["quarters"] else None
        rev = ((q or {}).get("values", {}).get("rev") or {}).get("v")
        eps = ((q or {}).get("values", {}).get("eps_dil") or {}).get("v")
        rel = [e["filed"] for e in doc["events"] if e["kind"] == "release"]
        p = probs + doc["notes"] + sanity_warnings(doc["quarters"])
        lines.append("- %s: latest quarter %s | rev %s | eps %s | latest release %s | problems: %s" % (
            tk, q["end"] if q else "-", ("%.2f M" % (rev / 1e6)) if rev is not None else "-",
            eps if eps is not None else "-", rel[0] if rel else "-", "; ".join(p) or "none"))
    for p in problems_global:
        lines.append("- GLOBAL: %s" % p)
    with open(os.path.join(a.out, "report.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")

    with open(os.path.join(a.out, "last_run.txt"), "w") as f:
        f.write(dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") + "\n")
    print("done: %d tickers, %d events" % (len(tickers), len(all_events)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
