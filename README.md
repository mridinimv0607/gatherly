# Gatherly – Event Registration System
Flask + SQLite backend, vanilla JS frontend. Features: live seat counts, ticket types/prices, waitlist with automatic
promotion, organizer login, CSV export, confirmation emails (SMTP, or printed to the console in demo mode).

## Run locally
    pip install -r requirements.txt
    python app.py            # open http://localhost:5000
Organizer password defaults to `admin123` (set ADMIN_PASSWORD to change it).

## Optional settings (environment variables)
ADMIN_PASSWORD, SECRET_KEY, DB_PATH, PORT, and for real email: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, MAIL_FROM.
Without SMTP_HOST, emails are printed in the terminal – show this in your demo.

## Deploy (Render.com)
Push to GitHub > New Web Service > Build: `pip install -r requirements.txt` > Start: `gunicorn app:app`
> add env vars ADMIN_PASSWORD and SECRET_KEY. (Free tiers reset SQLite files; use a disk or Postgres for permanence.)
