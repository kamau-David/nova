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
- **Multiple chats**: a chat list on the left with **+ New chat**, rename (edit) and delete (x).
  Each chat has its own history and is named from your first message. Your schedule, reminders and
  memory are shared by every chat. Nova also sees the chat's title as a hint about its topic.
- **Today panel**: shows what is on now and next, with Done / Skip buttons. Chat chips ask Nova
  "What should I be doing now?" with the live context.
- **Check-ins**: 10 minutes after a slot ends with no Done/Skip, Nova asks once for an update
  (never for slots that ended more than 2 hours ago, so starting late will not spam you).
- **Morning briefing**: a notification at `NOVA_BRIEFING_TIME` (default 07:00) with today's slots,
  reminders and yesterday's result. If the PC starts later, it is sent on startup until 21:00.
- Nova sees your last 7 days of Done/Skip marks, so it can point out patterns.
- A slot with no end time is treated as 60 minutes long.

## Tutor (Tutor tab)
- **Topics**: add what you are learning (for example "Python functions") with a level. **Explain**, **Simpler**
  and **Go deeper** teach it; **Ask Nova in chat** opens a chat for follow-up questions.
- **Quizzes**: 5, 10 or 20 multiple-choice questions per round. Nova writes them and builds a question bank per
  topic without repeats. Answer with keys 1-4, press Enter for the next one. Grading is instant and free.
- **Spaced review**: a wrong answer comes back tomorrow; right answers come back after 3, 7, 14, then 30 days.
  Open **Review due** (per topic) or **Review all due**. After a quiz, **Retry missed** re-asks what you got
  wrong (retries do not change the schedule) and **Explain my mistakes** has Nova explain what you mixed up.
- Due reviews show in the Today panel, the Tutor tab badge and the morning briefing.
- Cost: an explanation is one AI call, and writing a batch of questions is one AI call. Answering is free.

## Code tab (coding companion)
Add a project folder (for example `C:\dev\NOVA`), pick up to 8 files, then:
- **Explain**, **Find bugs**, **Review**, **Suggest tests** or **Ask** a question. Nova reads the files and answers.
- **Propose change** (or **Write tests as a new file**): Nova drafts a diff. It is only a preview. Press
  **Apply to my files** to write it, **Reject** to discard it, or **Undo** afterwards (a backup is kept in
  `data/backups`).

Safety rules, enforced in code:
- Nova only touches files inside folders you added. `..`, absolute paths and symlinks that leave the folder are refused.
- Secret-looking files (`.env`, `*.pem`, `*.key`, `id_rsa`, `credentials*`, ...) can never be read or written, so they
  are never sent to the AI. This is based on file names: a key typed directly into a source file is NOT detected.
- Nova never runs code or commands. It does not run the tests it writes; you do.
- What you approve is exactly what is written. If a file changed after the proposal, Apply is refused.
- If writing fails halfway, everything already written is rolled back. Undo is refused if you edited the file after.
- Files you analyse are sent to the AI provider. Check their data terms before using it on private code.
- Nova answers only requests addressed to `127.0.0.1` or `localhost`, and refuses cross-site writes, so other websites
  open in your browser cannot talk to it. To reach Nova by another name (for example over Tailscale), set
  `NOVA_ALLOWED_HOSTS` in `.env`.

## How it works
- `app/brain.py`: builds the system prompt (profile + today's schedule + memories) and calls the model.
- `app/scheduler.py`: checks every 30s and fires desktop + in-page reminders.
- Nova saves durable facts by ending a reply with `[[remember: ...]]`; you can delete any memory in the UI.
