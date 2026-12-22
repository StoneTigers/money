"""SEC EDGAR 공시 목록, 첨부 문서 목록, HTML 본문 추출."""
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser

from .http import NotFound

SUBMISSIONS_URL = "https://data.sec.gov/submissions/"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/"
SUBMISSIONS_TTL = 300

# 보도자료 첨부(Exhibit 99)로 흔히 쓰는 파일 이름
EX99_NAME = re.compile(r"ex[-_.]?99|exhibit[-_.]?99|(?<![0-9])99[-_.]?[1-9](?![0-9])|xex99|earnings[-_]?(release|press)|press[-_]?release",
                       re.I)


@dataclass(frozen=True)
class Filing:
    ticker: str
    cik: str
    accession: str
    form: str
    items: tuple[str, ...]
    filed: str
    accepted: str
    report_date: str
    primary_doc: str
    base_url: str

    @property
    def primary_url(self):
        return self.base_url + self.primary_doc


def _utc(value, filed):
    """acceptanceDateTime(접수 시각)을 'YYYY-MM-DDTHH:MM:SSZ'로 바꾼다.

    값이 없으면 그날 뉴욕 밤 23:59:59에 해당하는 늦은 시각을 쓴다(미리 안 것으로 치지 않게).
    """
    if value:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    from datetime import date, timedelta
    return (date.fromisoformat(filed) + timedelta(days=1)).isoformat() + "T04:59:59Z"


def _rows(block, ticker, cik10, since, forms):
    """열 단위로 된 공시 표를 Filing 목록으로 바꾼다."""
    accns = block.get("accessionNumber") or []

    def col(name):
        values = block.get(name) or []
        return values + [""] * (len(accns) - len(values))

    form, filed, accepted = col("form"), col("filingDate"), col("acceptanceDateTime")
    items, report, primary = col("items"), col("reportDate"), col("primaryDocument")
    for i, accn in enumerate(accns):
        if form[i] not in forms or filed[i] < since:
            continue
        yield Filing(
            ticker=ticker, cik=cik10, accession=accn, form=form[i],
            items=tuple(x.strip() for x in items[i].split(",") if x.strip()),
            filed=filed[i], accepted=_utc(accepted[i], filed[i]), report_date=report[i],
            primary_doc=primary[i],
            base_url="%s%d/%s/" % (ARCHIVES_URL, int(cik10), accn.replace("-", "")))


def list_filings(client, ticker, cik, since, forms):
    """since 이후의 공시를 최신순으로 돌려준다."""
    cik10 = "%010d" % int(cik)
    forms = set(forms)
    data = client.get_json(SUBMISSIONS_URL + "CIK%s.json" % cik10, ttl=SUBMISSIONS_TTL)
    filings = data.get("filings") or {}
    found = {f.accession: f for f in _rows(filings.get("recent") or {}, ticker, cik10, since, forms)}
    # 'recent'에 없는 오래된 공시는 별도 파일에 나뉘어 있다.
    for extra in filings.get("files") or []:
        if extra.get("filingTo", "9999-12-31") < since:
            continue
        block = client.get_json(SUBMISSIONS_URL + extra["name"], ttl=SUBMISSIONS_TTL)
        for f in _rows(block, ticker, cik10, since, forms):
            found.setdefault(f.accession, f)
    return sorted(found.values(), key=lambda f: (f.accepted, f.accession), reverse=True)


def list_documents(client, filing):
    """공시 폴더의 파일 목록. kind는 PRIMARY(본문), EX99(보도자료), OTHER."""
    index = client.get_json(filing.base_url + "index.json")
    docs = []
    for item in (index.get("directory") or {}).get("item") or []:
        name = item.get("name", "")
        if not name:
            continue
        if name == filing.primary_doc:
            kind = "PRIMARY"
        elif name.lower().endswith((".htm", ".html", ".txt")) and EX99_NAME.search(name):
            kind = "EX99"
        else:
            kind = "OTHER"
        docs.append({"name": name, "url": filing.base_url + name, "kind": kind})
    # 실적 발표인데 파일 이름으로 못 찾으면, 서류 목차에 적힌 종류(EX-99.x)를 본다.
    if "2.02" in filing.items and not any(d["kind"] == "EX99" for d in docs):
        types = _document_types(client, filing)
        for d in docs:
            if d["kind"] == "OTHER" and types.get(d["name"], "").startswith("EX-99"):
                d["kind"] = "EX99"
    return docs


def _document_types(client, filing):
    """목차 페이지({접수번호}-index.htm)에서 파일 이름 -> 종류."""
    try:
        page = client.get_text(filing.base_url + filing.accession + "-index.htm")
    except NotFound:
        return {}
    types = {}
    for row in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", page):
        link = re.search(r'href="[^"]*/([^"/]+\.(?:htm|html|txt))"', row, re.I)
        kind = re.search(r">\s*(EX-[0-9.]+)\s*<", row)
        if link and kind:
            types[link.group(1)] = kind.group(1)
    return types


_BLOCK = {"p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol",
          "section", "title", "br"}
_SKIP = {"script", "style", "ix:header"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.skip = 0
        self.cell = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip += 1
        elif tag in ("td", "th"):
            self.cell += 1
        elif tag == "tr":
            self.cell = 0
            self.out.append("\n")
        elif tag in _BLOCK:
            # 표 칸 안의 문단 나눔은 줄을 끊지 않는다(한 행은 한 줄).
            self.out.append(" " if self.cell else "\n")

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self.out.append(" " if self.cell else "\n")

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th"):
            self.cell = max(0, self.cell - 1)
            self.out.append("\x00")
        elif tag in ("tr", "table"):
            self.cell = 0
            self.out.append("\n")
        elif tag in _BLOCK:
            self.out.append(" " if self.cell else "\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(re.sub(r"[\r\n\t\x00]+", " ", data))


def html_to_text(html):
    """문단과 표 행의 줄바꿈을 유지한 일반 글자로 바꾼다. 표의 칸은 ' | '로 나눈다."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    text = "".join(parser.out).replace("\xa0", " ").replace("\u200b", "")
    lines = []
    for line in text.split("\n"):
        cells = [re.sub(r"\s+", " ", c).strip() for c in line.split("\x00")]
        line = " | ".join(c for c in cells if c)
        if line:
            lines.append(line)
    return "\n".join(lines)
