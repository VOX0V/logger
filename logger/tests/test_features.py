"""Pages, static file versioning and the raw data life cycle (import, edit, delete, undo)."""
import io
import re

CSV = b"year,month,day,reg,dep_code,arr_code,remarks\n2026,9,27,C-AAAA,CYUL,CYYZ,AC1\n"


def _import(admin):
    r = admin.post("/import", {"profile": "default", "files": (io.BytesIO(CSV), "flights.csv")})
    assert r.status_code == 302 and "/review/import" in r.headers["Location"]


def _raw_rows(app):
    from app.db import connect
    with app.app_context():
        conn = connect("admin")
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM users")]
        except Exception as exc:                 # no table yet
            assert "no such table" in str(exc)
            return []
        finally:
            conn.close()


def _import_and_apply(app, admin):
    _import(admin)
    assert _raw_rows(app) == []                  # nothing is written before validation
    assert admin.get("/review/import").status_code == 200
    assert admin.post("/review/import/apply").status_code == 302
    rows = _raw_rows(app)
    assert len(rows) == 1
    return rows[0]


def test_every_page_without_parameters_renders(app, admin):
    urls = sorted({r.rule for r in app.url_map.iter_rules()
                   if "GET" in r.methods and not r.arguments and r.endpoint != "status.status"})
    assert len(urls) > 20
    failed = [(url, code) for url in urls if (code := admin.get(url).status_code) >= 500]
    assert failed == []


def test_static_urls_carry_a_version_fingerprint(web):
    page = web.get("/login").get_data(as_text=True)
    assert re.search(r"/static/logo\.svg\?v=[0-9a-f]{10}", page)


def test_status_api_is_not_served_on_the_application_port(web):
    assert web.get("/api/status").status_code == 404


def test_cancelled_import_writes_nothing(app, admin):
    _import(admin)
    assert admin.post("/review/cancel").status_code == 302
    assert _raw_rows(app) == []


def test_raw_cell_edit_and_row_delete(app, admin):
    row = _import_and_apply(app, admin)
    row_id = row["technical_raw_id"]
    column = next(k for k, v in row.items() if v == "AC1")
    assert admin.post("/data/cell", {"row_id": row_id, "column": column, "value": "AC2"}).status_code == 204
    assert _raw_rows(app)[0][column] == "AC2"
    assert admin.post("/data/cell", {"row_id": row_id, "column": "nope", "value": "x"}).status_code == 400
    assert admin.post("/data/delete", {"ids": str(row_id)}).status_code == 204
    assert _raw_rows(app) == []


def test_import_can_be_undone(app, admin):
    _import_and_apply(app, admin)
    assert admin.post("/review/journal/1/undo-import").status_code == 302
    assert _raw_rows(app) == []


def test_footer_months_per_sheet_and_boxed_footer():
    from app.config import DEFAULT_LOGBOOK_LAYOUT
    from app.logbook_grid import web_page
    rows = [{"year": 2025, "month": 1, "day": 5}]
    page = web_page(DEFAULT_LOGBOOK_LAYOUT, "2025", rows, [{}, {}, {}], 0, 1, "", lambda v, d=1: v, lambda v: v)
    footer = [c for c in page["lines"][-1] if c.get("k") == "footer"]
    texts = [c["t"] for c in footer]
    assert "5 janvier 2025" in texts and "5 January 2025" in texts
    assert all(c["bottom"] and not c["sep"] for c in footer)


def test_yaml_export_and_hidden_breakdown_column(app, admin):
    import zipfile
    from app.breakdown import columns, geometry
    from app.config import DEFAULT_BREAKDOWN
    names = zipfile.ZipFile(io.BytesIO(admin.get("/export/yml").data)).namelist()
    assert "admin_layout.yml" in names
    cfg = {**DEFAULT_BREAKDOWN, "columns": [{**c, "hidden": c["key"].startswith("instruction")} for c in DEFAULT_BREAKDOWN["columns"]]}
    assert not any(c[0] == "INSTRUCTION" for c in columns(cfg))
    assert abs(sum(geometry(cfg)["widths"]) - (cfg["page_width_u"] - 2 * cfg["margin_u"])) < 0.01
