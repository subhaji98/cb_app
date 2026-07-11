"""
CB — California Burrito Facilities & Asset Management
Run: python app.py
"""
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
import functools
import os
import sys
sys.path.insert(0, os.path.dirname(__file__))
import db
from datetime import date, datetime

app = Flask(__name__)
app.secret_key = "cb-maintenance-2026-secret-key-change-in-prod"


def login_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        if session.get("role") != "Admin":
            abort(403)
        return f(*args, **kwargs)
    return decorated


@app.context_processor
def inject_globals():
    data = {}
    try:
        cities = db.fetch_query("SELECT DISTINCT city FROM outlets ORDER BY city")
        data["cities"] = [c["city"] for c in cities]
    except Exception:
        data["cities"] = []
    data["current_user"] = None
    data["is_admin"] = False
    if "user_id" in session:
        data["current_user"] = db.get_user(session["username"]) if "username" in session else None
        data["is_admin"] = session.get("role") == "Admin"
    return data


@app.before_request
def setup():
    if not hasattr(app, "_initialized"):
        db.init_db()
        db.seed_default_users()
        if db.count("outlets") == 0:
            from import_csv import run_all
            run_all()
        db.auto_overdue()
        app._initialized = True


# ── Auth ───────────────────────────────────────────────────

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = db.get_user(username)
        if user and db.verify_password(password, user["password_hash"]):
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["full_name"] = user["full_name"]
            session["role"] = user["role"]
            return redirect(url_for("dashboard"))
        flash("Invalid username or password", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ── Dashboard ──────────────────────────────────────────────

@app.route("/")
@login_required
def dashboard():
    stats = db.get_dashboard_stats()
    overdue = db.fetch_query("""
        SELECT s.id, s.outlet, o.city, t.asset_category, t.task_description,
               s.frequency, s.next_due_date, s.status, ms.name as staff_name,
               CAST(julianday('now')-julianday(s.next_due_date) AS INTEGER) as days_overdue
        FROM pm_schedules s
        LEFT JOIN outlets o ON s.outlet=o.code
        LEFT JOIN pm_templates t ON s.template_id=t.id
        LEFT JOIN maintenance_staff ms ON s.assigned_staff=ms.employee_no
        WHERE s.status IN ('Overdue','Due')
        ORDER BY s.next_due_date ASC LIMIT 15
    """)
    for r in overdue:
        r["days_overdue"] = max(0, r.get("days_overdue") or 0)
    city_data = db.fetch_query("""
        SELECT o.city, COUNT(*) as cnt FROM pm_schedules s
        JOIN outlets o ON s.outlet=o.code WHERE s.status='Overdue'
        GROUP BY o.city ORDER BY cnt DESC
    """)
    dept_data = db.fetch_query("""
        SELECT COALESCE(department,'Unassigned') as dept, COUNT(*) as cnt
        FROM tickets WHERE status NOT IN ('Resolved','Closed')
        GROUP BY department ORDER BY cnt DESC
    """)
    recent_tickets = db.fetch_query("""
        SELECT t.ticket_no, t.outlet, o.city, t.asset_category, t.description,
               t.priority, t.status, t.reported_date, ms.name as assignee_name
        FROM tickets t
        LEFT JOIN outlets o ON t.outlet=o.code
        LEFT JOIN maintenance_staff ms ON t.assigned_to=ms.employee_no
        ORDER BY t.reported_date DESC LIMIT 8
    """)
    return render_template("dashboard.html", stats=stats, overdue=overdue,
                           city_data=city_data, dept_data=dept_data,
                           recent_tickets=recent_tickets)


# ── PM Schedules ──────────────────────────────────────────

@app.route("/pm-schedules")
@login_required
def pm_schedules():
    city = request.args.get("city", "")
    status = request.args.get("status", "")
    freq = request.args.get("freq", "")
    asset = request.args.get("asset", "")
    where, params = ["1=1"], []
    if city: where.append("o.city=?"); params.append(city)
    if status: where.append("s.status=?"); params.append(status)
    if freq: where.append("s.frequency=?"); params.append(freq)
    if asset: where.append("t.asset_category LIKE ?"); params.append(f"%{asset}%")
    schedules = db.fetch_query(f"""
        SELECT s.*, t.template_name, t.asset_category, t.task_description, o.city,
               ms.name as staff_name
        FROM pm_schedules s
        LEFT JOIN pm_templates t ON s.template_id=t.id
        LEFT JOIN outlets o ON s.outlet=o.code
        LEFT JOIN maintenance_staff ms ON s.assigned_staff=ms.employee_no
        WHERE {' AND '.join(where)}
        ORDER BY s.next_due_date ASC LIMIT 200
    """, params)
    return render_template("pm_schedules.html", schedules=schedules,
                           city=city, status=status, freq=freq, asset=asset,
                           staff_list=db.fetch_all("maintenance_staff", order="name"))


@app.route("/pm-schedules/complete", methods=["POST"])
@admin_required
def complete_pm():
    db.mark_pm_done(
        int(request.form["schedule_id"]),
        _cint(request.form.get("done_by")) or None,
        request.form["completed_date"],
        request.form["result"],
        request.form.get("notes", ""),
    )
    return redirect(url_for("pm_schedules"))


# ── Tickets ───────────────────────────────────────────────

@app.route("/tickets")
@login_required
def tickets():
    status = request.args.get("status", "")
    priority = request.args.get("priority", "")
    where, params = ["1=1"], []
    if status: where.append("status=?"); params.append(status)
    if priority: where.append("priority=?"); params.append(priority)
    ticket_list = db.fetch_all("tickets", " AND ".join(where), params, "reported_date DESC", 100)
    outlets = db.fetch_all("outlets", "status='Active'", order="code")
    assets = db.fetch_all("asset_categories", order="name")
    staff = db.fetch_all("maintenance_staff", order="name")
    return render_template("tickets.html", tickets=ticket_list, outlets=outlets,
                           assets=assets, staff=staff, status=status, priority=priority)


@app.route("/tickets/create", methods=["POST"])
@admin_required
def create_ticket():
    outlet = request.form["outlet"]
    asset = request.form.get("asset", "")
    desc = request.form["description"]
    dept = request.form.get("department", "")
    priority = request.form.get("priority", "Medium")
    if not desc:
        return redirect(url_for("tickets"))
    conn = db.get_conn()
    conn.execute(
        "INSERT INTO tickets (ticket_no,outlet,asset_category,description,department,priority,status,reported_by,reported_date) VALUES (?,?,?,?,?,?,?,?,?)",
        ("", outlet, asset, desc, dept, priority, "Open", session.get("full_name", "admin"), date.today().isoformat()))
    conn.commit()
    tid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    count_today = conn.execute("SELECT COUNT(*) FROM tickets WHERE reported_date=?", (date.today().isoformat(),)).fetchone()[0]
    ticket_no = f"MNT-TKT-{date.today().year}-{count_today:05d}"
    conn.execute("UPDATE tickets SET ticket_no=? WHERE id=?", (ticket_no, tid))
    conn.commit()
    spares = db.suggest_spares(asset)
    if spares:
        for sp in spares:
            conn.execute("INSERT INTO ticket_spare_items (ticket_no,spare_part_code,description,quantity,selected) VALUES (?,?,?,?,1)",
                         (ticket_no, sp["part_code"], sp["description"], 1))
        conn.commit()
    info = dict(conn.execute("SELECT * FROM outlets WHERE code=?", (outlet,)).fetchone() or {})
    conn.close()
    if info:
        staff = db.suggest_staff_for_city(info.get("city", ""))
        if staff:
            db.execute("UPDATE tickets SET assigned_to=?,status='Assigned' WHERE id=?", (staff["employee_no"], tid))
    return redirect(url_for("tickets"))


@app.route("/tickets/action", methods=["POST"])
@admin_required
def ticket_action():
    tid = int(request.form["ticket_id"])
    action = request.form["action"]
    if action == "assign":
        db.execute("UPDATE tickets SET assigned_to=?,status='Assigned' WHERE id=?",
                   (_cint(request.form["assignee"]), tid))
    elif action == "start":
        db.execute("UPDATE tickets SET status='In Progress' WHERE id=?", (tid,))
    elif action == "resolve":
        db.execute("UPDATE tickets SET status='Resolved',resolution_notes=?,resolved_date=? WHERE id=?",
                   (request.form.get("resolution",""), date.today().isoformat(), tid))
    elif action == "close":
        db.execute("UPDATE tickets SET status='Closed' WHERE id=?", (tid,))
    elif action == "reopen":
        db.execute("UPDATE tickets SET status='Open' WHERE id=?", (tid,))
    return redirect(url_for("tickets"))


# ── Spare Parts ───────────────────────────────────────────

@app.route("/spare-parts")
@login_required
def spare_parts():
    q = request.args.get("q", "")
    if q:
        parts = db.fetch_all("spare_parts",
            "part_code LIKE ? OR description LIKE ? OR category LIKE ?",
            (f"%{q}%",f"%{q}%",f"%{q}%"), limit=100)
    else:
        parts = db.fetch_all("spare_parts", limit=100)
    return render_template("spare_parts.html", parts=parts, q=q)


# ── Staff ─────────────────────────────────────────────────

@app.route("/staff")
@login_required
def staff_page():
    zone = request.args.get("zone", "")
    zones = db.fetch_all("zonal_offices", order="name")
    if zone:
        staff = db.fetch_all("maintenance_staff", "zonal_office=?", (zone,), "name")
    else:
        staff = db.fetch_all("maintenance_staff", order="name")
    return render_template("staff.html", staff=staff, zones=zones, zone=zone)


# ── Outlets ───────────────────────────────────────────────

@app.route("/outlets")
@login_required
def outlets_page():
    city = request.args.get("city", "")
    if city:
        outlets = db.fetch_all("outlets", "city=?", (city,), "code")
    else:
        outlets = db.fetch_all("outlets", order="code")
    return render_template("outlets.html", outlets=outlets, city=city)


# ── PM Templates ──────────────────────────────────────────

@app.route("/pm-templates")
@login_required
def pm_templates():
    templates = db.fetch_all("pm_templates", order="asset_category")
    assets = db.fetch_all("asset_categories", order="name")
    return render_template("pm_templates.html", templates=templates, assets=assets)


@app.route("/pm-templates/create", methods=["POST"])
@admin_required
def create_template():
    db.execute(
        "INSERT INTO pm_templates (template_name,asset_category,frequency,task_description) VALUES (?,?,?,?)",
        (request.form["name"], request.form["asset"], request.form["frequency"], request.form.get("description","")))
    return redirect(url_for("pm_templates"))


# ── Reports ───────────────────────────────────────────────

@app.route("/reports")
@login_required
def reports():
    city = request.args.get("city", "")
    status = request.args.get("status", "")
    freq = request.args.get("freq", "")
    year = request.args.get("year", "2026")
    where, params = ["1=1"], []
    if city: where.append("o.city=?"); params.append(city)
    if status: where.append("s.status=?"); params.append(status)
    if freq: where.append("s.frequency=?"); params.append(freq)
    where.append("s.year=?"); params.append(year)
    rows = db.fetch_query(f"""
        SELECT s.outlet, o.city, o.zonal_office, t.asset_category, t.task_description,
               s.frequency, s.next_due_date, s.status, s.last_completed_date,
               ms.name as staff_name,
               CAST(julianday('now')-julianday(s.next_due_date) AS INTEGER) as days_overdue
        FROM pm_schedules s
        LEFT JOIN pm_templates t ON s.template_id=t.id
        LEFT JOIN outlets o ON s.outlet=o.code
        LEFT JOIN maintenance_staff ms ON s.assigned_staff=ms.employee_no
        WHERE {' AND '.join(where)}
        ORDER BY s.next_due_date ASC
    """, params)
    for r in rows:
        r["days_overdue"] = max(0, r.get("days_overdue") or 0)
    return render_template("reports.html", rows=rows, city=city, status=status, freq=freq, year=year)


def _cint(v):
    try: return int(v)
    except: return 0


@app.errorhandler(403)
def forbidden(e):
    return render_template("403.html"), 403



def _init():
    db.init_db()
    db.seed_default_users()
    if db.count("outlets") == 0:
        from import_csv import run_all
        run_all()
    db.auto_overdue()

if __name__ == "__main__":
    _init()
    print("\n  CB — California Burrito")
    print("  http://localhost:5000")
    print("  Credentials:")
    print("    admin / admin123       (Full Access)")
    print("    manager / manager123   (Zone Manager)")
    print("    technician / tech123   (Field Tech)")
    print("    viewer / view123       (Read Only)\n")
    app.run(debug=True, host="0.0.0.0", port=5000)
