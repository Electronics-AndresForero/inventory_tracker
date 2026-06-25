# How It Works — Mental Model

> **Read this to understand the system; read `README.md` to run it; read
> `HANDOFF.md` for status & decisions.** This file is a narrative walkthrough,
> not a setup guide — no commands to copy, just the model in your head before
> you touch the code.

---

## 1. The one-sentence version

A single Python process watches a webcam; when it sees a barcode it knows, it
asks who's taking the item, writes that loan to a local database, and emails a
receipt — and a separate once-a-day process emails reminders for whatever is
due tomorrow.

That's the whole system. Everything below is detail on *how* and *why*.

---

## 2. The three independent "lives" of the system

It helps to see that there are **three separate runtimes**, not one. They never
call each other directly — they only ever meet **through the SQLite database**.

```
   (1) THE KIOSK LOOP                (3) THE NIGHTLY JOB
   kiosk_main.py                     reminder_job.py
   runs forever                      runs once, then exits
        │                                    │
        │ writes loans                       │ reads "due tomorrow"
        ▼                                    ▼
   ┌─────────────────────────────────────────────────┐
   │            SQLite  (data/inventory.db)           │   <- the only shared state
   └─────────────────────────────────────────────────┘
        ▲                                    ▲
        │ both send mail through             │
        └──────────────┬─────────────────────┘
                       ▼
              (2) THE EMAIL PATH
              email_service.py  (Gmail API)
```

1. **The kiosk loop** (`kiosk_main.py`) — a long-running daemon. The camera is
   always on; checkouts happen as students walk up.
2. **The email path** (`email_service.py`) — not a process of its own, but a
   shared capability both other runtimes call into. It talks to Gmail.
3. **The nightly job** (`reminder_job.py`) — a short-lived script fired by cron
   or a systemd timer. It wakes, sends due-tomorrow reminders, and dies.

The database is the **only** thing they share. That decoupling is deliberate:
if the reminder job crashes at 8am, the kiosk keeps checking items out; if email
is down, loans are still recorded correctly. Nothing is lost because the
database — not an in-memory queue — is the source of truth.

---

## 3. Follow one barcode through the system

This is the core flow. Trace it once and the kiosk code reads easily.

1. **Frame capture.** The loop in `kiosk_main.run()` grabs webcam frames with
   OpenCV (`cap.read()`) as fast as the Pi allows. Most frames have no barcode
   and are thrown away immediately.

2. **Decode.** Each frame is handed to `pyzbar.decode(frame)`. pyzbar wraps the
   native **ZBar** C library (this is why `libzbar0` must be installed at the
   OS level — pip can't provide it). If a barcode is in view, it returns the
   decoded string, e.g. `"0001"`.

3. **De-bounce.** A webcam sees the same barcode in *dozens* of consecutive
   frames. We don't want 30 checkouts from one item sitting in front of the
   lens. So `last_seen[barcode]` records when we last acted on each code, and we
   ignore repeats within `SCAN_COOLDOWN_SECONDS` (default 5s). This is the
   "debounce" — the same idea as a physical button debounce.

4. **Validate before asking.** `handle_checkout()` looks the barcode up in the
   `inventory` table *first*. If it's unknown or already checked out, it says so
   and stops — **before** making the student type anything. (Respecting people's
   effort: don't ask for an email and *then* reject the scan.)

5. **Identify the borrower.** `prompt_for_email()` asks for the student's email
   *prefix* (the part before `@marymount.edu.co`). Two front-ends exist:
   - **CLI** (`prompt_for_email_cli`) — terminal `input()`, the default.
   - **GUI** (`gui_prompt.ask_email_prefix`) — a Tkinter popup, for a
     touchscreen or a systemd service with no terminal. Chosen via
     `PROMPT_MODE`.
   Both feed the raw text to the **one** validator, `validators.normalize_email_prefix`,
   which trims, lower-cases, tolerates a student typing their whole address, and
   rejects junk. Output: `("jane.doe@marymount.edu.co", "jane.doe")`.

6. **Persist the loan.** `database.create_checkout()` does four things in one
   transaction: ensure the student row exists, insert a `transactions` row with
   `checkout_date` = today and `due_date` = today + `LOAN_PERIOD_DAYS` (3), and
   flip the item's `status` to `checked_out`. If two people somehow race for the
   same item, the second hits a `ValueError` ("already checked out") and is told.

7. **Email the receipt.** `gmail.send_checkout_receipt(tx)` fires off the
   confirmation. **Crucially this is best-effort:** if Gmail fails, the loan is
   *already saved* and we do **not** undo it — we just warn the student that the
   email didn't go. The database is the truth; email is a courtesy.

8. **Drain & resume.** After a checkout, the loop reads and discards a few
   buffered frames (the student was standing there typing for 20 seconds; those
   stale frames still show the same barcode). Then it's back to step 1.

The whole loop is **single-threaded and synchronous**. On a Pi 3B+ that's a
feature, not a limitation: only one person uses a kiosk at a time, and the human
typing their email is far slower than any camera or database work, so there's
nothing to parallelize.

---

## 4. The data model as a state machine

Three tables (`database.py`), but the interesting part is the **lifecycle**.

**An item** (`inventory.status`) flips between two states:

```
        create_checkout()                 mark_returned()
 available ───────────────► checked_out ───────────────► available
     ▲                                                        │
     └────────────────────────────────────────────────────────┘
```

**A loan** (`transactions`) is an append-only ledger row. It's never deleted —
returning an item doesn't remove the row, it stamps `returned_date`. So the
table is a full history: every checkout that ever happened, who had it, when it
was due, when it came back. An "open loan" is simply a row where
`returned_date IS NULL`.

Two boolean-ish columns drive behavior:
- `returned_date` — `NULL` means "still out". This is what the reminder query
  and the return logic filter on.
- `reminder_sent` — `0/1`, the idempotency guard (see §6).

That's why "check an item out again after it's returned" just works: the old
row stays as history with its `returned_date`, and a brand-new open row is
created. The tests (`tests/test_database.py`) encode exactly these transitions.

---

## 5. The Gmail OAuth story (why there are two JSON files)

Email is the one place we depend on the outside world, and OAuth is the part
people find fiddly, so here's the model:

- **`credentials.json`** — your app's identity. Downloaded once from Google
  Cloud Console. It says "this program is allowed to *ask* a user for
  permission." It is **not** itself permission to send mail.
- **`token.json`** — the *granted* permission for one specific Gmail account,
  produced the first time someone completes the consent screen. It contains a
  **refresh token**, which is the important bit: it lets the program mint new
  access tokens forever without a human re-approving.

So the flow in `email_service.GmailService._load_credentials()` is:

```
token.json exists & valid?  ──yes──►  use it
        │ no
        ▼
expired but has refresh token?  ──yes──►  silently refresh, save, use it
        │ no
        ▼
run the interactive consent flow once  ──►  write token.json
```

This is why the kiosk runs **unattended**: after the one-time consent, every
future launch (and every nightly job) silently refreshes. It's also why both
files are gitignored — they're secrets. We request only the `gmail.send` scope:
the program can send mail but cannot read anyone's inbox.

---

## 6. The reminder timing (and why it never double-mails)

Once a day, `reminder_job.run()`:

1. Computes **tomorrow's date**.
2. Asks the DB for open loans (`returned_date IS NULL`) whose `due_date` equals
   tomorrow **and** whose `reminder_sent = 0`.
3. Emails each student, and **only after a successful send** sets
   `reminder_sent = 1`.

That ordering is the whole trick to **idempotency**:
- If the job runs twice in one day, the second run finds `reminder_sent = 1` and
  skips — no duplicate emails.
- If Gmail is down mid-run, the flag is *not* set, so that student is simply
  retried on the next run instead of being silently lost.

The job is a short-lived script, so it exits with a **non-zero status if any
send failed** — that's a signal cron mail or systemd can surface to you.

A subtle point: a `due_date` is set *once*, at checkout, as a stored string. The
reminder logic compares dates, never re-derives them — so changing
`LOAN_PERIOD_DAYS` later only affects *future* checkouts, never loans already on
the books.

---

## 7. How the modules depend on each other

Read them in roughly this order; arrows mean "imports / depends on":

```
config.py          ← everything reads it (paths, domain, loan period, camera)
validators.py      ← pure, no heavy deps; imports only config
database.py        ← imports config; owns all SQL; defines the typed row classes
email_service.py   ← imports config; talks to Gmail; type-hints database rows
gui_prompt.py      ← imports config + validators (no camera/email deps)
kiosk_main.py      ← the conductor: camera + database + email + validators + prompt
reminder_job.py    ← database + email
```

Design rules that keep it clean:
- **All SQL lives in `database.py`.** Nothing else writes queries; callers use
  typed helper functions and get back `@dataclass` rows. Change the storage and
  only one file moves.
- **`validators.py` is dependency-free** so the CLI, the GUI, *and* the test
  suite can all reuse the exact same prefix rules — there's no second, drifting
  copy of "what's a valid email".
- **`config.py` is the only place constants live**, and every value can be
  overridden by an environment variable / `.env`, so behavior changes without
  code edits.

---

## 8. Where to start tomorrow

A good mental entry point for resuming work:

1. Open **`kiosk_main.run()`** — that's the heartbeat; everything radiates from
   the frame loop.
2. Follow `handle_checkout()` down into **`database.create_checkout()`** to see
   the write path and the state transition.
3. Skim **`reminder_job.run()`** — it's small and shows the read path + the
   idempotency flag in action.
4. Run the tests (`pytest`) and read `tests/test_database.py` alongside — they
   are effectively executable documentation of the loan lifecycle.

If you want to *change behavior*, you almost always start in `config.py`. If you
want to *change data*, you start in `database.py`. If you want to *change what
gets emailed*, the templates are at the bottom of `email_service.py`.

---

## 9. Things to keep in mind (the non-obvious bits)

- **`libzbar0` is a system package**, not a pip one — a fresh machine won't
  decode barcodes without it even though `pip install` succeeds.
- **The database, not memory, is the source of truth.** Any failure (email,
  crash) leaves the ledger correct; that's why emails never roll back loans.
- **One person, one kiosk, one thread.** Don't add concurrency expecting
  speedups — the bottleneck is always a human typing.
- **`data/`, `credentials.json`, `token.json`, `.env` are intentionally not in
  git.** A fresh clone has *code* but no *secrets or data* — you re-create the
  DB with `database.py` and re-supply credentials per machine. So when you pick
  this up on the other computer tomorrow, expect to redo the Gmail credential
  step there (README §4); the code will already be complete.
