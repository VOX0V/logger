"""One description of a logbook page, built from logbook_layout.yml, rendered by the web page and the PDF."""



def header_rows(layout):
    return int((layout.get("header") or {}).get("rows", 4))


def visible(layout, side):
    return [c for c in layout["columns"] if not c.get("hidden") and c.get("side", "left") == side]


def build(layout, side, year, rows, summary, grand, page_no, email, fmt, two):
    cols = visible(layout, side)
    n, per_page, groups, labels = len(cols), int(layout["rows_per_page"]), layout.get("groups", {}), layout.get("labels", {})
    head, sub_rows = header_rows(layout), int((layout.get("header") or {}).get("subgroup_rows", 1))
    summ = layout.get("summary") or {}
    total_rows = summ.get("rows") or []
    total = head + per_page + len(total_rows) + 1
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
        rows_used = int(g.get("title_rows", 2))
        add(0, i, g.get("title", c["group"]), size, rows_used, "group")
        if g.get("separator"):
            separators.append(i)
        if g.get("show_year"):
            add(rows_used, i, year, size, max(1, head - 1 - rows_used), "year")
    for i, size, c in runs(lambda c: (c["group"], c.get("subgroup"))):
        if c.get("subgroup"):
            add(int(groups.get(c["group"], {}).get("title_rows", 2)), i, c["subgroup"], size, sub_rows, "sub")
    for i, c in enumerate(cols):
        g = groups.get(c["group"], {})
        start = head - 1 if g.get("show_year") else int(g.get("title_rows", 2)) + (sub_rows if c.get("subgroup") else 0)
        start = min(start, head - 1)
        add(start, i, c.get("label", ""), 1, head - start, "sub" if head - start > 1 else "leaf")

    for r in range(per_page):
        row = rows[r] if r < len(rows) else {}
        for i, c in enumerate(cols):
            v = row.get(c["key"], "")
            if c.get("grand_total") is not None or c.get("side") == "right" or "decimals" in c:
                v = fmt(v, c.get("decimals", 1))
            elif c.get("format") == "two":
                v = two(v)
            add(head + r, i, "" if v is None else v)

    months = labels.get(f"months_{side}") or labels.get("months", [])

    def long_date(row):
        try:
            return f"{int(row['day'])} {months[int(row['month']) - 1]} {int(row['year'])}"
        except (KeyError, TypeError, ValueError, IndexError):
            return ""

    first, last = (long_date(rows[0]), long_date(rows[-1])) if rows else ("", "")
    t0 = head + per_page
    label_col = next((i for i, c in enumerate(cols) if c["key"] == summ.get("label_column", "remarks")), None)
    source = {"page_totals": 0, "forwarded": 1, "to_date": 2}
    for j, item in enumerate(total_rows):
        k = source.get(item.get("key"), j)
        data = summary[k] if k < len(summary) else {}
        if label_col is not None:
            add(t0 + j, label_col, item.get("label", ""), kind="label")
        for i, c in enumerate(cols):
            if label_col is None or i > label_col:
                add(t0 + j, i, fmt(data.get(c["key"], 0), c.get("decimals", 1)), kind="total")
    if label_col is not None:
        taken = set()
        for j, line in enumerate(summ.get("block") or []):
            pos = 0
            for item in line:
                while (j, pos) in taken:
                    pos += 1
                span, tall = int(item.get("span", 1)), int(item.get("rows", 1))
                text = str(item.get("text", "")).replace("{last_date}", last).replace("{first_date}", first).replace("{grand_total}", str(fmt(grand, 1)))
                if j < len(total_rows) and pos < label_col:
                    add(t0 + j, pos, text, min(span, label_col - pos), min(tall, len(total_rows) - j), item.get("style", "total"))
                taken.update((j + y, pos + x) for y in range(tall) for x in range(span))
                pos += span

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
        cell["sep"] = cell["c"] in separators and cell["k"] != "footer"
    return dict(widths=[float(c.get("width", 0)) for c in cols], cells=cells, rows=total, head=head, foot=head + per_page, separators=separators)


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
            data = sheet["head"] <= r < sheet["foot"]
            lines[r].append(dict(cell, left=cell["c"] == 0,
                                 right=cell["c"] + cell["cs"] == len(sheet["widths"]),
                                 bottom=cell["k"] == "footer",          # the footer is one box, without inner vertical lines
                                 top=r in (0, sheet["head"], sheet["foot"], sheet["rows"] - 1),
                                 shade=shade(layout, r - sheet["head"]) if data else None))
    return dict(widths=left["widths"] + [float(layout.get("web_gap_u", 10))] + right["widths"], lines=lines)


def shade(layout, i):
    """Index of the colour block of data row i, or None for a white row."""
    st = layout["styles"]
    blocks = st.get("data_blocks") or []
    if not blocks or (st.get("alternate_white", True) and i % 2):
        return None
    size = int(blocks[0].get("rows", 10)) or 10
    return (i // size) % len(blocks)
