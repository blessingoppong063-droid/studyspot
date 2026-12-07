# StudySpot

Book a study room or seat on campus. See live seat availability, reserve hours, get a text reminder, and check in so no-shows free up space. Staff manage the rooms from an admin page.

Python, Flask, SQLite. No database server needed.

## Run it (Windows PowerShell)

```
python -m venv venv
Set-ExecutionPolicy -Scope Process Bypass
venv\Scripts\activate
pip install -r requirements.txt
python seed.py
python run.py
```

Open http://127.0.0.1:5002 (CampusMart uses 5000 and the clinic uses 5001, so all three can run together).

`python seed.py` asks for your name, phone number and a password (hidden as you type). It creates your login (with admin access), eight study spaces, demo students sitting in them right now, and a booking for you in Group Hub B starting next hour.

## Use your group's name

Open `app/__init__.py` and change the `APP_NAME` line.

## Features

1. Register and log in
2. Browse spaces with live seat dots, filter by type, search by name or building
3. Book a start time, 1 to 3 hours, and 1 or more seats (capacity is checked for every hour)
4. SMS: confirmation when you book, a reminder 30 minutes before, a notice if staff cancel
5. Check in from 10 minutes before the start; bookings not checked in 15 minutes after are released
6. Admin: open or close spaces, change capacity, add spaces, cancel bookings, see usage

## Try the demo

1. Log in and open **My bookings** to see your Group Hub B booking.
2. Open **Spaces**: some rooms are busy or full. Book The Quiet Lab or Whiteboard Studio.
3. Watch the terminal where `run.py` runs: texts print there as `[SMS stub]`.
4. Open **Admin** to change a room's capacity or close it.

## SMS

Without a key, texts print in the terminal. To use the Africa's Talking sandbox:

```
$env:AT_API_KEY = "your-sandbox-key"
$env:AT_USERNAME = "sandbox"
```

Reminders are sent whenever any page loads. For a scheduled job, run `python remind.py` every few minutes.

## Tests

```
python -m unittest -v
```
