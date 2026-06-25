# Classroom Inventory Kiosk

[![tests](https://github.com/Electronics-AndresForero/inventory_tracker/actions/workflows/tests.yml/badge.svg)](https://github.com/Electronics-AndresForero/inventory_tracker/actions/workflows/tests.yml)

A kiosk-style checkout system for the Design & Technology classroom, built to
run unattended on a **Raspberry Pi 3B+** with a **USB webcam** and a wireless
keyboard.

Scan an item's barcode → type your school email prefix → the item is checked
out in a local database and a receipt lands in your inbox. A nightly job emails
reminders for anything due the next day.

```
┌──────────┐   barcode    ┌──────────────┐   checkout   ┌────────────┐
│ USB cam  │ ───────────► │ kiosk_main   │ ───────────► │ SQLite DB  │
└──────────┘  (pyzbar)    │  (OpenCV)    │              │ inventory  │
                          └──────┬───────┘              │ students   │
                                 │ receipt              │ transactions│
                                 ▼                      └─────┬──────┘
                          ┌──────────────┐                    │ due tomorrow
                          │ Gmail API    │ ◄──────────────────┘
                          └──────────────┘   reminder_job (cron, daily)
```

## Project layout

| File                | Purpose                                                        |
| ------------------- | ------------------------------------------------------------- |
| `config.py`         | All tunable constants (paths, domain, loan period, camera).   |
| `database.py`       | SQLite schema + typed helper functions. Run to initialise.    |
| `email_service.py`  | Gmail OAuth + send logic (`GmailService`).                    |
| `kiosk_main.py`     | The main daemon: camera → barcode → keyboard → DB → receipt.  |
| `reminder_job.py`   | Daily cron job: email reminders for items due tomorrow.       |
| `validators.py`     | Pure email-prefix validation (shared by CLI/GUI/tests).       |
| `gui_prompt.py`     | Optional Tkinter checkout prompt (`PROMPT_MODE=gui`).         |
| `deploy/`           | systemd unit + timer files.                                  |
| `tests/`            | pytest suite for the DB + validation logic.                 |
| `requirements.txt`  | Python dependencies.                                          |
| `HOW_IT_WORKS.md`   | Conceptual walkthrough — read this to understand the system. |
| `HANDOFF.md`        | Project status, design decisions, and what's left.           |

---

## 1. System dependencies (Raspberry Pi OS / Debian)

`pyzbar` wraps the native **ZBar** library, and OpenCV needs a few shared libs:

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libzbar0 libatlas-base-dev libopenjp2-7 libtiff6
```

Confirm the webcam is detected:

```bash
ls /dev/video*        # expect /dev/video0 (matches CAMERA_INDEX=0)
```

## 2. Python environment

```bash
cd inventory_tracker
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## 3. Initialise the database

```bash
python database.py --seed     # creates data/inventory.db + 3 demo items
```

Add your real items any time (barcode = the value printed on the item's label):

```python
import database as db
with db.get_connection() as conn:
    db.upsert_inventory_item(conn, "0042", "3D Printer Filament — PLA White")
```

---

## 4. Google Cloud Console — Gmail API OAuth setup

You need an OAuth **client secrets** file (`credentials.json`). Do this once:

1. **Create / pick a project**
   Go to <https://console.cloud.google.com/> → top bar project selector →
   *New Project* (e.g. `dt-inventory-kiosk`).

2. **Enable the Gmail API**
   *APIs & Services → Library* → search **Gmail API** → **Enable**.

3. **Configure the OAuth consent screen**
   *APIs & Services → OAuth consent screen*.
   - User type: **Internal** if the kiosk's Gmail account is part of your
     `marymount.edu.co` Google Workspace (recommended — no verification needed).
     Use **External** only if it's a personal Gmail account; then add the kiosk
     account under *Test users*.
   - App name, support email, developer email → save.
   - Scopes: you can leave this empty here; the app requests
     `https://www.googleapis.com/auth/gmail.send` (send-only) at runtime.

4. **Create OAuth client credentials**
   *APIs & Services → Credentials → Create Credentials → OAuth client ID*.
   - Application type: **Desktop app**.
   - Name it (e.g. `kiosk-desktop`) → **Create**.
   - Click **Download JSON** and save it in this folder as **`credentials.json`**.

5. **Authenticate the kiosk once (generates `token.json`)**
   The Pi is usually headless, so the easiest path is to run the consent flow
   on a machine **with a browser**, then copy `token.json` over. Two options:

   **Option A — laptop with browser (simplest):**
   On your laptop, in a clone of this repo with `credentials.json` present:
   ```bash
   python email_service.py
   ```
   A browser opens; sign in as the **kiosk's Gmail account** and approve.
   This writes `token.json`. Copy `credentials.json` **and** `token.json` to
   the Pi (e.g. `scp` them into the project folder).

   **Option B — straight on the Pi over SSH with port forwarding:**
   `flow.run_local_server(port=0)` starts a tiny local web server on the Pi.
   Forward it to your laptop so the browser redirect can reach it:
   ```bash
   # from your laptop — forward the Pi's loopback ports
   ssh -L 8080:localhost:8080 pi@<pi-host>
   # then on the Pi:
   python email_service.py
   ```
   Copy the printed URL into your laptop browser, approve, done.

   > The account you sign in as is the account that mail will be **sent from**.
   > Use the dedicated kiosk mailbox, not a personal one.

6. **Token refresh** is automatic afterwards — `token.json` holds a refresh
   token, so the daemon and cron job run unattended. If you change scopes or
   revoke access, delete `token.json` and repeat step 5.

> ⚠️ `credentials.json` and `token.json` are secrets and are **gitignored**.
> Never commit them.

---

## 5. Run the kiosk

```bash
source .venv/bin/activate
python kiosk_main.py
```

Present a barcode to the webcam, then type your email prefix (e.g. `jane.doe`)
and press Enter. The system appends `@marymount.edu.co`, records the checkout
(due in 3 days), and emails a receipt.

Set `SHOW_PREVIEW=1` in `.env` to get a live camera window (needs a desktop
session and the non-headless `opencv-python` build).

#### CLI vs GUI checkout prompt

By default the checkout step reads the email prefix from the terminal
(`PROMPT_MODE=cli`). For a touchscreen kiosk or a headless systemd service with
no TTY, set `PROMPT_MODE=gui` to use a Tkinter popup instead (needs a display
and, on Pi OS Lite, `sudo apt-get install python3-tk`). The GUI degrades back
to the CLI prompt if no display is available.

### Run it as a service (optional, recommended)

Ready-made unit files live in `deploy/`:

```bash
sudo cp deploy/inventory-kiosk.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now inventory-kiosk
journalctl -u inventory-kiosk -f          # follow logs
```

> The unit sets `PROMPT_MODE=gui` because a systemd service has no terminal for
> the CLI prompt. Make sure a display is reachable (uncomment `DISPLAY`/
> `XAUTHORITY` in the unit) or run the kiosk from an auto-login desktop session.
> For a staffed terminal you can skip systemd and just run `python kiosk_main.py`.

---

## 6. Schedule the daily reminder job

Reminders for items due **tomorrow**. Add to the `pi` user's crontab
(`crontab -e`):

```cron
# 08:00 every day
0 8 * * * cd /home/pi/inventory_tracker && /home/pi/inventory_tracker/.venv/bin/python reminder_job.py >> /home/pi/inventory_tracker/data/reminder.log 2>&1
```

The job is idempotent — each transaction is only reminded once
(`reminder_sent` flag), and failures are retried on the next run.

Test it by hand at any time:

```bash
python reminder_job.py
```

**Prefer systemd timers over cron?** Install the bundled timer instead:

```bash
sudo cp deploy/inventory-reminder.service deploy/inventory-reminder.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now inventory-reminder.timer
systemctl list-timers inventory-reminder.timer   # confirm next run
```

---

## 7. Tests

Run the suite locally:

```bash
pip install -r requirements-dev.txt    # pytest + runtime deps
pytest                                 # from the project root
```

`pytest.ini` sets the rootdir and `pythonpath`, so plain `pytest` works from the
project root with no extra flags. Useful variants:

```bash
pytest -v                  # verbose, per-test names
pytest tests/test_database.py    # one file
pytest -k due              # tests matching a keyword
```

The suite covers the SQLite layer (checkout, double-checkout guard, due-date
queries, reminder idempotency, returns) and the email-prefix validator. It uses
a throwaway temp database, so it never touches `data/inventory.db`.

Lint and format locally with [ruff](https://docs.astral.sh/ruff/) (config in
`ruff.toml`):

```bash
ruff check .          # lint
ruff format .         # auto-format
```

**Continuous integration:** `.github/workflows/tests.yml` runs `ruff check`,
`ruff format --check`, and `pytest` on every push and pull request to `main`
(pytest across Python 3.11 and 3.12). See the **tests** badge at the top of this
file for current status.

---

## Data model

- **inventory** — `barcode` (PK), `name`, `description`, `status`
  (`available`/`checked_out`).
- **students** — `email` (PK), `prefix`.
- **transactions** — append-only ledger: `barcode`, `student_email`,
  `checkout_date`, `due_date`, `returned_date` (NULL while on loan),
  `reminder_sent`.

Marking an item returned (frees it for the next checkout):

```python
import database as db
with db.get_connection() as conn:
    db.mark_returned(conn, "0042")
```

## Troubleshooting

| Symptom                              | Fix                                                              |
| ------------------------------------ | --------------------------------------------------------------- |
| `Could not open camera at index 0`   | Check `ls /dev/video*`; set `CAMERA_INDEX` in `.env`.           |
| `ImportError: Unable to find zbar`   | `sudo apt-get install libzbar0`.                                |
| `Missing OAuth client secrets`       | Put `credentials.json` in the project folder (step 4).         |
| Receipts not arriving                | Check spam; confirm you authed as the intended sender account. |
| Reminders never send                 | Verify the cron line and that `data/reminder.log` is writable. |
