"""Starts Nova's server. Used by the auto-start shortcut (run with pythonw, so no console window).

Output goes to data/nova.log when there is no console. If Nova is already running on the
port, this exits quietly so a second launch never causes an error.
"""
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

HOST, PORT = "127.0.0.1", 8000
LOG = ROOT / "data" / "nova.log"
MAX_LOG_BYTES = 1_000_000


def setup_logging():
    LOG.parent.mkdir(exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > MAX_LOG_BYTES:
        LOG.write_text("", encoding="utf-8")  # keep the log from growing forever
    if sys.stdout is None or sys.stderr is None:  # pythonw has no console streams
        stream = open(LOG, "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stderr = stream


def already_running():
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, PORT)) == 0


if __name__ == "__main__":
    setup_logging()
    if already_running():
        print(f"Nova is already running on http://{HOST}:{PORT}")
        sys.exit(0)
    import uvicorn

    uvicorn.run("app.main:app", host=HOST, port=PORT, use_colors=False)
