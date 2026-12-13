# Department Management System — Python + SQLite

## Folder layout (important)
```
Department-Management-System-Python/
├─ server.py
├─ department.db        ← your existing database (created automatically if missing)
└─ public/
   ├─ index.html
   ├─ app.js
   └─ style.css
```
`index.html`, `app.js` and `style.css` **must be inside the `public` folder**. Put your existing `department.db` next to `server.py` to keep all your data.

## Run (Windows / VS Code)
1. Open the folder in VS Code → Terminal → New Terminal.
2. `python server.py`
3. Open **http://localhost:3000**
4. Log in with **vishnu / vishnu@123**, then change the password on the **Account** page.

Stop the server with **Ctrl + C**.

## Login
- Passwords are stored hashed (PBKDF2-SHA256 with a random salt), never as plain text.
- Sessions last 8 hours; the cookie is HttpOnly + SameSite=Strict.
- 5 wrong passwords lock that username/IP for 5 minutes.
- Change your password under **Account**.
- Admin username/password live in the `.env` file next to `server.py` (`DMS_ADMIN_USER`, `DMS_ADMIN_PASSWORD`). They are used on first run, or when `DMS_RESET_ADMIN_PASSWORD=true` (set it back to `false` afterwards). Keep `.env` private. For a deployed site, use your host's Environment Variables instead of `.env` (see `.env.example`).

## Features
- **Students** – add, search, **edit**, delete
- **Faculty** – add, **edit**, delete (shows which courses each teacher handles)
- **Courses** – add, **edit**, delete, **Active / Inactive status**, assign a teacher from the faculty list. Pick any course in the *Course details* dropdown (or click a table row) to see its status and the teacher's name, subject, email and phone.
- **Attendance** – choose a date, filter by department/year/search, tick several students (or "select all"), click *Mark selected Present/Absent*, adjust single students with the Present/Absent toggle, then **Save Attendance**. Existing records for the date load automatically so you can correct them. The records table below has **Edit** (opens that date) and **Delete**.
- **Dashboard** – totals, active courses, present/absent today.

## Upgrading an existing database
On start, the server automatically adds the new columns (`is_active`, `faculty_id`) and the `users` table. Existing students, faculty, courses and attendance are kept. Old courses start as **Active** with no teacher — open *Edit* on a course to assign one.

## Deploying
See **DEPLOY.md** (environment variables, persistent disk, Dockerfile, login troubleshooting).

## Troubleshooting
- **"Cannot find public/index.html"** – move the three web files into a folder named `public`.
- **`python` is not recognized** – install Python 3.9+ and tick "Add Python to PATH".
- **Port 3000 in use** – close the other program, or change `PORT` in `server.py`.
- **Forgot password** – delete the row in the `users` table (or rename `department.db` only if you accept losing data) and restart with `DMS_ADMIN_USER` / `DMS_ADMIN_PASSWORD` set.
