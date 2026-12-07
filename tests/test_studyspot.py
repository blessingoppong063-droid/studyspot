import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from app import create_app
from app.db import get_db

NOW = datetime(2026, 12, 3, 10, 0, 0)  # a fixed Thursday, 10:00


class StudySpotTests(unittest.TestCase):
    def setUp(self):
        self.fd, self.path = tempfile.mkstemp(suffix=".db")
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test", "DATABASE": self.path})
        self.clock = NOW
        clock_patch = patch("app.routes.now_dt", new=lambda: self.clock)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)
        sms_patch = patch("app.sms.send_sms", return_value=True)
        self.sms = sms_patch.start()
        self.addCleanup(sms_patch.stop)
        with self.app.app_context():
            db = get_db()
            db.execute("INSERT INTO users (full_name, phone, password_hash, role) VALUES (?, ?, ?, ?)",
                       ("Desk Staff", "0200000000", generate_password_hash("staff123"), "staff"))
            db.execute("INSERT INTO rooms (name, building, floor, kind, capacity, amenities) "
                       "VALUES ('Hub A', 'Library', 'F1', 'group', 4, 'plugs,wifi')")
            db.commit()

    def tearDown(self):
        os.close(self.fd)
        os.remove(self.path)

    # --- helpers ---
    def post(self, client, url, data=None):
        with client.session_transaction() as s:
            s["csrf"] = "tok"
        return client.post(url, data=dict(data or {}, csrf_token="tok"))

    def student(self, name="Ama", phone="0241111111"):
        c = self.app.test_client()
        self.post(c, "/register", {"full_name": name, "phone": phone, "password": "secret1"})
        self.post(c, "/login", {"phone": phone, "password": "secret1"})
        return c

    def staff(self):
        c = self.app.test_client()
        self.post(c, "/login", {"phone": "0200000000", "password": "staff123"})
        return c

    def book(self, c, hour=12, duration=1, seats=1, day="today", room=1):
        return self.post(c, f"/room/{room}/book", {"start_hour": hour, "duration": duration,
                                                   "seats": seats, "day": day})

    def rows(self, sql, args=()):
        with self.app.app_context():
            return [dict(r) for r in get_db().execute(sql, args).fetchall()]

    # --- accounts ---
    def test_register_login_and_csrf(self):
        self.assertEqual(self.student().get("/me").status_code, 200)
        r = self.app.test_client().post("/register", data={"full_name": "X", "phone": "0249999999", "password": "secret1"})
        self.assertEqual(r.status_code, 400)

    def test_duplicate_phone_rejected(self):
        self.student()
        self.post(self.app.test_client(), "/register", {"full_name": "B", "phone": "0241111111", "password": "secret1"})
        self.assertEqual(len(self.rows("SELECT * FROM users WHERE phone = '0241111111'")), 1)

    # --- booking rules ---
    def test_booking_succeeds_and_sends_sms(self):
        self.book(self.student(), seats=2)
        self.assertEqual(self.rows("SELECT seats, status FROM bookings"), [{"seats": 2, "status": "booked"}])
        self.sms.assert_called_once()

    def test_cannot_overbook_a_room(self):
        self.book(self.student(), seats=3)
        self.book(self.student("Kofi", "0242222222"), seats=2)  # only 1 seat left
        self.assertEqual(len(self.rows("SELECT * FROM bookings")), 1)
        self.book(self.student("Yaw", "0243333333"), seats=1)   # the last seat is fine
        self.assertEqual(len(self.rows("SELECT * FROM bookings")), 2)

    def test_multi_hour_booking_checks_every_hour(self):
        self.book(self.student(), hour=13, seats=4)              # 13:00 is full
        self.book(self.student("Kofi", "0242222222"), hour=12, duration=2, seats=1)  # 12 to 14 overlaps 13
        self.assertEqual(len(self.rows("SELECT * FROM bookings")), 1)

    def test_own_overlap_and_active_limit(self):
        c = self.student()
        self.book(c, hour=12)
        self.book(c, hour=12)                                    # same time again
        self.assertEqual(len(self.rows("SELECT * FROM bookings")), 1)
        self.book(c, hour=14)
        self.book(c, hour=16)
        self.book(c, hour=18)                                    # a 4th active booking
        self.assertEqual(len(self.rows("SELECT * FROM bookings")), 3)

    def test_rejects_past_slots_closing_time_and_bad_input(self):
        c = self.student()
        self.book(c, hour=9)                                     # already started at 10:00
        self.book(c, hour=22, duration=2)                        # would run past 23:00
        self.book(c, hour=12, seats=9)                           # more than capacity
        self.book(c, hour=12, duration=7)
        self.post(c, "/room/1/book", {"start_hour": "abc", "duration": 1, "seats": 1})
        self.assertEqual(self.rows("SELECT * FROM bookings"), [])

    def test_closed_room_cannot_be_booked(self):
        self.post(self.staff(), "/admin/room/1/toggle")
        self.book(self.student())
        self.assertEqual(self.rows("SELECT * FROM bookings"), [])

    # --- cancel, check-in, expiry ---
    def test_only_owner_can_cancel(self):
        owner, other = self.student(), self.student("Kofi", "0242222222")
        self.book(owner)
        self.assertEqual(self.post(other, "/booking/1/cancel").status_code, 404)
        self.post(owner, "/booking/1/cancel")
        self.assertEqual(self.rows("SELECT status FROM bookings")[0]["status"], "cancelled")

    def test_check_in_window(self):
        c = self.student()
        self.book(c, hour=12)
        self.post(c, "/booking/1/checkin")                       # 10:00, far too early
        self.assertEqual(self.rows("SELECT status FROM bookings")[0]["status"], "booked")
        self.clock = datetime(2026, 12, 3, 11, 55)               # 5 minutes before
        self.post(c, "/booking/1/checkin")
        self.assertEqual(self.rows("SELECT status FROM bookings")[0]["status"], "checked_in")

    def test_no_show_is_released_after_grace_period(self):
        self.book(self.student(), hour=12, seats=4)
        self.clock = datetime(2026, 12, 3, 12, 20)               # 20 minutes late
        self.app.test_client().get("/")                          # any request tidies up
        self.assertEqual(self.rows("SELECT status FROM bookings")[0]["status"], "expired")
        self.book(self.student("Kofi", "0242222222"), hour=13, seats=4)   # seats are free again
        self.assertEqual(len(self.rows("SELECT * FROM bookings")), 2)

    def test_finished_sessions_are_completed(self):
        c = self.student()
        self.book(c, hour=12)
        self.clock = datetime(2026, 12, 3, 11, 55)
        self.post(c, "/booking/1/checkin")
        self.clock = datetime(2026, 12, 3, 13, 5)
        c.get("/me")
        self.assertEqual(self.rows("SELECT status FROM bookings")[0]["status"], "completed")

    # --- reminders ---
    def test_reminder_is_sent_once(self):
        self.book(self.student(), hour=10, seats=1)              # starts 10:00, now is 10:00
        reminders = lambda: sum("reminder" in c[0][1] for c in self.sms.call_args_list)
        self.assertEqual(reminders(), 0)                         # booking itself only sends the confirmation
        self.app.test_client().get("/")                          # the next page load sends the reminder
        self.assertEqual(reminders(), 1)
        self.app.test_client().get("/")                          # and never a second one
        self.assertEqual(reminders(), 1)

    def test_failed_sms_does_not_break_booking(self):
        self.sms.return_value = False
        self.book(self.student())
        self.assertEqual(len(self.rows("SELECT * FROM bookings")), 1)
        self.assertEqual(self.rows("SELECT success FROM notification_log")[0]["success"], 0)

    # --- pages and admin ---
    def test_pages_render_with_live_seats(self):
        self.book(self.student(), hour=10, seats=3)
        c = self.app.test_client()
        self.assertEqual(c.get("/").status_code, 200)
        self.assertIn("1 of 4 seats free", c.get("/spaces").get_data(as_text=True))
        self.assertEqual(c.get("/room/1?day=tomorrow").status_code, 200)
        self.assertEqual(c.get("/room/99").status_code, 404)

    def test_spaces_filter_and_search(self):
        c = self.app.test_client()
        self.assertIn("Hub A", c.get("/spaces?kind=group").get_data(as_text=True))
        self.assertNotIn("Hub A", c.get("/spaces?kind=quiet").get_data(as_text=True))
        self.assertIn("Hub A", c.get("/spaces?q=library").get_data(as_text=True))

    def test_admin_requires_staff_and_can_manage(self):
        self.assertEqual(self.app.test_client().get("/admin").status_code, 302)
        self.assertEqual(self.student().get("/admin").status_code, 302)
        s = self.staff()
        self.assertEqual(s.get("/admin").status_code, 200)
        self.post(s, "/admin/room/1/capacity", {"capacity": 10})
        self.post(s, "/admin/room/add", {"name": "New Room", "kind": "quiet", "capacity": 5, "amenities": "wifi"})
        self.assertEqual(self.rows("SELECT capacity FROM rooms WHERE id = 1")[0]["capacity"], 10)
        self.assertEqual(len(self.rows("SELECT * FROM rooms")), 2)

    def test_staff_cancel_texts_the_student(self):
        self.book(self.student())
        self.sms.reset_mock()
        self.post(self.staff(), "/admin/booking/1/cancel")
        self.assertEqual(self.rows("SELECT status FROM bookings")[0]["status"], "cancelled")
        self.assertIn("cancelled by the desk", self.sms.call_args[0][1])


if __name__ == "__main__":
    unittest.main()
