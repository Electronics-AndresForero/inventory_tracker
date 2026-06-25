# Project Handoff — Classroom Inventory Kiosk

**Last updated:** 2026-06-24
**Target hardware:** Raspberry Pi 3B+ · USB webcam · wireless keyboard
**Runtime:** Python 3 (developed via VSCode Remote SSH / Linux)

This document is the single-page orientation for anyone (human or AI) picking
up this project. For end-user setup steps see `README.md`; for a conceptual
walkthrough of how data flows through the system see `HOW_IT_WORKS.md`; this
file covers *what's done, what's left, and the design decisions behind it*.

---

## 1. What this system does

A kiosk that lets students self-checkout D&T classroom equipment:

1. A daemon watches the webcam and decodes any barcode (OpenCV + pyzbar).
2. On a known item, it prompts the student for their email **prefix** and
   appends `@marymount.edu.co`.
3. It records the loan in SQLite (due = checkout + 3 days) and emails a receipt
   via the Gmail API.
4. A daily cron job emails reminders for items due the next day.

## 2. Architecture at a glance

```
USB cam ──(pyzbar)──► kiosk_main.py ──► SQLite (inventory/students/transactions)
                           │                     │
                           ▼ receipt             ▼ due tomorrow
                      email_service ◄──── reminder_job.py (cron, daily)
                       (Gmail API)
```

| File               | Role                                                        |
| ------------------ | ----------------------------------------------------------- |
| `config.py`        | All constants; `.env`-overridable. **Start here.**          |
| `database.py`      | SQLite schema + typed `@dataclass` helpers. Run to init.    |
| `email_service.py` | `GmailService`: OAuth flow + send (receipt/reminder).       |
| `kiosk_main.py`    | Main loop: camera → barcode → keyboard → DB → receipt.      |
| `reminder_job.py`  | Daily job: reminders for items due tomorrow.                |
| `validators.py`    | Pure email-prefix validation, shared by CLI/GUI/tests.      |
| `gui_prompt.py`    | Optional Tkinter checkout prompt (`PROMPT_MODE=gui`).       |
| `deploy/`          | systemd unit (kiosk) + service/timer (reminder).            |
| `tests/`           | pytest suite (DB + validators).                             |
| `README.md`        | End-user/operator setup incl. Google Cloud OAuth.           |

## 3. Key design decisions (the "why")

- **DB is the source of truth; email is best-effort.** A failed receipt/reminder
  never rolls back a checkout — the student is warned at the kiosk instead. This
  keeps the ledger correct even when Gmail is briefly unreachable.
- **Item validated before keyboard input.** We confirm the barcode exists and is
  available *before* asking the student to type, so they don't waste effort on an
  unknown/already-out item.
- **Scan de-bounce.** Per-barcode cooldown (`SCAN_COOLDOWN_SECONDS`, default 5s)
  + a post-checkout frame drain stop a lingering item being scanned repeatedly.
- **Idempotent reminders.** `transactions.reminder_sent` is set only *after* a
  successful send, in its own transaction — so an outage retries next run and we
  never double-mail.
- **Least-privilege Gmail.** Only the `gmail.send` scope. Token auto-refreshes
  for unattended operation.
- **Config centralised + `.env`-overridable** so camera index, loan period, and
  domain change without touching code.

## 4. Data model

- `inventory(barcode PK, name, description, status['available'|'checked_out'], created_at)`
- `students(email PK, prefix, created_at)`
- `transactions(id PK, barcode FK, student_email FK, checkout_date, due_date,
  returned_date NULL, reminder_sent 0/1, created_at)` — append-only ledger.
- Partial index `idx_tx_open_due` accelerates the nightly due sweep.

## 5. Current status

**Done & verified**
- [x] Full schema + typed DB helpers — smoke-tested (checkout → due-query → return).
- [x] Gmail send module with OAuth refresh + scoped exceptions.
- [x] Kiosk main loop (camera, decode, prompt, persist, receipt).
- [x] Daily reminder job (idempotent, non-zero exit on failure).
- [x] `requirements.txt`, `.gitignore`, `.env.example`, README with OAuth guide.

- [x] Tkinter GUI prompt variant (`gui_prompt.py`, `PROMPT_MODE=gui`).
- [x] `tests/` with pytest coverage (19 tests, DB + validators) — all passing.
- [x] systemd units in `deploy/` (kiosk service + reminder service/timer).
- [x] GitHub Actions CI (`.github/workflows/tests.yml`) runs pytest on push/PR.

**Not yet verified on hardware**
- [ ] Live camera capture + pyzbar decode on the actual Pi 3B+ / webcam.
- [ ] Real Gmail send (needs `credentials.json` + one interactive auth).
- [ ] Tkinter prompt on a real display (logic done; needs a Pi screen to eyeball).

## 6. How to run (quickstart)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # + sudo apt-get install libzbar0
python database.py --seed                 # create + seed demo inventory
python email_service.py                   # one-time Gmail OAuth (see README §4)
python kiosk_main.py                       # run the kiosk
python reminder_job.py                     # test the daily reminder
```

**Run the tests:**

```bash
pip install -r requirements-dev.txt        # pytest + runtime deps
pytest                                     # from the project root (19 tests)
```

`pytest.ini` provides rootdir + `pythonpath`, so plain `pytest` works with no
flags. CI runs the same suite on every push/PR via `.github/workflows/tests.yml`.

## 7. Gotchas for the next person

- **Secrets:** `credentials.json` / `token.json` / `.env` are gitignored — never
  commit them. OAuth setup is README §4.
- **Headless OAuth:** the Pi can't open a browser; auth on a laptop and copy
  `token.json`, or use SSH port-forwarding (README §4 step 5).
- **`libzbar0`** is a required *system* package — pip alone won't make pyzbar work.
- **Keyboard input** is via terminal `input()`; as a systemd service it suits an
  auto-login kiosk terminal. The Tkinter variant (planned) removes this coupling.
- **Camera index:** if `/dev/video0` isn't the webcam, set `CAMERA_INDEX` in `.env`.

## 8. Contact / ownership

Repo: https://github.com/Electronics-AndresForero/inventory_tracker
