"""
SQLite database layer for CB Maintenance.
"""

import sqlite3
import os
import hashlib
import secrets
from datetime import date, datetime, timedelta

DB_PATH = os.path.join(os.path.dirname(__file__), "cb_maintenance.db")


def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_conn()
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS zonal_offices (
    name TEXT PRIMARY KEY, city TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outlets (
    code TEXT PRIMARY KEY, name TEXT, city TEXT NOT NULL,
    zonal_office TEXT, status TEXT DEFAULT 'Active',
    address TEXT, store_manager TEXT, contact_phone TEXT,
    FOREIGN KEY (zonal_office) REFERENCES zonal_offices(name)
);
CREATE TABLE IF NOT EXISTS asset_categories (
    name TEXT PRIMARY KEY, department TEXT DEFAULT 'Maintenance', description TEXT
);
CREATE TABLE IF NOT EXISTS maintenance_staff (
    employee_no INTEGER PRIMARY KEY, name TEXT NOT NULL, job_title TEXT,
    department TEXT DEFAULT 'Maintenance', email TEXT, mobile TEXT,
    zonal_office TEXT, reports_to INTEGER,
    FOREIGN KEY (zonal_office) REFERENCES zonal_offices(name)
);
CREATE TABLE IF NOT EXISTS pm_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT, template_name TEXT NOT NULL,
    asset_category TEXT, frequency TEXT NOT NULL, task_description TEXT,
    FOREIGN KEY (asset_category) REFERENCES asset_categories(name)
);
CREATE TABLE IF NOT EXISTS pm_template_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT, template_id INTEGER NOT NULL,
    item_description TEXT NOT NULL, sort_order INTEGER DEFAULT 0,
    FOREIGN KEY (template_id) REFERENCES pm_templates(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS pm_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT, outlet TEXT NOT NULL,
    template_id INTEGER NOT NULL, frequency TEXT, next_due_date TEXT,
    last_completed_date TEXT, status TEXT DEFAULT 'Scheduled',
    assigned_staff INTEGER, year INTEGER DEFAULT 2026,
    FOREIGN KEY (outlet) REFERENCES outlets(code),
    FOREIGN KEY (template_id) REFERENCES pm_templates(id),
    FOREIGN KEY (assigned_staff) REFERENCES maintenance_staff(employee_no)
);
CREATE TABLE IF NOT EXISTS pm_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, schedule_id INTEGER NOT NULL,
    completed_date TEXT NOT NULL, done_by INTEGER, result TEXT NOT NULL,
    notes TEXT, failure_ticket INTEGER,
    FOREIGN KEY (schedule_id) REFERENCES pm_schedules(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_no TEXT UNIQUE,
    outlet TEXT NOT NULL, asset_category TEXT, description TEXT NOT NULL,
    department TEXT, ticket_category TEXT, sub_category_1 TEXT,
    sub_category_2 TEXT, priority TEXT DEFAULT 'Medium',
    status TEXT DEFAULT 'Open', assigned_to INTEGER, reported_by TEXT,
    reported_date TEXT, resolved_date TEXT, resolution_notes TEXT,
    FOREIGN KEY (outlet) REFERENCES outlets(code)
);
CREATE TABLE IF NOT EXISTS ticket_spare_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL,
    spare_part_code TEXT, description TEXT, quantity INTEGER DEFAULT 1,
    selected INTEGER DEFAULT 1,
    FOREIGN KEY (ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS spare_parts (
    part_code TEXT PRIMARY KEY, description TEXT,
    department TEXT DEFAULT 'Spare Parts', category TEXT, sub_category_1 TEXT
);
CREATE TABLE IF NOT EXISTS ticket_buckets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, department TEXT NOT NULL,
    category TEXT, sub_category_1 TEXT, sub_category_2 TEXT
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL, full_name TEXT, role TEXT DEFAULT 'User'
);
"""


def count(table, where="", params=()):
    conn = get_conn()
    q = f"SELECT COUNT(*) FROM {table}"
    if where: q += f" WHERE {where}"
    r = conn.execute(q, params).fetchone()
    conn.close()
    return r[0]


def fetch_all(table, where="", params=(), order="", limit=500):
    conn = get_conn()
    q = f"SELECT * FROM {table}"
    if where: q += f" WHERE {where}"
    if order: q += f" ORDER BY {order}"
    q += f" LIMIT {limit}"
    rows = conn.execute(q, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def fetch_one(table, where, params=()):
    conn = get_conn()
    r = conn.execute(f"SELECT * FROM {table} WHERE {where}", params).fetchone()
    conn.close()
    return dict(r) if r else None


def execute(sql, params=()):
    conn = get_conn()
    conn.execute(sql, params)
    conn.commit()
    conn.close()


def executemany(sql, params_list):
    conn = get_conn()
    conn.executemany(sql, params_list)
    conn.commit()
    conn.close()


def fetch_query(sql, params=()):
    conn = get_conn()
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def fetch_one_query(sql, params=()):
    conn = get_conn()
    r = conn.execute(sql, params).fetchone()
    conn.close()
    return dict(r) if r else None


def get_dashboard_stats():
    overdue = count("pm_schedules", "status='Overdue'")
    due = count("pm_schedules", "status='Due'")
    open_tickets = count("tickets", "status NOT IN ('Resolved','Closed')")
    month_start = date.today().replace(day=1).isoformat()
    done_month = fetch_one_query(
        "SELECT COUNT(*) as c FROM pm_logs WHERE completed_date>=? AND result='Pass'",
        (month_start,)
    )["c"]
    return {
        "total_overdue": overdue, "total_due": due, "open_tickets": open_tickets,
        "done_month": done_month, "scheduled_count": count("pm_schedules"),
        "total_outlets": count("outlets"), "total_staff": count("maintenance_staff"),
        "total_parts": count("spare_parts"),
    }


def mark_pm_done(schedule_id, done_by, completed_date, result, notes=""):
    conn = get_conn()
    conn.execute(
        "INSERT INTO pm_logs (schedule_id,completed_date,done_by,result,notes) VALUES (?,?,?,?,?)",
        (schedule_id, completed_date, done_by, result, notes))
    sched = conn.execute("SELECT * FROM pm_schedules WHERE id=?", (schedule_id,)).fetchone()
    if sched:
        freq_days = {"Weekly":7,"Monthly":30,"Qtrly":91,"6 Monthly":182,"Yearly":365}
        if result == "Pass":
            days = freq_days.get(sched["frequency"], 30)
            nd = (datetime.strptime(completed_date,"%Y-%m-%d")+timedelta(days=days)).strftime("%Y-%m-%d")
            conn.execute("UPDATE pm_schedules SET status='Scheduled',last_completed_date=?,next_due_date=? WHERE id=?",
                         (completed_date, nd, schedule_id))
        else:
            conn.execute("UPDATE pm_schedules SET last_completed_date=? WHERE id=?", (completed_date, schedule_id))
    conn.commit()
    conn.close()


def auto_overdue():
    today = date.today().isoformat()
    grace = (date.today()-timedelta(days=3)).isoformat()
    execute("UPDATE pm_schedules SET status='Due' WHERE status='Scheduled' AND next_due_date<=?",(today,))
    execute("UPDATE pm_schedules SET status='Overdue' WHERE status IN ('Due','Scheduled') AND next_due_date<?",(grace,))


def suggest_spares(asset_category):
    if not asset_category: return []
    keywords = [w for w in asset_category.split() if len(w)>2]
    if not keywords: return []
    conds = " OR ".join([f"category LIKE '%{k}%'" for k in keywords])
    return fetch_query(f"SELECT * FROM spare_parts WHERE {conds} LIMIT 20")


def suggest_staff_for_city(city):
    zone_map = {"BLR":"Zonal Office - Bengaluru","NCR":"Zonal Office - Delhi/NCR",
                "CHN":"Zonal Office - Chennai","HYD":"Zonal Office - Hyderabad",
                "PUN":"Zonal Office - Pune"}
    zone = zone_map.get(city)
    if not zone: return None
    return fetch_one("maintenance_staff","zonal_office=?", (zone,))


def _hash_password(password, salt=None):
    if salt is None:
        salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000)
    return f"{salt}:{h.hex()}"


def verify_password(password, stored_hash):
    salt, _ = stored_hash.split(":", 1)
    return _hash_password(password, salt) == stored_hash


def get_user(username):
    return fetch_one("users", "username=?", (username,))


def seed_default_users():
    conn = get_conn()
    count_u = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count_u == 0:
        defaults = [
            ("admin", "admin123", "Administrator", "Admin"),
            ("manager", "manager123", "Zone Manager", "Manager"),
            ("technician", "tech123", "Field Technician", "Technician"),
            ("viewer", "view123", "Read Only", "Viewer"),
        ]
        for uname, pw, full, role in defaults:
            conn.execute("INSERT INTO users (username, password_hash, full_name, role) VALUES (?,?,?,?)",
                         (uname, _hash_password(pw), full, role))
        conn.commit()
    conn.close()
