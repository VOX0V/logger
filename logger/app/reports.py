"""Monthly flight report (PDF) for a chosen month, year and aircraft type (or all types), built from the logbook database.
Adapted from generer_reports.py of the earlier Excel-based application."""
import io
import re
import sqlite3
from collections import defaultdict
from datetime import date
from xml.sax.saxutils import escape

from flask import Blueprint, Response, flash, g, redirect, render_template, request, url_for
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib import pagesizes
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .auth import login_required
from . import fields as efields
from .config import load_reports
from .db import logbook_connect

reports_bp = Blueprint("reports", __name__, url_prefix="/reports")

def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def text(v):
    return "" if v is None else str(v).strip()


def fill(template, **values):
    for k, v in values.items():
        template = template.replace("{" + k + "}", str(v))
    return template


def date_parts(cfg, d):
    return dict(dd=f"{d.day:02d}", mm=f"{d.month:02d}", yy=str(d.year)[2:], year=d.year, month=cfg["months"][d.month - 1])


def total_of(cfg, row, names):
    """Sum of fields; a name of the "sums" section stands for its list of fields."""
    return sum(num(row.get(f)) for n in names for f in cfg["sums"].get(n, [n]))


def filename_for(cfg, year, month, type_code=""):
    safe = re.sub(r"[^A-Za-z0-9_-]", "", type_code) or "ALL"
    name = fill(cfg["filename"], type=safe, **date_parts(cfg, date(year, month, 1)))
    return re.sub(r"[^A-Za-z0-9_.-]", "", name) or "report.pdf"


def collect_flights(cfg, rows, type_code="", today=None):
    """Flights grouped by (year, month), for one aircraft type or all types ("")."""
    today, type_code, flt = today or date.today(), type_code.strip().upper(), cfg["filters"]
    by_month = defaultdict(list)
    for r in rows:
        if type_code and text(r.get(flt["type_field"])).upper() != type_code:
            continue
        try:
            d = date.fromisoformat(text(r.get(flt["date_field"]))[:10])
        except ValueError:
            continue
        if flt["exclude_future"] and d > today:
            continue
        day, night = total_of(cfg, r, ["time_day"]), total_of(cfg, r, ["time_night"])
        if flt["require_time"] and day + night <= 0:
            continue
        rule = cfg["day_night"]
        is_night = night > 0 and (rule["night_when"] == "any" or day == 0 or night >= day)
        values = {}
        for c in cfg["columns"]:
            if "sum" in c:
                values[c["key"]] = total_of(cfg, r, c["sum"])
            elif c.get("special") == "date":
                values[c["key"]] = fill(cfg["date_format"], **date_parts(cfg, d))
            elif c.get("special") == "day_night":
                values[c["key"]] = rule["night"] if is_night else rule["day"]
            else:
                values[c["key"]] = re.sub(r"\s+", " ", text(r.get(c.get("field"))))
        by_month[(d.year, d.month)].append(dict(values=values, night=is_night, sort=(d, r.get("technical_work_id") or 0)))
    return by_month


def scope_flights(by_month, year, month, scope):
    keep = {"month": lambda k: k == (year, month), "year": lambda k: k[0] == year and k <= (year, month),
            "all": lambda k: k <= (year, month)}[scope]
    return [v for k, vols in by_month.items() if keep(k) for v in vols]


def build_monthly_pdf(cfg, year, month, type_label, by_month, profile):
    st, page, cols = cfg["style"], cfg["page"], cfg["columns"]
    raw = cfg.get("lines") or {}
    ln = {k: num(raw[k]) if 0 <= num(raw.get(k, -1)) <= 10 and raw.get(k) is not None else d
          for k, d in (("header_pt", 1.2), ("grid_pt", 0.3), ("box_pt", 0.5), ("block_pt", 0.8))}
    colour = lambda k: colors.HexColor(st[k])
    align = {"left": TA_LEFT, "center": TA_CENTER, "right": TA_RIGHT}

    def para(value, where="left", bold=False, size=None):
        style = ParagraphStyle("r", fontName=st["font_bold" if bold else "font"], fontSize=size or st["font_size"],
                               leading=st["leading"], textColor=colour("text"), alignment=align[where])
        return Paragraph(escape(str(value)).replace("  ", "&nbsp; "), style)

    def shown(c, value):
        return f"{value:.{int(c.get('decimals', 1))}f}" if "sum" in c else value

    size = getattr(pagesizes, str(page["size"]).upper())
    if page["landscape"]:
        size = pagesizes.landscape(size)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=size, **{f"{s}Margin": page[f"margin_{s}_cm"] * cm for s in ("left", "right", "top", "bottom")})
    name = ", ".join(p.upper() for p in (profile.get("pilot_name"), profile.get("first_name")) if p)
    title = fill(cfg["title"], type=type_label, pilot=name, employee_number=profile.get("employee_number") or "",
                 **date_parts(cfg, date(year, month, 1)))
    vols = sorted(by_month[(year, month)], key=lambda v: v["sort"])
    data = [[para(c.get("title", ""), c.get("align", "left"), True) for c in cols]]
    data += [[para(shown(c, v["values"][c["key"]]), c.get("align", "left")) for c in cols] for v in vols]
    totals = cfg["totals"]
    for item in totals["rows"]:
        flights = scope_flights(by_month, year, month, item["scope"])
        line = []
        for c in cols:
            if "sum" in c:
                value, where = shown(c, sum(v["values"][c["key"]] for v in flights)), c.get("align", "right")
            elif c["key"] == totals["label_column"]:
                value, where = fill(item["label"], year=year), "right"
            elif c["key"] == totals["count_column"]:
                value, where = fill(totals["count_text"], count=len(flights)), "left"
            else:
                value, where = "", "left"
            line.append(para(value, where, True))
        data.append(line)
    n = len(totals["rows"])
    spans, at = [], next((i for i, c in enumerate(cols) if c["key"] == totals["label_column"]), 0)
    first_sum = next((i for i, c in enumerate(cols) if "sum" in c), len(cols))
    if 0 < at < first_sum:          # the label uses the empty cells at its left, so that it stays on one line
        for row in range(len(data) - n, len(data)):
            data[row][0], data[row][at] = data[row][at], data[row][0]
            spans.append(("SPAN", (0, row), (at, row)))
    style = [("BACKGROUND", (0, 0), (-1, 0), colour("header")), ("LINEBELOW", (0, 0), (-1, 0), ln["header_pt"], colour("text")),
             ("INNERGRID", (0, 0), (-1, -1), ln["grid_pt"], colour("grid")), ("BOX", (0, 0), (-1, -1), ln["box_pt"], colour("border")),
             ("TOPPADDING", (0, 0), (-1, -1), st["padding_y"]), ("BOTTOMPADDING", (0, 0), (-1, -1), st["padding_y"]),
             ("LEFTPADDING", (0, 0), (-1, -1), st["padding_x"]), ("RIGHTPADDING", (0, 0), (-1, -1), st["padding_x"]),
             ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
    style += spans
    if n:
        style.append(("LINEABOVE", (0, -n), (-1, -n), ln["header_pt"], colour("text")))
    for i, v in enumerate(vols):
        key = ("night" if v["night"] else "day") + ("_alternate" if i % 2 == 0 else "")
        style.append(("BACKGROUND", (0, i + 1), (-1, i + 1), colour(key)))
        if st["line_every"] and (i + 1) % st["line_every"] == 0:
            style.append(("LINEBELOW", (0, i + 1), (-1, i + 1), ln["block_pt"], colour("border")))
    table = Table(data, colWidths=[c["width_cm"] * cm for c in cols], repeatRows=1)
    table.setStyle(TableStyle(style))
    doc.build([para(title, bold=True, size=st["title_size"]), Spacer(1, 5), table])
    return buf.getvalue()


def _load_rows():
    try:
        conn = logbook_connect()
        conn.row_factory = sqlite3.Row
        rows = efields.work_rows(conn)
        conn.close()
    except sqlite3.Error:
        rows = []
    return rows


def _profile():
    from .converter import catalog
    return catalog.load_profile(g.username)


def _int_arg(name, default=None):
    try:
        return int(request.args.get(name, ""))
    except ValueError:
        return default


@reports_bp.route("/")
@login_required
def index():
    from .refdata import list_logbook_types
    rows, cfg = _load_rows(), load_reports()
    by_month = collect_flights(cfg, rows)
    types = {text(t["code"]).upper(): text(t["code"]) for t in list_logbook_types()}
    types.update({text(r.get("aircraft_type")).upper(): text(r.get("aircraft_type")).upper() for r in rows if text(r.get("aircraft_type"))})
    latest = max(by_month) if by_month else (date.today().year, date.today().month)
    return render_template("reports.html", years=sorted({a for a, _ in by_month}, reverse=True),
                           months=list(enumerate(cfg["months_long"], 1)), types=[types[k] for k in sorted(types)],
                           sel_year=_int_arg("year", latest[0]), sel_month=_int_arg("month", latest[1]),
                           sel_type=request.args.get("type", "all").strip().upper() or "ALL", total=sum(len(v) for v in by_month.values()))


@reports_bp.route("/pdf")
@login_required
def pdf():
    year, month = _int_arg("year"), _int_arg("month")
    if not year or month not in range(1, 13):
        flash("Choose a month and a year.")
        return redirect(url_for("reports.index"))
    raw_type = request.args.get("type", "all").strip()
    type_code = "" if raw_type.lower() == "all" else raw_type.upper()
    back = redirect(url_for("reports.index", year=year, month=month, type=raw_type or "all"))
    try:
        cfg = load_reports()
        by_month = collect_flights(cfg, _load_rows(), type_code)
        if not by_month.get((year, month)):
            flash(f"No flights in {cfg['months_long'][month - 1]} {year} for {type_code or 'all types'}.")
            return back
        out = build_monthly_pdf(cfg, year, month, type_code or cfg["all_types_label"], by_month, _profile())
        name = filename_for(cfg, year, month, type_code)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        flash(f"Error in the report settings (reports.yml): {exc}")
        return back
    return Response(out, mimetype="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})
