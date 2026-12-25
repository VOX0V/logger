"""One description of a logbook page, built from logbook_layout.yml, rendered by the web page and the PDF."""

HEADER_ROWS = 4


def visible(layout, side):
    return [c for c in layout["columns"] if not c.get("hidden") and c.get("side", "left") == side]


def build(layout, side, year, rows, summary, grand, page_no, email, fmt, two):
    cols = visible(layout, side)
    n, per_page, groups, labels = len(cols), int(layout["rows_per_page"]), layout.get("groups", {}), layout.get("labels", {})
    total = HEADER_ROWS + per_page + 4
    cells = []

    def add(r, c, text="", cs=1, rs=1, kind="data", align="center"):
        if cs > 0 and c < n:
            cells.append(dict(r=r, c=c, cs=min(cs, n - c), rs=rs, t=str(text), k=kind, a=align))

    def runs(key):
        i = 0
        while i < n:
            j = i + 1
            while j < n and key(cols[j]) == key(cols[i]):
                j += 1
            yield i, j - i, cols[i]
            i = j

    separators = []
    for i, size, c in runs(lambda c: c["group"]):
        g = groups.get(c["group"], {})
        rows_used = int(g.get("title_rows", 2))
        add(0, i, g.get("title", c["group"]), size, rows_used, "group")
        if g.get("separator"):
            separators.append(i)
        if g.get("show_year"):
            add(rows_used, i, year, size, HEADER_ROWS - 1 - rows_used, "year")
    for i, size, c in runs(lambda c: (c["group"], c.get("subgroup"))):
        if c.get("subgroup"):
            add(2, i, c["subgroup"], size, 1, "sub")
    for i, c in enumerate(cols):
        g = groups.get(c["group"], {})
        tall = not c.get("subgroup") and not g.get("show_year") and int(g.get("title_rows", 2)) == 2
        add(2 if tall else 3, i, c.get("label", ""), 1, 2 if tall else 1, "sub" if tall else "leaf")

    for r in range(per_page):
        row = rows[r] if r < len(rows) else {}
        for i, c in enumerate(cols):
            v = row.get(c["key"], "")
            if c.get("grand_total") is not None or c.get("side") == "right" or "decimals" in c:
                v = fmt(v, c.get("decimals", 1))
            elif c.get("format") == "two":
                v = two(v)
            add(HEADER_ROWS + r, i, "" if v is None else v)

    months = labels.get("months", [])

    def long_date(row):
        try:
            return f"{int(row['day'])} {months[int(row['month']) - 1]} {int(row['year'])}"
        except (KeyError, TypeError, ValueError, IndexError):
            return ""

    first, last = (long_date(rows[0]), long_date(rows[-1])) if rows else ("", "")
    t0 = HEADER_ROWS + per_page
    label_col = next((i for i, c in enumerate(cols) if c["key"] == "remarks"), None)
    for j, key in enumerate(("page_totals", "forwarded", "to_date")):
        s = summary[j] if j < len(summary) else {}
        if label_col is not None:
            add(t0 + j, label_col, labels.get(key, key), kind="label")
        for i, c in enumerate(cols):
            if i != label_col and (label_col is None or i > label_col):
                add(t0 + j, i, fmt(s.get(c["key"], 0), c.get("decimals", 1)), kind="total")
    if label_col is not None:
        tb = layout.get("totals_block", {})
        a, b = int(tb.get("blank", 3)), int(tb.get("date", 2))
        g = max(0, label_col - a - b)
        add(t0, 0, "", a, 2, "total"); add(t0, a, last, b, 2, "total"); add(t0, a + b, labels.get("grand_total", ""), g, 2, "grand")
        add(t0 + 2, 0, labels.get("signature", ""), a, kind="total"); add(t0 + 2, a, labels.get("date", ""), b, kind="total")
        add(t0 + 2, a + b, fmt(grand, 1), g, kind="grand")

    values = {"{page}": page_no, "{first_date}": first, "{last_date}": last, "{email}": email or ""}
    pos = 0
    for item in (layout.get("footer", {}).get(side) or []):
        span = int(item.get("span", 1)) or n - pos
        text = str(item.get("text", ""))
        for k, v in values.items():
            text = text.replace(k, str(v))
        add(total - 1, pos, text, span, 1, "footer", item.get("align", "center"))
        pos += span
    if 0 < pos < n:
        add(total - 1, pos, "", n - pos, 1, "footer")
    for cell in cells:
        cell["sep"] = cell["c"] in separators
    return dict(widths=[float(c.get("width", 0)) for c in cols], cells=cells, rows=total, separators=separators)


def web_page(layout, year, rows, summary, grand, page_no, email, fmt, two):
    """Left and right sheets side by side, one list of cells per table row."""
    left = build(layout, "left", year, rows, summary, grand, page_no, email, fmt, two)
    right = build(layout, "right", year, rows, summary, grand, page_no + 1, email, fmt, two)
    lines = [[] for _ in range(left["rows"])]
    for sheet in (left, right):
        if sheet is right:
            lines[0].append(dict(k="gap"))
            for line in lines[1:]:
                line.append(dict(k="gap"))
        for cell in sorted(sheet["cells"], key=lambda x: (x["r"], x["c"])):
            r = cell["r"]
            data = HEADER_ROWS <= r < sheet["rows"] - 4
            lines[r].append(dict(cell, left=cell["c"] == 0 and cell["k"] != "footer",
                                 right=cell["c"] + cell["cs"] == len(sheet["widths"]) and cell["k"] != "footer",
                                 top=r in (0, HEADER_ROWS, sheet["rows"] - 4, sheet["rows"] - 1),
                                 shade=shade(layout, r - HEADER_ROWS) if data else None))
    return dict(widths=left["widths"] + [float(layout.get("web_gap_u", 10))] + right["widths"], lines=lines)


def shade(layout, i):
    """Index of the colour block of data row i, or None for a white row."""
    st = layout["styles"]
    blocks = st.get("data_blocks") or []
    if not blocks or (st.get("alternate_white", True) and i % 2):
        return None
    size = int(blocks[0].get("rows", 10)) or 10
    return (i // size) % len(blocks)
