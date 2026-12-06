# Nova v0.1

Local personal assistant: chat, weekly schedule with reminders, and memory.
Runs only on your PC (127.0.0.1). Your data lives in `data/nova.db`.

## Setup
```
python -m venv .venv
.venv\Scripts\activate          # Windows   (Linux/Mac: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env          # Linux/Mac: cp .env.example .env
# open .env and paste your GEMINI_API_KEY (Google AI Studio)
```
Edit `profile.md` so Nova knows who you are.

## Run
```
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Open http://127.0.0.1:8000

## Start automatically on login (Windows)
```
powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
```
This adds a hidden startup shortcut and a desktop link to Nova's page. Nova then runs in the
background whenever you are logged in, so reminders fire without you opening a terminal.
- Logs: `data/nova.log`
- After changing Nova's code, apply it with `scripts\restart-nova.ps1`
- Remove it with `scripts\uninstall-autostart.ps1` (add `-Stop` to also stop the running copy)
- `start_nova.bat` still runs Nova in a visible console, which is handy for debugging

## Daily-life features
- **Today panel**: shows what is on now and next, with Done / Skip buttons. Chat chips ask Nova
  "What should I be doing now?" with the live context.
- **Check-ins**: 10 minutes after a slot ends with no Done/Skip, Nova asks once for an update
  (never for slots that ended more than 2 hours ago, so starting late will not spam you).
- **Morning briefing**: a notification at `NOVA_BRIEFING_TIME` (default 07:00) with today's slots,
  reminders and yesterday's result. If the PC starts later, it is sent on startup until 21:00.
- Nova sees your last 7 days of Done/Skip marks, so it can point out patterns.
- A slot with no end time is treated as 60 minutes long.

## How it works
- `app/brain.py`: builds the system prompt (profile + today's schedule + memories) and calls the model.
- `app/scheduler.py`: checks every 30s and fires desktop + in-page reminders.
- Nova saves durable facts by ending a reply with `[[remember: ...]]`; you can delete any memory in the UI.
