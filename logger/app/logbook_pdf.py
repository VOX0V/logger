"""PDF export of the logbook: two landscape Letter sheets per logbook page (left half, right half).

Each sheet keeps an empty gutter on the binding side (right for even pages, left for odd ones)
so that it can be punched. A blank page is added first so that pages end up face to face.
All settings are in the `pdf:` section of logbook_layout.yml (integer unit: 1 u = 0.01 in)."""
from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

from .logbook_grid import build, shade, visible

PDF_DEFAULTS = {
    "page_width_u": 1100,       # Letter paysage : 11 po
    "page_height_u": 850,       # 8,5 po
    "row_height_u": 22,         # height of ALL rows (37 rows = 814 u)
    "offset_top_u": 0,          # fine tuning of the table downwards (u); with center_vertical, 0 = exactly centred
    "center_vertical": True,    # table vertically centred on the page
    "blank_first_page": True,   # blank page 1 so that pages 2 and 3 end up face to face
    #  free strip on the binding side (PDF only, for punching): each sheet must total page_width_u
    "gutter_left_u": 29,        # free strip of the left sheet (outer margin included)
    "gutter_right_u": 38,       # free strip of the right sheet (outer margin included)
    "margin_outer_u": 2,        # margin left of the left sheet and right of the right sheet, so the outer line stays visible;
                                #  taken from the free strip of the same sheet: the total stays page_width_u
}
U = 0.01 * 72                   # 1 unit in points
PX = 0.75                       # 1 px (YAML heights and fonts) in points
def pdf_settings(layout):
    layout = layout or {}
    cfg = dict(PDF_DEFAULTS)
    cfg.update(layout.get("pdf") or {})
    cfg["row_height_u"] = int(round(float(layout.get("row_height_u", cfg["row_height_u"]))))
    margin = max(0, int(cfg["margin_outer_u"]))
    for side in ("left", "right"):
        gutter = max(0, int(cfg[f"gutter_{side}_u"]) - margin)
        cols = [{"key": f"c{i}", "u": int(round(float(c.get("width", 0))))} for i, c in enumerate(visible(layout, side))]
        edge, band = {"key": "margin", "u": margin}, {"key": "gutter", "u": gutter}
        cfg[f"{side}_columns_u"] = [edge, *cols, band] if side == "left" else [band, *cols, edge]
    return cfg


def _fit(text, width, font, size):
    """Text truncated with … if wider than the cell."""
    text = "" if text is None else str(text)
    avail = width - 3
    if stringWidth(text, font, size) <= avail:
        return text
    while text and stringWidth(text + "…", font, size) > avail:
        text = text[:-1]
    return text + "…" if text else ""


def _page_table(side, year, rows, summary, grand, layout, cfg, page_no, email):
    """Table of one sheet ('left' or 'right'); returns (Table, width in points, x offset)."""
    from .main import _hours1, _two          # late import: main imports this module
    st, ln = layout["styles"], layout["lines"]
    thick, thick_color = ln["pdf_thick_pt"], HexColor(ln["thick_color"])
    entries = cfg[f"{side}_columns_u"]
    if sum(int(e["u"]) for e in entries) != cfg["page_width_u"]:
        raise ValueError(f"PDF: the {side} sheet totals {sum(int(e['u']) for e in entries)} u instead of {cfg['page_width_u']} (gutter and margin included).")
    sheet = build(layout, side, year, rows, summary, grand, page_no, email, _hours1, _two)
    data = [e for e in entries if e["key"] not in ("gutter", "margin")]
    x0 = int(entries[0]["u"]) * U
    cw = [int(e["u"]) * U for e in data]
    n, total = len(cw), sheet["rows"]
    fs, hfs = float(st.get("font_size", 10)) * PX, float(st.get("header_font_size", 9)) * PX
    colour = lambda key, default: HexColor(st.get(key, default))
    backgrounds = {"group": colour("header_background", "#ffffff"), "year": colour("header_background", "#ffffff"),
                   "sub": colour("subgroup_background", "#d9d9d9"), "leaf": colour("leaf_background", "#eeeeee"),
                   "total": colour("total_background", "#eeeeee"), "label": colour("total_background", "#eeeeee"),
                   "grand": colour("subgroup_background", "#d9d9d9")}
    fonts = {"group": ("Helvetica-Bold", hfs), "year": ("Helvetica-Bold", hfs), "sub": ("Helvetica-Bold", hfs),
             "leaf": ("Helvetica", hfs), "data": ("Helvetica", fs), "total": ("Helvetica-Bold", fs),
             "label": ("Helvetica-BoldOblique", fs), "grand": ("Helvetica-Bold", 14 * PX), "footer": ("Helvetica-Bold", fs)}
    grid = [[""] * n for _ in range(total)]
    cmds = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("LEFTPADDING", (0, 0), (-1, -1), 1), ("RIGHTPADDING", (0, 0), (-1, -1), 1),
            ("INNERGRID", (0, 0), (-1, total - 2), ln["pdf_thin_pt"], colour("grid_color", "#777777"))]
    for cell in sheet["cells"]:
        r, c, cs, rs, kind = cell["r"], cell["c"], cell["cs"], cell["rs"], cell["k"]
        start, end = (c, r), (c + cs - 1, r + rs - 1)
        font, size = fonts[kind]
        width = sum(cw[c:c + cs])
        if kind in ("group", "year", "sub", "leaf"):          # long titles wrap, then shrink, instead of being cut
            lines = simpleSplit(cell["t"], font, size, width - 3) or [""]
            size = min(size, size * (width - 3) / max(1, max(stringWidth(x, font, size) for x in lines)))
            grid[r][c] = "\n".join(lines)
        else:
            grid[r][c] = _fit(cell["t"], width, font, size)
        cmds += [("SPAN", start, end), ("FONT", start, end, font, size), ("LEADING", start, end, size * 1.2), ("ALIGN", start, end, cell["a"].upper())]
        if kind in backgrounds:
            cmds.append(("BACKGROUND", start, end, backgrounds[kind]))
        elif kind == "data":
            block = shade(layout, r - sheet["head"])
            if block is not None:
                cmds.append(("BACKGROUND", start, end, HexColor(st["data_blocks"][block].get("color", "#ffffff"))))
    cmds.append(("BOX", (0, 0), (-1, -1), thick, thick_color))
    for r in (sheet["head"], sheet["foot"], total - 1):
        cmds.append(("LINEABOVE", (0, r), (-1, r), thick, thick_color))
    for c in sheet["separators"]:
        cmds.append(("LINEBEFORE", (c, 0), (c, total - 2), thick, thick_color))
    rh = int(cfg["row_height_u"])
    if rh * total > cfg["page_height_u"] - int(cfg["offset_top_u"]):
        raise ValueError(f"PDF: {total} rows of {rh} u exceed the page height ({cfg['page_height_u']} u).")
    t = Table(grid, colWidths=cw, rowHeights=[rh * U] * total)
    t.setStyle(TableStyle(cmds))
    return t, sum(cw), x0


def build_logbook_pdf(ctx, years, email=""):
    """PDF of the requested years. ctx: context of main._logbook_context(). Returns the PDF bytes."""
    layout = ctx["layout"]
    cfg = pdf_settings(layout)
    W, H = cfg["page_width_u"] * U, cfg["page_height_u"] * U
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(str(layout.get("title", "Logbook")))
    if cfg.get("blank_first_page", True):
        c.showPage()
    for y in years:
        for idx, rows in enumerate(ctx["year_pages"][y]):
            summary = ctx["year_summaries"][y][idx] if ctx["year_summaries"].get(y) else []
            grand = ctx["year_grand"][y][idx]
            number = (ctx["year_page_offset"][y] + idx) * 2 + int(layout.get("first_page_number", 2))
            for side, page_no in (("left", number), ("right", number + 1)):
                table, tw, x0 = _page_table(side, y, rows, summary, grand, layout, cfg, page_no, email)
                _, th = table.wrapOn(c, tw, H)
                top = ((H - th) / 2 if cfg.get("center_vertical", True) else 0) + cfg["offset_top_u"] * U      # centred on the page height
                table.drawOn(c, x0, H - top - th)
                c.showPage()
    c.save()
    return buf.getvalue()
