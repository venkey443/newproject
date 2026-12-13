# Deploying the Department Management System

## What the host must provide
1. **A host that runs a Python program** (or Docker). Static hosts (GitHub Pages, Netlify, Vercel static) cannot run `server.py`, so login can never work there.
2. **A persistent disk/volume** for the SQLite database. Without it, every redeploy or restart resets your data and login accounts.
3. HTTPS (every normal host gives this).

## Settings to enter in the host's dashboard (Environment Variables)
| Name | Value |
|---|---|
| `DMS_ADMIN_USER` | your admin username |
| `DMS_ADMIN_PASSWORD` | a strong password (8+ characters) |
| `DMS_DATA_DIR` | path of the persistent disk, e.g. `/data` |

`PORT` is set by the host automatically. That also switches on production mode (listens on all interfaces, trusts the host's proxy, secure cookies, security headers).
**Start command:** `python server.py` (or build the included `Dockerfile` and mount a volume at `/data`).
Do not upload your local `.env`; put these values in the dashboard instead.

## First login
- The admin is created from `DMS_ADMIN_USER` / `DMS_ADMIN_PASSWORD` the first time the app starts on an empty database.
- If the database already has an admin, those variables are ignored. To force a new password: set `DMS_RESET_ADMIN_PASSWORD=true`, restart once, then set it back to `false`.
- To keep your current data, upload your existing `department.db` into the data folder before the first start.

## If login still fails
| What you see | Cause |
|---|---|
| "The server API did not respond…" | Site is on a static host, or the start command is wrong |
| "Invalid username or password." | Database on the server has a different admin. Use the reset steps above, or the first deploy ran without the env variables, so the database was created earlier with other credentials |
| "Password accepted, but your browser did not keep the session cookie" | Open the site over `https://`, enable cookies, and keep `DMS_TRUST_PROXY=true` |
| Works, then logs you out after a while | Session lasts 8 hours, or the disk is not persistent |
| "Too many failed attempts" | Wait 5 minutes |
| App will not start: "First run: set DMS_ADMIN_PASSWORD…" | Add the environment variables, then restart |

## Safety features included
Hashed passwords, 8-hour sessions stored in the database (survive restarts), login lockout per client IP, HttpOnly + Secure + SameSite cookies, CSP/HSTS/X-Frame-Options headers, request timeouts, WAL database mode, a daily database backup (last 7 kept in `backups/`), and clean shutdown on SIGTERM.

## Limits to know
This uses Python's built-in web server, which is fine for one department (tens of users). For heavy traffic, move to a WSGI server such as gunicorn. SQLite also needs a single instance, so do not run multiple copies against one disk.
