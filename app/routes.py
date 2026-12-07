import re
from datetime import datetime, time, timedelta
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import sms
from .db import get_db

bp = Blueprint("main", __name__)

KINDS = {"quiet": "Quiet", "group": "Group", "computer": "Computer lab"}
AMENITIES = {"plugs": "Power plugs", "ac": "Air con", "wifi": "Fast Wi-Fi",
             "whiteboard": "Whiteboard", "screen": "Big screen"}
GRACE = timedelta(minutes=15)    # a booking is released if you are this late
EARLY = timedelta(minutes=10)    # check-in opens this long before the start
REMIND = timedelta(minutes=30)   # reminder SMS goes out this long before the start
MAX_ACTIVE = 3
MAX_HOURS = 3
PHONE_RE = re.compile(r"^\+?\d{9,13}$")
LIVE = "('booked', 'checked_in')"


# ---------- time helpers (now_dt is patched in tests) ----------
def now_dt():
    return datetime.now().replace(microsecond=0)


def fmt(dt):
    return dt.isoformat(" ", "seconds")


def parse(text):
    return datetime.fromisoformat(text)


def clock(text):
    return parse(text).strftime("%H:%M")


def dayname(text):
    return parse(text).strftime("%a %d %b")


def hours():
    return range(current_app.config["OPEN_HOUR"], current_app.config["CLOSE_HOUR"])


# ---------- housekeeping run before each request ----------
def notify(phone, message):
    ok = sms.send_sms(phone, message)
    db = get_db()
    db.execute("INSERT INTO notification_log (phone, message, sent_at, success) VALUES (?, ?, ?, ?)",
               (phone, message, fmt(now_dt()), 1 if ok else 0))
    db.commit()


def tidy():
    db = get_db()
    n = now_dt()
    db.execute("UPDATE bookings SET status = 'expired' WHERE status = 'booked' AND start_at < ?",
               (fmt(n - GRACE),))
    db.execute("UPDATE bookings SET status = 'completed' WHERE status = 'checked_in' AND end_at < ?",
               (fmt(n),))
    db.commit()
    send_reminders()


def send_reminders():
    """Text each student once, shortly before their booking starts."""
    db = get_db()
    n = now_dt()
    due = db.execute(
        "SELECT b.id, b.start_at, r.name AS room_name, u.phone FROM bookings b "
        "JOIN rooms r ON r.id = b.room_id JOIN users u ON u.id = b.user_id "
        "WHERE b.status = 'booked' AND b.reminder_sent = 0 AND b.start_at >= ? AND b.start_at <= ?",
        (fmt(n), fmt(n + REMIND))).fetchall()
    for b in due:
        db.execute("UPDATE bookings SET reminder_sent = 1 WHERE id = ?", (b["id"],))
        db.commit()
        notify(b["phone"], f"StudySpot reminder: {b['room_name']} at {clock(b['start_at'])}. "
                           f"Check in from 10 minutes before, or the seats are released 15 minutes after.")
    return len(due)


# ---------- auth helpers ----------
def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    return get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def login_required(role=None):
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                flash("Log in to continue.", "error")
                return redirect(url_for("main.login"))
            if role and user["role"] != role:
                flash("Staff only.", "error")
                return redirect(url_for("main.index"))
            return view(*args, **kwargs)
        return wrapper
    return decorator


# ---------- room helpers ----------
def seats_taken(room_id, start, end):
    return get_db().execute(
        f"SELECT COALESCE(SUM(seats), 0) FROM bookings WHERE room_id = ? AND status IN {LIVE} "
        "AND start_at < ? AND end_at > ?", (room_id, fmt(end), fmt(start))).fetchone()[0]


def with_live(row):
    """A room plus how many seats are taken and free right now."""
    n = now_dt()
    taken = min(seats_taken(row["id"], n, n + timedelta(seconds=1)), row["capacity"])
    free = row["capacity"] - taken
    if not row["is_open"]:
        state = "closed"
    elif free == 0:
        state = "full"
    elif free <= row["capacity"] * 0.3:
        state = "busy"
    else:
        state = "free"
    room = dict(row)
    room.update(taken=taken, free=free, state=state,
                tags=[AMENITIES[a] for a in row["amenities"].split(",") if a in AMENITIES])
    return room


def all_rooms():
    return [with_live(r) for r in get_db().execute("SELECT * FROM rooms ORDER BY name").fetchall()]


def hour_strip(room, day):
    n = now_dt()
    cells = []
    for h in hours():
        start = datetime.combine(day, time(h))
        free = max(room["capacity"] - seats_taken(room["id"], start, start + timedelta(hours=1)), 0)
        if start + GRACE <= n:
            state = "past"
        elif free == 0:
            state = "full"
        elif free <= room["capacity"] * 0.3:
            state = "busy"
        else:
            state = "free"
        cells.append({"hour": h, "free": free, "state": state})
    return cells


def get_room(room_id):
    row = get_db().execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
    if row is None:
        abort(404)
    return row


# ---------- public pages ----------
@bp.route("/")
def index():
    rooms = all_rooms()
    open_rooms = [r for r in rooms if r["state"] != "closed"]
    top = sorted(open_rooms, key=lambda r: -r["free"])[:3]
    return render_template("index.html", rooms=rooms[:6], top=top, room_count=len(rooms),
                           total_free=sum(r["free"] for r in open_rooms))


@bp.route("/spaces")
def spaces():
    kind = request.args.get("kind", "")
    q = request.args.get("q", "").strip()[:40].lower()
    free_only = request.args.get("free") == "1"
    rooms = all_rooms()
    if kind in KINDS:
        rooms = [r for r in rooms if r["kind"] == kind]
    if q:
        rooms = [r for r in rooms if q in r["name"].lower() or q in r["building"].lower()]
    if free_only:
        rooms = [r for r in rooms if r["state"] in ("free", "busy")]
    return render_template("spaces.html", rooms=rooms, kind=kind, q=q, free_only=free_only, kinds=KINDS)


@bp.route("/room/<int:room_id>")
def room(room_id):
    row = get_room(room_id)
    n = now_dt()
    day_key = "tomorrow" if request.args.get("day") == "tomorrow" else "today"
    day = (n + timedelta(days=1 if day_key == "tomorrow" else 0)).date()
    cells = hour_strip(row, day)
    bookable = [c for c in cells if c["state"] in ("free", "busy")]
    return render_template("room.html", r=with_live(row), cells=cells, bookable=bookable,
                           day_key=day_key, day=day, max_hours=MAX_HOURS, kinds=KINDS)


# ---------- auth ----------
@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("full_name", "").strip()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        if len(name) < 2 or not PHONE_RE.match(phone) or len(password) < 6:
            flash("Enter your name, a valid phone number and a password of 6 or more characters.", "error")
        else:
            db = get_db()
            if db.execute("SELECT 1 FROM users WHERE phone = ?", (phone,)).fetchone():
                flash("That phone number already has an account. Log in instead.", "error")
            else:
                db.execute("INSERT INTO users (full_name, phone, password_hash, created_at) VALUES (?, ?, ?, ?)",
                           (name, phone, generate_password_hash(password), fmt(now_dt())))
                db.commit()
                flash("You’re in! Log in to book a spot.", "ok")
                return redirect(url_for("main.login"))
    return render_template("register.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        row = get_db().execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
        if row and check_password_hash(row["password_hash"], request.form.get("password", "")):
            session.clear()
            session["user_id"] = row["id"]
            return redirect(url_for("main.spaces"))
        flash("Wrong phone number or password.", "error")
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("main.index"))


# ---------- booking ----------
def int_field(name, low, high):
    try:
        value = int(request.form.get(name, ""))
    except ValueError:
        return None
    return value if low <= value <= high else None


@bp.route("/room/<int:room_id>/book", methods=["POST"])
@login_required()
def book(room_id):
    row = get_room(room_id)
    user = current_user()
    n = now_dt()
    day_key = "tomorrow" if request.form.get("day") == "tomorrow" else "today"
    back = redirect(url_for("main.room", room_id=room_id, day=day_key))
    cfg = current_app.config
    start_hour = int_field("start_hour", cfg["OPEN_HOUR"], cfg["CLOSE_HOUR"] - 1)
    duration = int_field("duration", 1, MAX_HOURS)
    seats = int_field("seats", 1, row["capacity"])
    if start_hour is None or duration is None or seats is None:
        flash(f"Pick a start time, 1 to {MAX_HOURS} hours, and 1 to {row['capacity']} seats.", "error")
        return back
    day = (n + timedelta(days=1 if day_key == "tomorrow" else 0)).date()
    start = datetime.combine(day, time(start_hour))
    end = start + timedelta(hours=duration)
    close = datetime.combine(day, time(0)) + timedelta(hours=cfg["CLOSE_HOUR"])
    db = get_db()
    problem = None
    if not row["is_open"]:
        problem = "That space is closed right now."
    elif end > close:
        problem = f"We close at {cfg['CLOSE_HOUR']}:00. Pick an earlier start or a shorter stay."
    elif start + GRACE <= n:
        problem = "That time has already started. Pick a later slot."
    elif db.execute(f"SELECT 1 FROM bookings WHERE user_id = ? AND status IN {LIVE} "
                    "AND start_at < ? AND end_at > ?", (user["id"], fmt(end), fmt(start))).fetchone():
        problem = "You already have a booking that overlaps that time."
    elif db.execute(f"SELECT COUNT(*) FROM bookings WHERE user_id = ? AND status IN {LIVE} "
                    "AND end_at > ?", (user["id"], fmt(n))).fetchone()[0] >= MAX_ACTIVE:
        problem = f"You can hold {MAX_ACTIVE} bookings at a time. Cancel or finish one first."
    else:
        for i in range(duration):
            slot = start + timedelta(hours=i)
            if seats_taken(room_id, slot, slot + timedelta(hours=1)) + seats > row["capacity"]:
                problem = f"Not enough free seats at {slot.strftime('%H:%M')}. Try fewer seats or another time."
                break
    if problem:
        flash(problem, "error")
        return back
    db.execute("INSERT INTO bookings (user_id, room_id, seats, start_at, end_at, created_at) "
               "VALUES (?, ?, ?, ?, ?, ?)", (user["id"], room_id, seats, fmt(start), fmt(end), fmt(n)))
    db.commit()
    notify(user["phone"], f"StudySpot: {row['name']} booked, {start.strftime('%a %d %b')} "
                          f"{start.strftime('%H:%M')} to {end.strftime('%H:%M')}, {seats} "
                          f"{'seat' if seats == 1 else 'seats'}. Check in from 10 minutes before.")
    flash("Spot locked in. Check your bookings.", "ok")
    return redirect(url_for("main.my_bookings"))


def own_booking(booking_id):
    row = get_db().execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if row is None or row["user_id"] != current_user()["id"]:
        abort(404)  # do not reveal other people's bookings
    return row


@bp.route("/me")
@login_required()
def my_bookings():
    user = current_user()
    n = now_dt()
    rows = get_db().execute(
        "SELECT b.*, r.name AS room_name, r.building, r.kind FROM bookings b "
        "JOIN rooms r ON r.id = b.room_id WHERE b.user_id = ? ORDER BY b.start_at DESC",
        (user["id"],)).fetchall()
    upcoming = sorted((b for b in rows if b["status"] in ("booked", "checked_in")
                       and parse(b["end_at"]) >= n), key=lambda b: b["start_at"])
    past = [b for b in rows if b not in upcoming][:10]
    month_start = n.replace(day=1, hour=0, minute=0, second=0)
    studied = sum((parse(b["end_at"]) - parse(b["start_at"])).total_seconds() / 3600 for b in rows
                  if b["status"] in ("checked_in", "completed") and parse(b["start_at"]) >= month_start)
    can_checkin = {b["id"] for b in upcoming if b["status"] == "booked"
                   and n >= parse(b["start_at"]) - EARLY}
    return render_template("bookings.html", upcoming=upcoming, past=past, can_checkin=can_checkin,
                           studied=int(studied) if studied == int(studied) else round(studied, 1))


@bp.route("/booking/<int:booking_id>/cancel", methods=["POST"])
@login_required()
def cancel(booking_id):
    row = own_booking(booking_id)
    if row["status"] == "booked":
        db = get_db()
        db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
        db.commit()
        flash("Booking cancelled. Those seats are free again.", "ok")
    else:
        flash("Only bookings that haven’t started can be cancelled.", "error")
    return redirect(url_for("main.my_bookings"))


@bp.route("/booking/<int:booking_id>/checkin", methods=["POST"])
@login_required()
def checkin(booking_id):
    row = own_booking(booking_id)
    n = now_dt()
    if row["status"] != "booked":
        flash("This booking can’t be checked in.", "error")
    elif n < parse(row["start_at"]) - EARLY:
        flash("Check-in opens 10 minutes before your start time.", "error")
    else:
        db = get_db()
        db.execute("UPDATE bookings SET status = 'checked_in', checked_in_at = ? WHERE id = ?",
                   (fmt(n), booking_id))
        db.commit()
        flash("You’re checked in. Happy studying!", "ok")
    return redirect(url_for("main.my_bookings"))


# ---------- staff ----------
@bp.route("/admin")
@login_required("staff")
def admin():
    n = now_dt()
    rooms = all_rooms()
    open_rooms = [r for r in rooms if r["state"] != "closed"]
    capacity = sum(r["capacity"] for r in open_rooms)
    in_use = sum(r["taken"] for r in open_rooms)
    today = n.date().isoformat()
    bookings = get_db().execute(
        "SELECT b.*, r.name AS room_name, u.full_name, u.phone FROM bookings b "
        "JOIN rooms r ON r.id = b.room_id JOIN users u ON u.id = b.user_id "
        "WHERE substr(b.start_at, 1, 10) = ? ORDER BY b.start_at, r.name", (today,)).fetchall()
    return render_template("admin.html", rooms=rooms, bookings=bookings, kinds=KINDS, amenities=AMENITIES,
                           in_use=in_use, capacity=capacity,
                           usage=round(100 * in_use / capacity) if capacity else 0,
                           today_count=sum(1 for b in bookings if b["status"] != "cancelled"))


@bp.route("/admin/room/add", methods=["POST"])
@login_required("staff")
def add_room():
    name = request.form.get("name", "").strip()
    kind = request.form.get("kind")
    capacity = int_field("capacity", 1, 40)
    if not 2 <= len(name) <= 40 or kind not in KINDS or capacity is None:
        flash("Enter a name, a type and a capacity from 1 to 40.", "error")
    else:
        amenities = ",".join(a for a in request.form.getlist("amenities") if a in AMENITIES)
        db = get_db()
        db.execute("INSERT INTO rooms (name, building, floor, kind, capacity, amenities) VALUES (?, ?, ?, ?, ?, ?)",
                   (name, request.form.get("building", "").strip()[:40], request.form.get("floor", "").strip()[:20],
                    kind, capacity, amenities))
        db.commit()
        flash(f"{name} added.", "ok")
    return redirect(url_for("main.admin"))


@bp.route("/admin/room/<int:room_id>/capacity", methods=["POST"])
@login_required("staff")
def set_capacity(room_id):
    get_room(room_id)
    capacity = int_field("capacity", 1, 40)
    if capacity is None:
        flash("Capacity must be a whole number from 1 to 40.", "error")
    else:
        db = get_db()
        db.execute("UPDATE rooms SET capacity = ? WHERE id = ?", (capacity, room_id))
        db.commit()
        flash("Capacity updated.", "ok")
    return redirect(url_for("main.admin"))


@bp.route("/admin/room/<int:room_id>/toggle", methods=["POST"])
@login_required("staff")
def toggle_room(room_id):
    get_room(room_id)
    db = get_db()
    db.execute("UPDATE rooms SET is_open = 1 - is_open WHERE id = ?", (room_id,))
    db.commit()
    return redirect(url_for("main.admin"))


@bp.route("/admin/booking/<int:booking_id>/cancel", methods=["POST"])
@login_required("staff")
def admin_cancel(booking_id):
    row = get_db().execute(
        "SELECT b.*, r.name AS room_name, u.phone FROM bookings b JOIN rooms r ON r.id = b.room_id "
        "JOIN users u ON u.id = b.user_id WHERE b.id = ?", (booking_id,)).fetchone()
    if row is None:
        abort(404)
    if row["status"] in ("booked", "checked_in"):
        db = get_db()
        db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
        db.commit()
        notify(row["phone"], f"StudySpot: your {row['room_name']} booking at {clock(row['start_at'])} "
                             "was cancelled by the desk. Sorry! You can book another spot.")
        flash("Booking cancelled and the student was texted.", "ok")
    return redirect(url_for("main.admin"))
