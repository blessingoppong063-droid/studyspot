"""Create your login plus a lively demo campus. Run once: python seed.py

Creates:
  * your own account (staff, so you can also open the Admin page)
  * eight study spaces, busy and quiet, so the live seat dots look real
  * demo students sitting in those spaces right now
  * one booking for you, starting next hour, added automatically
"""
import getpass
import os
import re
import secrets
from datetime import datetime, timedelta

from werkzeug.security import generate_password_hash

from app import create_app
from app.db import get_db

PHONE_RE = re.compile(r"^\+?\d{9,13}$")

# name, building, floor, kind, capacity, amenities, seats taken right now
ROOMS = [
    ("The Quiet Lab", "Main Library", "Floor 3", "quiet", 20, "plugs,ac,wifi", 14),
    ("Group Hub A", "Innovation Hub", "Ground floor", "group", 8, "whiteboard,screen,wifi,ac", 8),
    ("Group Hub B", "Innovation Hub", "Ground floor", "group", 8, "whiteboard,wifi,plugs", 3),
    ("Night Owl Room", "Main Library", "Floor 1", "quiet", 12, "plugs,wifi", 5),
    ("Code Corner", "Science Block", "Floor 2", "computer", 16, "plugs,ac,wifi,screen", 11),
    ("Library Floor 2", "Main Library", "Floor 2", "quiet", 24, "plugs,wifi", 6),
    ("Whiteboard Studio", "Innovation Hub", "Floor 1", "group", 6, "whiteboard,plugs", 0),
    ("Silent Booths", "Main Library", "Floor 4", "quiet", 6, "plugs,ac", 6),
]
DEMO_STUDENTS = [("Kojo Asante", "0240000001"), ("Ama Serwaa", "0240000002"), ("Yaw Darko", "0240000003"),
                 ("Akosua Frimpong", "0240000004"), ("Esi Quartey", "0240000005"), ("Samuel Tetteh", "0240000006"),
                 ("Adwoa Pokuaa", "0240000007"), ("Fiifi Mensimah", "0240000008"), ("Efua Owusu", "0240000009"),
                 ("Kwame Boateng", "0240000010")]


def ask(label, env, min_len=0):
    value = os.environ.get(env)
    while not value:
        value = input(label).strip()
        if len(value) < min_len:
            print(f"Use at least {min_len} characters.")
            value = ""
    return value


def ask_password():
    value = os.environ.get("ADMIN_PASSWORD")
    while not value:
        first = getpass.getpass("Choose your password (8+ characters, hidden as you type): ")
        if len(first) < 8:
            print("Too short. Use at least 8 characters.")
            continue
        if first != getpass.getpass("Type it again: "):
            print("Those did not match. Try again.")
            continue
        value = first
    return value


app = create_app()
with app.app_context():
    db = get_db()
    name = ask("Your name: ", "ADMIN_NAME", 2)
    phone = ask("Your phone number (your login): ", "ADMIN_PHONE")
    if not PHONE_RE.match(phone) or phone.startswith("024000000"):
        raise SystemExit("Use your own valid phone number (9 to 13 digits, not a demo number).")
    password = ask_password()
    if len(password) < 8:
        raise SystemExit("The password needs at least 8 characters.")

    now = datetime.now().replace(microsecond=0, minute=0, second=0)
    stamp = datetime.now().isoformat(" ", "seconds")

    def fmt(dt):
        return dt.isoformat(" ", "seconds")

    def upsert(full_name, user_phone, pw, role):
        db.execute("INSERT INTO users (full_name, phone, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?) "
                   "ON CONFLICT(phone) DO UPDATE SET full_name = excluded.full_name, "
                   "password_hash = excluded.password_hash, role = excluded.role",
                   (full_name, user_phone, generate_password_hash(pw), role, stamp))
        return db.execute("SELECT id FROM users WHERE phone = ?", (user_phone,)).fetchone()["id"]

    me = upsert(name, phone, password, "staff")

    if db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]:
        print("\nSpaces already exist, so I left the demo data alone.")
    else:
        # demo students get random passwords nobody knows
        students = [upsert(n, p, secrets.token_urlsafe(24), "student") for n, p in DEMO_STUDENTS]
        pick, room_ids = 0, {}
        for rname, building, floor, kind, cap, amenities, taken in ROOMS:
            cur = db.execute("INSERT INTO rooms (name, building, floor, kind, capacity, amenities) "
                             "VALUES (?, ?, ?, ?, ?, ?)", (rname, building, floor, kind, cap, amenities))
            room_ids[rname] = cur.lastrowid
            left = taken
            while left > 0:  # fill the room with checked-in students, up to 3 seats each
                seats = min(left, 3 if kind != "group" else 4)
                db.execute("INSERT INTO bookings (user_id, room_id, seats, start_at, end_at, status, created_at, "
                           "checked_in_at) VALUES (?, ?, ?, ?, ?, 'checked_in', ?, ?)",
                           (students[pick % len(students)], cur.lastrowid, seats, fmt(now),
                            fmt(now + timedelta(hours=2)), stamp, stamp))
                pick += 1
                left -= seats
        # a few later bookings so the day strips look lived-in
        for rname, hour_offset, seats in [("The Quiet Lab", 3, 6), ("Group Hub A", 2, 8), ("Code Corner", 4, 10)]:
            db.execute("INSERT INTO bookings (user_id, room_id, seats, start_at, end_at, created_at) "
                       "VALUES (?, ?, ?, ?, ?, ?)", (students[pick % len(students)], room_ids[rname], seats,
                                                    fmt(now + timedelta(hours=hour_offset)),
                                                    fmt(now + timedelta(hours=hour_offset + 2)), stamp))
            pick += 1
        # and one for you, added automatically: Group Hub B, next hour, two hours, two seats
        db.execute("INSERT INTO bookings (user_id, room_id, seats, start_at, end_at, created_at) "
                   "VALUES (?, ?, 2, ?, ?, ?)", (me, room_ids["Group Hub B"], fmt(now + timedelta(hours=1)),
                                               fmt(now + timedelta(hours=3)), stamp))
        print("\nAdded 8 study spaces, demo students, and a booking for you in Group Hub B.")
    db.commit()
    print(f"Log in with {phone} and the password you just chose.")
