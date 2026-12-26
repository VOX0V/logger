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


def test_report_settings_of_the_user_override_the_defaults(app, admin):
    from app.config import load_reports, reports_path
    with app.app_context():
        load_reports("admin")
        reports_path("admin").write_text("title: My report\nfilters: {require_time: false}\n", encoding="utf-8")
        cfg = load_reports("admin")
    assert cfg["title"] == "My report"
    assert cfg["filters"]["require_time"] is False and cfg["filters"]["date_field"] == "date"


def test_logbook_header_labels_keep_line_breaks():
    from app.logbook_grid import build
    layout = yaml.safe_load((DEFAULTS / "logbook_layout.yml").read_text(encoding="utf-8"))
    sheet = build(layout, "right", "2026", [], [], 0, 3, "", lambda value, decimals=1: str(value), str)
    assert any(cell["t"] == "Day and\nNight" for cell in sheet["cells"])
