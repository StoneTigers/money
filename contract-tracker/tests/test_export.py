import json
import shutil
from pathlib import Path

import pytest

from c2r.cli import main
from c2r.config import load_config
from c2r.export.bundle import ExportError, _check, build
from c2r.forecast.run import snapshot, walk
from c2r.review.base import ReviewService
from c2r.store.db import connect, rebuild
from c2r.store.ledger import Ledger
from c2r.timeutil import now_utc

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def real(tmp_path):
    """2026-12-22에 모은 RKLB 기록 사본. 검토 기록은 없다."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copytree(ROOT / "tests" / "fixtures" / "rklb_ledger", tmp_path / "ledger" / "RKLB")
    return tmp_path


def read(root, name, out="docs/data"):
    return json.loads((root / out / name).read_text(encoding="utf-8"))


def approve_baselines(root):
    assert main(["--root", str(root), "review", "baseline:RKLB:all", "--approve"]) == 0


def test_nothing_approved_means_no_forecast_but_queue_is_listed(real):
    assert main(["--root", str(real), "export"]) == 0
    d = read(real, "tickers/RKLB.json")
    assert d["forecast"] is None and d["no_forecast_reason"] and d["contracts"] == []
    assert read(real, "pending_queue.json")["count"] == 23
    assert not (real / "ledger/RKLB/forecasts.jsonl").exists()


def test_approved_baselines_give_forecast_that_adds_up_and_is_saved_once(real):
    approve_baselines(real)
    for _ in range(2):
        assert main(["--root", str(real), "export"]) == 0
    d = read(real, "tickers/RKLB.json")["forecast"]
    for s, total in d["range_usd"].items():
        assert sum(d["components_usd"][s].values()) == total
    assert len((real / "ledger/RKLB/forecasts.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    assert d["anchor_source"] == "GUIDANCE" and d["components_usd"]["base"]["anchor"] == 280_000_000
    # 스펙 3-5 표의 실제 숫자. 참고로 보여 주는 수주잔고 식이 공시로 손계산한 값과 같아야 한다
    con = connect(real / "data/c2r.sqlite")
    snap = snapshot(con, "RKLB")
    rows = [(r["fiscal_quarter"], r["forecast"]["reference"]["range"]["base"]) for r in walk(snap, load_config(real).scoring, now_utc())]
    con.close()
    assert [(r[0], round(r[1] / 1e6, 1)) for r in rows] == [("2025Q1", 133.4), ("2025Q2", 149.4), ("2025Q3", 144.3), ("2025Q4", 156.2),
                                                            ("2026Q1", 173.8), ("2026Q2", 216.9), ("2026Q3", 291.5)]


def test_queue_commands_really_work(real):
    approve_baselines(real)
    main(["--root", str(real), "export"])
    for item in read(real, "pending_queue.json")["items"]:
        args = item["cli_command"].split()[3:]
        assert main(["--root", str(real), *args]) == 0, item["cli_command"]
    assert main(["--root", str(real), "export"]) == 0
    assert read(real, "pending_queue.json")["count"] == 0


def test_preview_needs_its_own_folder_and_leaves_no_record(real, tmp_path):
    assert main(["--root", str(real), "export", "--include-pending"]) == 2
    assert not (real / "docs").exists()
    assert main(["--root", str(real), "export", "--include-pending", "--out", str(real / "preview")]) == 0
    assert read(real, "index.json", "preview")["is_preview"] is True
    assert not (real / "ledger/RKLB/forecasts.jsonl").exists()


def test_mismatched_total_is_refused(real):
    approve_baselines(real)
    cfg = load_config(real)
    led = Ledger(cfg.ledger_dir)
    con = connect(rebuild(cfg, led))
    files, *_ = build(con, cfg, led)
    con.close()
    files["tickers/RKLB.json"]["forecast"]["range_usd"]["base"] += 1
    with pytest.raises(ExportError):
        _check(files)


def test_live_record_before_results_is_scored(real):
    approve_baselines(real)
    led = Ledger(real / "ledger")
    row = {"forecast_key": "k", "ticker": "RKLB", "target_quarter": "2026Q3", "baseline_quarter": "2026Q2", "baseline_version": 2, "as_of_date": "2026-11-01T00:00:00Z",
           "run_type": "LIVE", "bear_usd": 240_000_000, "base_usd": 260_000_000, "bull_usd": 280_000_000, "comp_non_rpo": 0, "comp_backlog_draw": 0, "comp_new_contract": 0,
           "comp_haircut": 0, "comp_guidance": 0, "comp_calibration": 0, "components_json": {}, "draw_source": "RPO_12M", "guidance_mid": 257_500_000, "scoring_hash": "x", "flags": [],
           "recorded_at": "2026-11-01T00:00:00Z"}
    led.append("RKLB", "forecasts", [row, {**row, "forecast_key": "late", "base_usd": 267_834_000, "recorded_at": "2026-11-20T00:00:00Z"}])
    assert main(["--root", str(real), "export"]) == 0
    live = [h for h in read(real, "tickers/RKLB.json")["history"] if h["run_type"] == "LIVE"]
    assert [h["base"] for h in live] == [260_000_000]  # 실적이 나온 뒤에 적은 예측은 채점하지 않는다
    assert {c["run_type"] for c in read(real, "calibration_report.json")["tickers"]} == {"BACKTEST", "LIVE"}
