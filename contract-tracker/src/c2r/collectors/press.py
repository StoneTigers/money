"""회사 IR 보도자료 피드(RSS 2.0, Atom: 새 글 목록을 담은 XML) 읽기."""
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

_ATOM = "{http://www.w3.org/2005/Atom}"


def _utc(value):
    """RSS(RFC 822)나 Atom(ISO 8601) 시각을 UTC 문자열로. 읽지 못하면 None."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            # 날짜만 있으면 그날 뉴욕 밤으로 늦춰 잡는다(미리 안 것으로 치지 않게).
            day = datetime.fromisoformat(value) + timedelta(days=1)
            return day.strftime("%Y-%m-%dT04:59:59Z")
        if re.match(r"\d{4}-\d{2}-\d{2}", value):
            t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            t = parsedate_to_datetime(value)
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, IndexError):
        return None


def _text(node, *names):
    for name in names:
        child = node.find(name)
        if child is not None:
            value = "".join(child.itertext()).strip()
            if value:
                return value
    return ""


def parse_feed(xml_bytes):
    """[{title, url, published, summary, guid}]. 제목이나 링크가 없는 항목은 건너뛴다.

    DOCTYPE/ENTITY 선언이 든 XML은 악용될 수 있어 거부한다(ValueError).
    """
    probe = xml_bytes.replace(b"\x00", b"").upper()  # UTF-16으로 숨긴 선언도 잡는다
    if b"<!DOCTYPE" in probe or b"<!ENTITY" in probe:
        raise ValueError("DOCTYPE/ENTITY가 든 XML은 읽지 않습니다")
    try:
        root = ET.fromstring(xml_bytes.strip())
    except (ET.ParseError, LookupError) as e:
        raise ValueError("피드 XML을 읽을 수 없습니다: %s" % e) from None
    items = []
    for node in list(root.iter("item")) + list(root.iter(_ATOM + "entry")):
        atom = node.tag == _ATOM + "entry"
        if atom:
            url = ""
            for link in node.findall(_ATOM + "link"):
                if link.get("rel", "alternate") == "alternate" and link.get("href"):
                    url = link.get("href").strip()
                    break
            title = _text(node, _ATOM + "title")
            published = _utc(_text(node, _ATOM + "published", _ATOM + "updated"))
            summary = _text(node, _ATOM + "summary", _ATOM + "content")
            guid = _text(node, _ATOM + "id")
        else:
            url = _text(node, "link")
            title = _text(node, "title")
            published = _utc(_text(node, "pubDate", "{http://purl.org/dc/elements/1.1/}date"))
            summary = _text(node, "description")
            guid = _text(node, "guid")
        if not url and guid.startswith("http"):
            url = guid
        if not title or not url.startswith(("http://", "https://")):
            continue
        items.append({"title": title, "url": url, "published": published,
                      "summary": summary, "guid": guid or url})
    return items


def fetch_feed(client, url):
    return parse_feed(client.get(url, ttl=300))
