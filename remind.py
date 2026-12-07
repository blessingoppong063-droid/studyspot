"""Send reminder texts for bookings starting in the next 30 minutes.

The app also does this on every page load, so this script is only needed if you
want a scheduled job (for example Windows Task Scheduler every 5 minutes).
"""
from app import create_app
from app.routes import send_reminders

app = create_app()
with app.app_context():
    print(f"Reminders sent: {send_reminders()}")
