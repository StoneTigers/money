"""화면(docs/index.html)이 자료가 낼 수 있는 값을 모두 한글로 풀어 주는지, 바깥 자원을 부르지 않는지 본다."""
import json
import re
from pathlib import Path

import pytest

from c2r.export import bundle

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
SCHEMA = (ROOT / "src" / "c2r" / "store" / "schema.sql").read_text(encoding="utf-8")
LABELS = json.loads(re.search(r'<script type="application/json" id="labels">(.*?)</script>', PAGE, re.S).group(1))


def allowed(table, column):
    """schema.sql의 CHECK (column IN (...))에 적힌 값."""
    body = re.search(rf"CREATE TABLE {table} \((.*?)\n\);", SCHEMA, re.S).group(1)
    found = re.search(rf"CHECK \({column} IN \(([^)]*)\)\)", body)
    return [v.strip().strip("'") for v in found.group(1).split(",")]


@pytest.mark.parametrize("group,table,column", [
    ("stage", "contracts", "stage"), ("tier", "contracts", "tier"), ("amount_type", "contracts", "amount_type"), ("can_cancel", "contracts", "can_cancel"),
    ("amount_type", "contract_events", "amount_type"), ("event_class", "contract_events", "event_class"), ("event_type", "contract_events", "event_type"),
    ("component", "quarter_allocations", "component"), ("draw_source", "forecasts", "draw_source"), ("run_type", "forecasts", "run_type"),
    ("capital_kind", "capital_events", "kind"), ("source_type", "source_documents", "source_type")])
def test_every_schema_value_has_a_label(group, table, column):
    assert set(allowed(table, column)) <= set(LABELS[group])


def test_every_flag_has_a_label():
    code = "".join((ROOT / "src" / "c2r" / p).read_text(encoding="utf-8") for p in ("forecast/engine.py", "forecast/run.py", "export/bundle.py"))
    flags = set(re.findall(r'flags(?:"\])?\.append\("([A-Z0-9_]+)"\)', code))
    flags |= set(re.findall(r'\["(NO_[A-Z_]+)"\]', code))
    flags |= {f"P12_{how}" for how in ("CARRIED", "LEARNED", "DEFAULT")}  # f"P12_{how}"로 만든다
    assert {"LOW_DATA", "GUIDANCE_GAP", "M_AND_A", "M_AND_A_PENDING", "NO_GUIDANCE", "NO_FORECAST", "BACKLOG_USED", "NO_RPO"} <= flags
    assert flags <= set(LABELS["flag"])


def test_anchor_sources_have_labels():
    assert {"GUIDANCE", "LAST_QUARTER"} <= set(LABELS["anchor_source"])


def test_no_external_resources():
    assert not re.search(r"<(script|link|img|iframe)[^>]*\s(src|href)\s*=\s*[\"']?(https?:)?//", PAGE, re.I)
    assert not re.search(r"@import|url\(\s*[\"']?(https?:)?//|@font-face", PAGE, re.I)
    assert re.findall(r"fetch\(([^,)]*)", PAGE) == ['"data/" + path']


def test_supported_schema_major_matches_export():
    assert re.search(r'const SUPPORTED_MAJOR = "(\d+)"', PAGE).group(1) == bundle.VERSION.split(".")[0]
