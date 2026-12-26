from datetime import date
from pathlib import Path

import yaml

DEFAULTS = Path(__file__).resolve().parent.parent / "defaults"


def test_report_counts_no_landing_when_there_is_none():
    from app.reports import collect_flights
    cfg = yaml.safe_load((DEFAULTS / "reports.yml").read_text(encoding="utf-8"))
    rows = [{"date": "2026-01-06", "multi_engine_copi_day": 1.3}]
    flight = collect_flights(cfg, rows, today=date(2026, 12, 31))[(2026, 1)][0]
    assert flight["values"]["ldg"] == 0 and flight["values"]["time"] == 1.3


def test_each_logbook_sheet_fills_the_page_width():
    layout = yaml.safe_load((DEFAULTS / "logbook_layout.yml").read_text(encoding="utf-8"))
    for side in ("left", "right"):
        width = sum(c["width"] for c in layout["columns"] if c["side"] == side and not c.get("hidden"))
        assert width + layout["pdf"][f"gutter_{side}_u"] == layout["pdf"]["page_width_u"]
