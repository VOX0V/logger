import io
import zipfile
from datetime import datetime
from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for, send_file
from .auth import login_required, clear_confirmed
from . import fields as efields
from .importer import importable_rows
from .import_profiles import list_profiles, load_profile, ensure_profile_columns, detect_profile, load_entities
from .db import appdata_root, safe_identifier, connect, logbook_connect, user_root, current_username, PRIMARY_KEYS
from .logbook_grid import web_page
from .config import load_config, configurable_columns, load_logbook_layout, logbook_columns, load_data_view, load_logbook_view
from .converter import list_logbook_rows, update_logbook_cell, update_logbook_date_part
from .models import reset_raw_db, reset_work_db
from . import journal
from .staging import stage_import, stage_conversion, drop_temp
from .gridview import grid_data, grid_export
from .logbook_pdf import build_logbook_pdf
from .errors import safe_message
from .seclog import log_event

main_bp = Blueprint("main", __name__)

def _back(default):
    """Redirect to the Data page when the form comes from there (back=hub), otherwise to the page's own default."""
    return redirect(url_for("hubs.data") if request.form.get("back")=="hub" else url_for(default))

def _read_logbook_value(row, col):
    part = col.get("date_part")
    if part in {"year","month","day"} and "date" not in row.keys():      # work data with its own year / month / day columns
        return row[part] if part in row.keys() and row[part] is not None else ""
    date_field = efields.field_of("date")
    if col.get("db_column") == date_field:
        value = row[date_field] if date_field in row.keys() else None
        if not value: return ""
        try:
            dt=datetime.fromisoformat(str(value)[:10]); part=col.get("date_part")
            return getattr(dt,part) if part in {"year","month","day"} else value
        except ValueError: return ""
    db=col.get("db_column")
    if not db or db not in row.keys(): return ""
    return row[db] if row[db] is not None else ""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

@main_bp.app_template_filter("two")
def _two(value):
    """Month and day always on 2 digits: 5 -> 05. Empty stays empty."""
    try: return f"{int(value):02d}"
    except (TypeError, ValueError): return "" if value in (None,"") else str(value)

@main_bp.app_template_filter("hours1")
def _hours1(value, decimals=1):
    """Flight hours, one decimal by default (0 for integer columns: approaches, landings), decimal comma and space for thousands: 6.38 -> 6,4; 1234.5 -> 1 234,5. Empty stays empty."""
    if value is None or str(value).strip() in ("", "None"): return ""
    try: decimals = max(0, min(3, int(decimals)))
    except (TypeError, ValueError): decimals = 1
    try: d = Decimal(str(value).strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError): return str(value)
    return f"{d:,.{decimals}f}".replace(",", "\u00a0").replace(".", ",")      # 1234.5 -> 1 234,5 (non-breaking space, comma)

def _is_numeric_layout(col):
    return bool(col.get("db_column")) and col.get("group") not in {"date","aircraft","crew","route","remarks","spacer","remarks_cont"}

def _num(v):
    try: return float(str(v).strip().replace(",",".")) if str(v).strip() not in ("","None") else 0.0
    except (ValueError,TypeError): return 0.0

def _grand_totals(summaries,engine_keys):
    """GRAND TOTAL of each page = sum of "Totals to date" over the single and multi engine columns
    only (=SUM(L38:W38) in the Excel model); instruments, cross-country, landings and
    instruction do not count."""
    out=[]
    for page in summaries:
        to_date=next(r for r in page if r["_kind"]=="to_date")
        out.append(round(sum(_num(to_date.get(k)) for k in engine_keys),1))
    return out

def _page_summary_rows(pages,numeric_keys,label_key,start=None):
    cumulative=dict(start) if start else {k:0.0 for k in numeric_keys}
    out=[]
    for page in pages:
        totals={k:round(sum(_num(row.get(k)) for row in page),1) for k in numeric_keys}
        forwarded={k:round(cumulative[k],1) for k in numeric_keys}
        to_date={k:round(forwarded[k]+totals[k],1) for k in numeric_keys}
        cumulative=dict(to_date)
        rows=[]
        for kind,values in (("page_total",totals),("forwarded",forwarded),("to_date",to_date)):
            row={k:"" for k in numeric_keys}; row.update(values); row["_kind"]=kind; row["id"]=None
            row[label_key]={"page_total":"Page Totals","forwarded":"Totals forwarded","to_date":"Totals to date"}[kind]
            rows.append(row)
        out.append(rows)
    return out,cumulative

@main_bp.route("/")
@login_required
def home():
    """Home page: the Logbook, on the current year (or the most recent one with flights)."""
    return redirect(url_for("main.logbook"))

@main_bp.route("/data")
@login_required
def index():
    config=load_config()
    view=load_data_view(config)
    return render_template("index.html",view=view,add_fields=[{"name":v["column"],"label":v["label"]} for v in view])

@main_bp.route("/data/rows")
@login_required
def data_rows():
    columns=[v["column"] for v in load_data_view(load_config())]
    conn=connect()
    try: return grid_data(conn,"users",columns)
    finally: conn.close()

@main_bp.route("/import/detect",methods=["POST"])
@login_required
def detect_import_profile():
    file=request.files.get("file")
    if not file or not file.filename: return jsonify(profile=None,name=None)
    try: found=detect_profile(file.filename,file.read())
    except Exception: found=None
    return jsonify(profile=found["id"] if found else None,name=found["name"] if found else None)

@main_bp.route("/data/cell",methods=["POST"])
@login_required
def edit_data_cell():
    try:
        row_id=int(request.form.get("row_id","0")); column=safe_identifier(request.form.get("column","")); value=request.form.get("value","")
        if column not in {c["column"] for c in configurable_columns(load_config())}: raise ValueError("Invalid column.")
        conn=connect()
        try:
            conn.execute(f'UPDATE users SET "{column}"=?, technical_modification_date=CURRENT_TIMESTAMP WHERE technical_raw_id=?',(value if value!="" else None,row_id)); conn.commit()
        finally: conn.close()
        return ("",204)
    except Exception as exc:
        return (safe_message(exc),400)

def _row_ids():
    try: ids=[int(x) for x in request.form.get("ids","").split(",") if x.strip()]
    except ValueError: ids=[]
    return ids[:5000]

def _add_row(connection,table,allowed,form):
    values={k:v.strip() for k,v in form.items() if k in allowed and v.strip()!=""}
    if not values: raise ValueError("Fill at least one field.")
    names=",".join(f'"{safe_identifier(k)}"' for k in values)
    conn=connection()
    try: conn.execute(f"INSERT INTO {table} ({names}) VALUES ({','.join('?'*len(values))})",list(values.values())); conn.commit()
    finally: conn.close()

def _delete_rows(connection,table,ids):
    conn=connection()
    try:
        for start in range(0,len(ids),500):
            chunk=ids[start:start+500]; conn.execute(f"DELETE FROM {table} WHERE {PRIMARY_KEYS.get(table,'id')} IN ({','.join('?'*len(chunk))})",chunk)
        conn.commit()
    finally: conn.close()

@main_bp.route("/data/add",methods=["POST"])
@login_required
def add_data_row():
    try:
        _add_row(connect,"users",{c["column"] for c in configurable_columns(load_config())},request.form); return ("",204)
    except Exception as exc: return (safe_message(exc),400)

@main_bp.route("/data/delete",methods=["POST"])
@login_required
def delete_data_rows():
    ids=_row_ids()
    if not ids: return ("No row selected.",400)
    _delete_rows(connect,"users",ids); log_event("data_destroy",target=f"raw-data:{len(ids)}-rows"); return ("",204)

@main_bp.route("/data/table-export.<fmt>")
@login_required
def data_table_export(fmt):
    view=load_data_view(load_config())
    conn=connect()
    try: return grid_export(conn,"users",[v["column"] for v in view],[v["label"] for v in view],fmt,f"{current_username()}_raw_data")
    except ValueError as exc: flash(str(exc)); return redirect(url_for("main.index"))
    finally: conn.close()

@main_bp.route("/export")
@login_required
def export_user_data():
    username=current_username(); folder=user_root(username)
    log_event("data_export", target="user folder (backup)")
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(folder.iterdir()):
            if f.is_file(): zf.write(f,arcname=f.name)
    buf.seek(0)
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
    return send_file(buf,mimetype="application/zip",as_attachment=True,download_name=f"{username}_backup_{stamp}.zip")

@main_bp.route("/export/yml")
@login_required
def export_yml():
    """One zip with every YAML setting of the user; administrators also get the shared ones."""
    sources=[("", sorted(user_root(current_username()).glob("*.yml")), user_root(current_username()))]
    if g.role == "admin":
        sources.append(("shared/", sorted(appdata_root().rglob("*.yml")), appdata_root()))
    log_event("data_export", target="yaml settings")
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
        for prefix, files, root in sources:
            for f in files:
                if f.is_file() and not f.is_symlink():
                    zf.write(f, arcname=prefix + f.relative_to(root).as_posix())
    buf.seek(0)
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
    return send_file(buf,mimetype="application/zip",as_attachment=True,download_name=f"{current_username()}_yml_{stamp}.zip")

def _date_expr():
    """No computed year / month / day columns any more: the work data has its own date, year, month and day columns."""
    return {}

@main_bp.route("/logbook-db")
@login_required
def logbook_db_page():
    view=load_logbook_view()
    dx=_date_expr()
    fields=[({"name":v["column"],"label":v["label"],"kind":"date"} if v["column"]==efields.field_of("date") else {"name":v["column"],"label":v["label"]}) for v in view if v["column"] not in dx]
    return render_template("logbook_db.html",view=view,add_fields=fields)

@main_bp.route("/logbook-db/rows")
@login_required
def logbook_db_rows():
    columns=[v["column"] for v in load_logbook_view()]
    conn=logbook_connect()
    try: return grid_data(conn,"logbook",columns,expressions=_date_expr())
    finally: conn.close()

@main_bp.route("/logbook-db/add",methods=["POST"])
@login_required
def add_logbook_row():
    try:
        _add_row(logbook_connect,"logbook",{c["column"] for c in logbook_columns(load_config())}|{efields.field_of("date")},request.form); return ("",204)
    except Exception as exc: return (safe_message(exc),400)

@main_bp.route("/logbook-db/delete",methods=["POST"])
@login_required
def delete_logbook_rows():
    ids=_row_ids()
    if not ids: return ("No row selected.",400)
    _delete_rows(logbook_connect,"logbook",ids); log_event("data_destroy",target=f"work-data:{len(ids)}-rows"); return ("",204)

@main_bp.route("/logbook-db/table-export.<fmt>")
@login_required
def logbook_table_export(fmt):
    view=load_logbook_view()
    conn=logbook_connect()
    try: return grid_export(conn,"logbook",[v["column"] for v in view],[v["label"] for v in view],fmt,f"{current_username()}_work_data",expressions=_date_expr())
    except ValueError as exc: flash(str(exc)); return redirect(url_for("main.logbook_db_page"))
    finally: conn.close()

@main_bp.route("/logbook-db/export")
@login_required
def export_logbook_data():
    from .db import logbook_db_path
    username=current_username()
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
        for f in (logbook_db_path(),):
            if f.exists(): zf.write(f,arcname=f.name)
    buf.seek(0)
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
    return send_file(buf,mimetype="application/zip",as_attachment=True,download_name=f"{username}_donnees_converties_{stamp}.zip")

def _logbook_context():
    """Logbook data (all years) shared by the screen view and the PDF export."""
    rows=list_logbook_rows()
    layout=load_logbook_layout()
    dbcols=logbook_columns(load_config())
    editable={d["column"]:d["editable"] for d in dbcols}
    columns=[c for c in layout["columns"] if c.get("key")!="total"]
    for c in columns:
        c["numeric"]=_is_numeric_layout(c)
        c["editable"]=bool(c.get("db_column")) and not c.get("date_part") and editable.get(c.get("db_column"),False)
    data=[{"id":row["technical_work_id"],**{c["key"]:_read_logbook_value(row,c) for c in columns}} for row in rows]
    by_year={}
    for item in data:
        y=str(item.get("year") or "No date")
        by_year.setdefault(y,[]).append(item)
    years=sorted(by_year,key=lambda v:(v.isdigit(),v))   # ascending; "No date" first (left)
    per_page=int(layout.get("rows_per_page",30))
    year_pages={y:[by_year[y][i:i+per_page] for i in range(0,len(by_year[y]),per_page)] for y in years}
    numeric_keys=[c["key"] for c in columns if c["numeric"]]
    label_key=next((c["key"] for c in columns if c["key"]=="remarks"),columns[-1]["key"] if columns else "id")
    #  Totals carry over from year to year: years are walked chronologically and the
    #  "forwarded" of a year's first page takes the "to date" of the previous year's last page.
    #  Page numbering also follows: a year starting after 3 pages begins at page 4.
    year_summaries={}; carry=None; year_page_offset={}; pages_before=0
    for y in sorted(years,key=lambda v:(not v.isdigit(),v)):
        if not y.isdigit():   # "No date": separate totals and numbering
            year_summaries[y],_=_page_summary_rows(year_pages[y],numeric_keys,label_key); year_page_offset[y]=0; continue
        year_summaries[y],carry=_page_summary_rows(year_pages[y],numeric_keys,label_key,carry)
        year_page_offset[y]=pages_before; pages_before+=len(year_pages[y])
    engine_keys=[c["key"] for c in columns if c["numeric"] and c.get("grand_total")]
    year_grand={y:_grand_totals(year_summaries[y],engine_keys) for y in years}
    return dict(layout=layout,columns=columns,years=years,year_pages=year_pages,year_summaries=year_summaries,year_grand=year_grand,year_page_offset=year_page_offset)

def _user_email():
    user=g.user
    if not user: return ""
    value=user["email"] if hasattr(user,"keys") and "email" in user.keys() else getattr(user,"email","")
    return value or ""


@main_bp.route("/logbook")
@login_required
def logbook():
    ctx=_logbook_context(); years=ctx["years"]
    requested=request.args.get("year","")
    current=str(datetime.now().year)
    active_year=requested if requested in years else (current if current in years else (years[-1] if years else ""))
    web_pages=[]
    for i,rows in enumerate(ctx["year_pages"].get(active_year,[])):
        number=(ctx["year_page_offset"][active_year]+i)*2+int(ctx["layout"].get("first_page_number",2))
        web_pages.append(web_page(ctx["layout"],active_year,rows,ctx["year_summaries"][active_year][i],ctx["year_grand"][active_year][i],number,_user_email(),_hours1,_two))
    return render_template("logbook.html",layout=ctx["layout"],years=years,active_year=active_year,web_pages=web_pages)

@main_bp.route("/logbook/pdf")
@login_required
def logbook_pdf():
    """PDF export: one year (?year=2019) or all (?year=all). Settings: pdf: section of the layout YAML."""
    ctx=_logbook_context(); requested=request.args.get("year","")
    years=ctx["years"] if requested=="all" else ([requested] if requested in ctx["years"] else [])
    if not years:
        flash("No data to export for this year."); return redirect(url_for("main.logbook"))
    try: pdf=build_logbook_pdf(ctx,years,_user_email())
    except ValueError as exc:
        flash(str(exc)); return redirect(url_for("main.logbook"))
    name=f"{current_username()}_logbook_{'all-years' if requested=='all' else requested}.pdf"
    return send_file(io.BytesIO(pdf),mimetype="application/pdf",as_attachment=True,download_name=name)

@main_bp.route("/logbook/refresh",methods=["POST"])
@login_required
def refresh_logbook_data():
    try:
        stage_conversion(load_config())
        return redirect(url_for("review.convert_review"))
    except Exception as exc: flash(f"Logbook refresh impossible — {safe_message(exc)}")
    return _back("main.logbook_db_page")

@main_bp.route("/logbook-db/clear",methods=["POST"])
@login_required
def clear_logbook_data():
    if not clear_confirmed(): flash("Nothing was deleted: type CLEAR to confirm."); return redirect(url_for("hubs.data"))
    reset_work_db(); journal.clear("convert"); drop_temp()
    log_event("data_destroy", target="work-data:all-rows")
    flash("The work data was deleted (columns and content) and its conversion journal cleared. The Work DB settings and the profiles are kept.")
    return redirect(url_for("hubs.data"))

@main_bp.route("/logbook/cell",methods=["POST"])
@login_required
def edit_logbook_cell():
    try:
        row_id=int(request.form.get("row_id","0")); column=safe_identifier(request.form.get("column","")); value=request.form.get("value","")
        if column in _date_expr():
            update_logbook_date_part(row_id,column,value); return ("",204)
        allowed={c["column"] for c in logbook_columns(load_config())}
        if column not in allowed: raise ValueError("Invalid logbook column.")
        update_logbook_cell(row_id,column,value if value != "" else None)
        return ("",204)
    except Exception as exc:
        return (safe_message(exc),400)

@main_bp.route("/data/clear",methods=["POST"])
@login_required
def clear_data():
    if not clear_confirmed(): flash("Nothing was deleted: type CLEAR to confirm."); return redirect(url_for("hubs.data"))
    reset_raw_db(); journal.clear("import"); drop_temp()
    log_event("data_destroy", target="raw-data:all-rows"); flash("The raw data was deleted (columns and content) and its import journal cleared. The Raw DB settings and the import profiles are kept."); return redirect(url_for("hubs.data"))

@main_bp.route("/import",methods=["GET","POST"])
@login_required
def import_files():
    config=load_config()
    if request.method=="POST":
        files=[f for f in request.files.getlist("files")+request.files.getlist("file") if f and f.filename]
        if not files: flash("Select a file to import."); return _back("main.import_files")
        profile_id=request.form.get("profile","").strip()
        if not profile_id: flash("Select an import profile."); return _back("main.import_files")
        try:
            profile=load_profile(profile_id); added=ensure_profile_columns(config,profile,extra=("misc_import_profile",))
        except Exception as exc: flash(f"Import profile error: {safe_message(exc)}"); return _back("main.import_files")
        if added: flash("Columns added to the database for this profile: "+", ".join(added)+".")
        staged=[]; total=0
        for file in files:
            try:
                data=file.read(); rows,matched=importable_rows(file.filename,data,profile=profile)
                if "misc_import_profile" in load_entities():            # every row gets the name of the profile it was imported with
                    for r in rows: r["misc_import_profile"]=profile["name"]
                staged.append((file.filename,rows,matched)); total+=len(rows)
            except Exception as exc: flash(f"{file.filename}: import impossible — {safe_message(exc)}")
        if not staged: return _back("main.import_files")
        try: counts=stage_import(staged,profile["id"],profile["name"])
        except Exception as exc: flash(f"Import impossible — {safe_message(exc)}"); return _back("main.import_files")
        log_event("data_import_staged", target=f"{len(staged)} file(s), {total} row(s) read")
        flash(f"{total} row(s) read from {len(staged)} file(s): {counts['added']} to add, {counts['changed']} similar to decide, {counts['present']} already present. Nothing is imported until you validate.")
        return redirect(url_for("review.import_review"))
    return render_template("import.html",profiles=list_profiles(include_default=True))
