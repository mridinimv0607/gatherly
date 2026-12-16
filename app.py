"""Gatherly - event registration with waitlist. Flask + SQLite."""
import csv, io, os, smtplib, sqlite3, threading
from datetime import date, timedelta
from email.message import EmailMessage
from functools import wraps
from flask import Flask, Response, jsonify, request, session

app = Flask(__name__, static_folder="static", static_url_path="")
app.secret_key = os.environ.get("SECRET_KEY", "dev-change-me")
DB = os.environ.get("DB_PATH", "gatherly.db")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")

def db():
    c = sqlite3.connect(DB, timeout=10, isolation_level=None)  # autocommit; we BEGIN manually
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c

def init():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, name TEXT NOT NULL, date TEXT NOT NULL,
        venue TEXT NOT NULL, cap INTEGER NOT NULL CHECK(cap>0), description TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
        name TEXT NOT NULL, price REAL NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS regs(id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
        ticket_id INTEGER NOT NULL REFERENCES tickets(id), name TEXT NOT NULL, email TEXT NOT NULL, department TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL CHECK(status IN ('confirmed','waitlist')), created TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(event_id,email));""")
    if "department" not in [r[1] for r in c.execute("PRAGMA table_info(regs)")]:  # upgrade older databases
        c.execute("ALTER TABLE regs ADD COLUMN department TEXT NOT NULL DEFAULT ''")
    if not c.execute("SELECT 1 FROM events").fetchone():
        d = lambda n: (date.today() + timedelta(days=n)).isoformat()
        for n, dt, v, cap, ds, tk in [
            ("Product design meetup", d(9), "Indiranagar, Bengaluru", 40, "Short talks and open critique.", [("General", 0), ("Supporter", 500)]),
            ("Intro to web accessibility", d(16), "Online", 3, "Hands-on workshop on keyboards and screen readers.", [("Standard", 0)])]:
            eid = c.execute("INSERT INTO events(name,date,venue,cap,description) VALUES(?,?,?,?,?)", (n, dt, v, cap, ds)).lastrowid
            for tn, tp in tk: c.execute("INSERT INTO tickets(event_id,name,price) VALUES(?,?,?)", (eid, tn, tp))
    c.close()

def send_mail(to, subject, body):
    """Sends via SMTP if SMTP_HOST is set; otherwise prints to the console (handy for demos)."""
    def go():
        host = os.environ.get("SMTP_HOST")
        if not host:
            print(f"\n--- EMAIL to {to} ---\nSubject: {subject}\n{body}\n---------------------", flush=True); return
        m = EmailMessage(); m["To"], m["Subject"] = to, subject
        m["From"] = os.environ.get("MAIL_FROM", os.environ.get("SMTP_USER", "noreply@gatherly.local")); m.set_content(body)
        try:
            with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", 587))) as s:
                s.starttls(); s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"]); s.send_message(m)
        except Exception as e: print("Email failed:", e, flush=True)
    threading.Thread(target=go, daemon=True).start()

def err(msg, code=400): return jsonify(error=msg), code

def admin_only(f):
    @wraps(f)
    def w(*a, **k): return f(*a, **k) if session.get("admin") else err("Organizer login required.", 401)
    return w

@app.get("/api/events")
def events():
    c = db(); out = []
    for e in c.execute("SELECT * FROM events ORDER BY date"):
        r = dict(e)
        r["tickets"] = [dict(t) for t in c.execute("SELECT id,name,price FROM tickets WHERE event_id=?", (e["id"],))]
        r["confirmed"] = c.execute("SELECT COUNT(*) FROM regs WHERE event_id=? AND status='confirmed'", (e["id"],)).fetchone()[0]
        r["waitlist"] = c.execute("SELECT COUNT(*) FROM regs WHERE event_id=? AND status='waitlist'", (e["id"],)).fetchone()[0]
        out.append(r)
    return jsonify(out)

@app.post("/api/register")
def register():
    d = request.get_json(silent=True) or {}
    name, email = (d.get("name") or "").strip(), (d.get("email") or "").strip().lower()
    if not name or "@" not in email or "." not in email.split("@")[-1] or " " in email:
        return err("Enter your full name and a valid email.")
    dept = (d.get("department") or "").strip()[:40]
    if not dept: return err("Enter your department.")
    c = db()
    try:
        c.execute("BEGIN IMMEDIATE")  # lock so two people can't grab the last seat
        ev = c.execute("SELECT * FROM events WHERE id=?", (d.get("event_id"),)).fetchone()
        tk = c.execute("SELECT * FROM tickets WHERE id=? AND event_id=?", (d.get("ticket_id"), d.get("event_id"))).fetchone()
        if not ev or not tk: c.execute("ROLLBACK"); return err("Event or ticket not found.", 404)
        if c.execute("SELECT 1 FROM regs WHERE event_id=? AND email=?", (ev["id"], email)).fetchone():
            c.execute("ROLLBACK"); return err("That email is already registered for this event.", 409)
        taken = c.execute("SELECT COUNT(*) FROM regs WHERE event_id=? AND status='confirmed'", (ev["id"],)).fetchone()[0]
        status = "confirmed" if taken < ev["cap"] else "waitlist"
        rid = c.execute("INSERT INTO regs(event_id,ticket_id,name,email,department,status) VALUES(?,?,?,?,?,?)", (ev["id"], tk["id"], name, email, dept, status)).lastrowid
        pos = c.execute("SELECT COUNT(*) FROM regs WHERE event_id=? AND status='waitlist' AND id<=?", (ev["id"], rid)).fetchone()[0]
        c.execute("COMMIT")
    except sqlite3.Error:
        c.execute("ROLLBACK") if c.in_transaction else None; return err("Could not save your registration. Try again.", 500)
    line = "You are registered." if status == "confirmed" else f"The event is full. You are #{pos} on the waitlist; we will email you if a seat opens."
    send_mail(email, f"Your registration for {ev['name']}", f"Hi {name.split()[0]},\n\n{line}\nEvent: {ev['name']} on {ev['date']} at {ev['venue']}\nTicket: {tk['name']} ({'Free' if not tk['price'] else 'Rs ' + format(tk['price'], 'g')})\nReference: GR-{rid}\n")
    return jsonify(status=status, position=pos if status == "waitlist" else None, ref=f"GR-{rid}")

@app.post("/api/admin/login")
def login():
    if (request.get_json(silent=True) or {}).get("password") == ADMIN_PASSWORD:
        session["admin"] = True; return jsonify(ok=True)
    return err("Wrong password.", 401)

@app.post("/api/admin/logout")
def logout(): session.clear(); return jsonify(ok=True)

@app.get("/api/admin/me")
def me(): return jsonify(admin=bool(session.get("admin")))

@app.get("/api/admin/registrations")
@admin_only
def regs():
    rows = db().execute("SELECT r.id,r.event_id,r.name,r.email,r.department,r.status,r.created,t.name ticket,t.price FROM regs r JOIN tickets t ON t.id=r.ticket_id ORDER BY r.id")
    return jsonify([dict(r) for r in rows])

@app.delete("/api/admin/registrations/<int:rid>")
@admin_only
def cancel(rid):
    c = db(); promoted = None
    c.execute("BEGIN IMMEDIATE")
    r = c.execute("SELECT * FROM regs WHERE id=?", (rid,)).fetchone()
    if not r: c.execute("ROLLBACK"); return err("Not found.", 404)
    c.execute("DELETE FROM regs WHERE id=?", (rid,))
    if r["status"] == "confirmed":  # promote the earliest waitlisted person
        promoted = c.execute("SELECT r.*,e.name en,e.date ed,e.venue ev FROM regs r JOIN events e ON e.id=r.event_id WHERE r.event_id=? AND r.status='waitlist' ORDER BY r.id LIMIT 1", (r["event_id"],)).fetchone()
        if promoted: c.execute("UPDATE regs SET status='confirmed' WHERE id=?", (promoted["id"],))
    c.execute("COMMIT")
    if promoted: send_mail(promoted["email"], f"You're in: {promoted['en']}", f"Hi {promoted['name'].split()[0]},\n\nA seat opened up and you are now confirmed for {promoted['en']} on {promoted['ed']} at {promoted['ev']}.\nReference: GR-{promoted['id']}\n")
    return jsonify(ok=True, promoted=promoted["name"] if promoted else None)

@app.post("/api/admin/events")
@admin_only
def add_event():
    d = request.get_json(silent=True) or {}
    try: cap = int(d.get("cap"))
    except (TypeError, ValueError): cap = 0
    if not (d.get("name") or "").strip() or not d.get("date") or not (d.get("venue") or "").strip() or cap < 1:
        return err("Fill in name, date, venue and at least 1 seat.")
    c = db(); eid = c.execute("INSERT INTO events(name,date,venue,cap,description) VALUES(?,?,?,?,?)", (d["name"].strip(), d["date"], d["venue"].strip(), cap, (d.get("description") or "").strip())).lastrowid
    tix = d.get("tickets") or [{"name": "General", "price": 0}]
    for t in tix: c.execute("INSERT INTO tickets(event_id,name,price) VALUES(?,?,?)", (eid, str(t.get("name", "General"))[:60], max(0, float(t.get("price") or 0))))
    return jsonify(id=eid)

@app.delete("/api/admin/events/<int:eid>")
@admin_only
def del_event(eid): db().execute("DELETE FROM events WHERE id=?", (eid,)); return jsonify(ok=True)

Q = "SELECT r.*,t.name tn,t.price tp,e.name en FROM regs r JOIN tickets t ON t.id=r.ticket_id JOIN events e ON e.id=r.event_id"

def csv_out(query, args, fname):
    out = io.StringIO(); w = csv.writer(out); w.writerow(["Event", "Name", "Email", "Department", "Ticket", "Price", "Status", "Registered", "Reference"])
    safe = lambda v: "'" + str(v) if str(v)[:1] in "=+-@\t\r" else v  # block CSV formula injection
    for r in db().execute(query, args):
        w.writerow([safe(r["en"]), safe(r["name"]), safe(r["email"]), safe(r["department"]), safe(r["tn"]), r["tp"], r["status"], r["created"], f"GR-{r['id']}"])
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={fname}.csv"})

@app.get("/api/admin/export/<int:eid>")
@admin_only
def export(eid): return csv_out(Q + " WHERE r.event_id=? ORDER BY r.id", (eid,), f"event-{eid}-attendees")

@app.get("/api/admin/export")
@admin_only
def export_all(): return csv_out(Q + " ORDER BY r.id", (), "all-registrations")

@app.get("/api/admin/stats")
@admin_only
def stats():
    c = db()
    ev = [dict(r) for r in c.execute("SELECT e.name, COUNT(r.id) count FROM events e LEFT JOIN regs r ON r.event_id=e.id GROUP BY e.id ORDER BY count DESC, e.name")]
    dp = [dict(r) for r in c.execute("SELECT CASE WHEN department='' THEN 'Not given' ELSE department END department, COUNT(*) count FROM regs GROUP BY 1 ORDER BY count DESC, 1")]
    n = lambda st: c.execute("SELECT COUNT(*) FROM regs WHERE status=?", (st,)).fetchone()[0]
    top = ev[0]["count"] if ev else 0
    return jsonify(total=sum(e["count"] for e in ev), confirmed=n("confirmed"), waitlist=n("waitlist"), events=ev, departments=dp,
                   top_names=[e["name"] for e in ev if top and e["count"] == top], top_count=top)

@app.get("/api/my")
def my():
    email = (request.args.get("email") or "").strip().lower()
    if "@" not in email: return err("Enter the email you registered with.")
    rows = db().execute("SELECT r.id,r.department,r.status,e.name event,e.date,e.venue,t.name ticket,t.price FROM regs r JOIN events e ON e.id=r.event_id JOIN tickets t ON t.id=r.ticket_id WHERE r.email=? ORDER BY e.date", (email,))
    return jsonify([dict(r) for r in rows])

@app.get("/")
def home(): return app.send_static_file("index.html")

init()
if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))
