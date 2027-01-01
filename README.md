# BoostX — starter SMM marketing panel

A Flask + SQLite starter project with BDT pricing and dark/light themes.

## Run locally
1. Install Python 3.10+.
2. Create and activate a virtual environment.
3. Run `pip install -r requirements.txt`.
4. Run `python app.py`.
5. Open `http://127.0.0.1:5000`.

## Create the first admin
Register a normal account, stop the server, then run this command from the project folder:

```bash
python -c "import sqlite3; c=sqlite3.connect('boostx.db'); c.execute('UPDATE users SET is_admin=1 WHERE username=?', ('YOUR_USERNAME',)); c.commit(); c.close()"
```

Restart the server and sign in again. The Admin link will appear.

## Deploy on Render
- Create a Python Web Service from this folder/repository.
- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn app:app`
- Set `SECRET_KEY` to a long random secret.
- Set `DATABASE_PATH` to a persistent disk path, for example `/var/data/boostx.db`.
- Attach a Render persistent disk mounted at `/var/data` before relying on SQLite data.

## Important before public launch
The admin setup endpoint is one-time only and refuses to create another admin after an admin account exists. Admins can approve or reject pending top-up requests. POST forms include CSRF protection.

This is still a starter, not a production-ready payment platform. Add CSRF protection, rate limiting, email verification/password reset, audit logs, backups, secure admin provisioning, and a real payment gateway with server-side verification. Do not store payment PINs, passwords, or OTPs. Only offer legitimate marketing and promotion services; do not promise fake followers, likes, views, or engagement.
