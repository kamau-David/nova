from . import db


def notify(text):
    """Save a notification for the web page and show a Windows popup (best effort)."""
    with db.conn() as c:
        c.execute("INSERT INTO notifications(text) VALUES(?)", (text,))
    try:
        from plyer import notification

        notification.notify(title="Nova", message=text, timeout=10)
    except Exception as e:  # the popup is best-effort; the web page still shows it
        print(f"[nova] desktop notification failed: {e}")
