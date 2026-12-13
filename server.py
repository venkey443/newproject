
"""
Department Management System
Backend: Python standard library + SQLite (no MySQL, Node.js, XAMPP, or database server).
Run:  python server.py
"""
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import signal
import sqlite3
import threading
import time
import traceback
from contextlib import contextmanager
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent


def load_env(path):
    """Tiny .env reader (KEY=value per line). Real environment variables always win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env(ROOT / ".env")


def env_flag(name, default=False):
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in ("1", "true", "yes", "on")


# Hosting platforms always provide PORT, so that (or DMS_ENV=production) switches on production mode.
PRODUCTION = os.environ.get("DMS_ENV", "").strip().lower() == "production" or bool(os.environ.get("PORT"))
PUBLIC = ROOT / "public"
DATA_DIR = Path(os.environ.get("DMS_DATA_DIR") or ROOT).resolve()
DB_PATH = Path(os.environ["DMS_DB_PATH"]).resolve() if os.environ.get("DMS_DB_PATH") else DATA_DIR / "department.db"
HOST = os.environ.get("DMS_HOST") or ("0.0.0.0" if PRODUCTION else "127.0.0.1")
PORT = int(os.environ.get("PORT") or os.environ.get("DMS_PORT") or 3000)
TRUST_PROXY = env_flag("DMS_TRUST_PROXY", PRODUCTION)   # read X-Forwarded-For / -Proto from the host's proxy
BACKUPS = env_flag("DMS_BACKUPS", True)                  # daily copy of the database, last 7 kept

# ---- Login settings (put them in .env locally, or in your host's Environment Variables) ----
ADMIN_USER = os.environ.get("DMS_ADMIN_USER", "vishnu")
ADMIN_PASSWORD = os.environ.get("DMS_ADMIN_PASSWORD")   # required on first run in production
RESET_ADMIN_PASSWORD = env_flag("DMS_RESET_ADMIN_PASSWORD", False)
SESSION_TTL = 8 * 3600          # a login stays valid for 8 hours
MAX_FAILED_LOGINS = 5           # lock after 5 wrong passwords...
LOCK_SECONDS = 300              # ...for 5 minutes
PBKDF2_ROUNDS = 200_000
REQUEST_TIMEOUT = 20            # seconds a client may stall before the connection is dropped

FAILED_LOGINS = {}              # (ip, username) -> {count, locked_until}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[0-9+\-()\s]{6,20}$")


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


# --------------------------------------------------------------------------
# Database helpers
# --------------------------------------------------------------------------
@contextmanager
def db_session():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def hash_password(password, salt=None, rounds=PBKDF2_ROUNDS):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), rounds)
    return f"pbkdf2_sha256${rounds}${salt}${digest.hex()}"


def verify_password(password, stored):
    try:
        _, rounds, salt, expected = stored.split("$")
        candidate = hash_password(password, salt, int(rounds)).split("$")[3]
        return hmac.compare_digest(candidate, expected)
    except Exception:
        return False


DUMMY_HASH = hash_password("not-a-real-password")


def initialize_database():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db_session() as db:
        try:
            db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            full_name TEXT,
            password_hash TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            roll_no TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            email TEXT,
            department TEXT NOT NULL,
            year_level TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS faculty (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT,
            subject TEXT NOT NULL,
            phone TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_code TEXT NOT NULL UNIQUE,
            course_name TEXT NOT NULL,
            duration TEXT,
            faculty_name TEXT
        );
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            attendance_date TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('Present','Absent')),
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE,
            UNIQUE(student_id, attendance_date)
        );
        """)

        # --- Upgrade older databases: courses get a teacher link + active flag ---
        cols = {r["name"] for r in db.execute("PRAGMA table_info(courses)")}
        if "is_active" not in cols:
            db.execute("ALTER TABLE courses ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
        if "faculty_id" not in cols:
            db.execute("ALTER TABLE courses ADD COLUMN faculty_id INTEGER REFERENCES faculty(id) ON DELETE SET NULL")
        db.execute("""UPDATE courses SET faculty_id =
                      (SELECT f.id FROM faculty f WHERE lower(f.name) = lower(courses.faculty_name) LIMIT 1)
                      WHERE faculty_id IS NULL AND faculty_name IS NOT NULL""")

        if db.execute("SELECT COUNT(*) FROM courses").fetchone()[0] == 0:
            db.execute("INSERT INTO courses(course_code,course_name,duration) VALUES('CSE101','Computer Fundamentals','1 Semester')")
            db.execute("INSERT INTO courses(course_code,course_name,duration) VALUES('CSE102','Programming in C','1 Semester')")

        # --- Admin account (password is stored hashed) ---
        users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if users == 0:
            password = ADMIN_PASSWORD
            if not password:
                if PRODUCTION:
                    raise SystemExit("First run: set the DMS_ADMIN_USER and DMS_ADMIN_PASSWORD environment variables on your host, then restart.")
                password = "vishnu@123"
                print("WARNING: using the default local password. Set DMS_ADMIN_PASSWORD in .env.")
            if len(password) < 8:
                raise SystemExit("DMS_ADMIN_PASSWORD must be at least 8 characters.")
            db.execute("INSERT INTO users(username,full_name,password_hash) VALUES(?,?,?)",
                       (ADMIN_USER, "Administrator", hash_password(password)))
            print(f"Created admin account '{ADMIN_USER}'. Change the password after logging in (Account page).")
        elif RESET_ADMIN_PASSWORD:
            if not ADMIN_PASSWORD or len(ADMIN_PASSWORD) < 8:
                raise SystemExit("To reset, set DMS_ADMIN_PASSWORD (at least 8 characters).")
            row = db.execute("SELECT id FROM users WHERE username=?", (ADMIN_USER,)).fetchone()
            if row:
                db.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(ADMIN_PASSWORD), row["id"]))
                db.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
            else:
                db.execute("INSERT INTO users(username,full_name,password_hash) VALUES(?,?,?)",
                           (ADMIN_USER, "Administrator", hash_password(ADMIN_PASSWORD)))
            print(f"Admin '{ADMIN_USER}' password was reset. Now set DMS_RESET_ADMIN_PASSWORD=false.")


def backup_database():
    """Consistent copy of the database into <data dir>/backups, keeping the newest 7."""
    folder = DB_PATH.parent / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"department-{datetime.now():%Y%m%d-%H%M%S}.db"
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    for old in sorted(folder.glob("department-*.db"))[:-7]:
        old.unlink(missing_ok=True)


def backup_loop():
    while True:
        time.sleep(24 * 3600)
        try:
            backup_database()
        except Exception:
            traceback.print_exc()


# --------------------------------------------------------------------------
# Validation helpers
# --------------------------------------------------------------------------
def text(data, key, label, required=False, maxlen=120):
    value = str(data.get(key) if data.get(key) is not None else "").strip()
    if required and not value:
        raise ApiError(f"{label} is required.")
    if len(value) > maxlen:
        raise ApiError(f"{label} is too long (max {maxlen} characters).")
    return value or None


def check_email(value):
    if value and not EMAIL_RE.match(value):
        raise ApiError("Enter a valid email address.")
    return value


def check_phone(value):
    if value and not PHONE_RE.match(value):
        raise ApiError("Enter a valid phone number (digits, spaces, + - ( ) only).")
    return value


def check_date(value):
    try:
        datetime.strptime(str(value), "%Y-%m-%d")
    except ValueError:
        raise ApiError("Enter a valid date (YYYY-MM-DD).")
    return str(value)


def check_status(value):
    if value not in ("Present", "Absent"):
        raise ApiError("Status must be Present or Absent.")
    return value


def record_id(args):
    try:
        return int(args[0])
    except (IndexError, ValueError):
        raise ApiError("Invalid record ID.")


def student_values(data):
    return (text(data, "roll_no", "Roll number", True, 30),
            text(data, "name", "Student name", True, 100),
            check_email(text(data, "email", "Email", maxlen=120)),
            text(data, "department", "Department", True, 80),
            text(data, "year_level", "Year", maxlen=30))


def faculty_values(data):
    return (text(data, "name", "Faculty name", True, 100),
            check_email(text(data, "email", "Email", maxlen=120)),
            text(data, "subject", "Subject", True, 100),
            check_phone(text(data, "phone", "Phone", maxlen=20)))


def course_values(db, data):
    code = text(data, "course_code", "Course code", True, 30)
    name = text(data, "course_name", "Course name", True, 120)
    duration = text(data, "duration", "Duration", maxlen=50)
    raw = data.get("faculty_id")
    faculty_id, faculty_name = None, None
    if raw not in (None, "", 0, "0"):
        try:
            faculty_id = int(raw)
        except (TypeError, ValueError):
            raise ApiError("Selected teacher is invalid.")
        row = db.execute("SELECT name FROM faculty WHERE id=?", (faculty_id,)).fetchone()
        if not row:
            raise ApiError("Selected teacher was not found.")
        faculty_name = row["name"]
    flag = str(data.get("is_active", "1")).strip().lower()
    if flag in ("1", "true", "on", "active", "yes"):
        active = 1
    elif flag in ("0", "false", "off", "inactive", "no"):
        active = 0
    else:
        raise ApiError("Course status must be Active or Inactive.")
    return code, name, duration, faculty_id, faculty_name, active


COURSE_SELECT = """SELECT c.id, c.course_code, c.course_name, c.duration, c.is_active, c.faculty_id,
        f.name AS faculty_name, f.email AS faculty_email, f.phone AS faculty_phone, f.subject AS faculty_subject
        FROM courses c LEFT JOIN faculty f ON f.id = c.faculty_id"""


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    timeout = REQUEST_TIMEOUT
    server_version = "DMS"
    sys_version = ""

    # ---------- low-level helpers ----------
    def client_ip(self):
        if TRUST_PROXY:
            forwarded = self.headers.get("X-Forwarded-For", "")
            if forwarded:
                return forwarded.split(",")[-1].strip()      # entry added by the nearest proxy
        return self.client_address[0]

    def is_https(self):
        if TRUST_PROXY:
            return self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() == "https"
        return False

    def security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
                         "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
                         "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
        if self.is_https():
            self.send_header("Strict-Transport-Security", "max-age=31536000")

    def session_cookie(self, value, max_age):
        secure = "; Secure" if self.is_https() else ""
        return f"dms_session={value}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{secure}"

    def send_json(self, data, status=200, headers=None):
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.security_headers()
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def body_json(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length > 1_000_000:
            raise ApiError("Request body is too large.", 413)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            raise ApiError("Invalid request data.")
        if not isinstance(data, dict):
            raise ApiError("Invalid request data.")
        return data

    def session_id(self):
        cookie = SimpleCookie()
        cookie.load(self.headers.get("Cookie", ""))
        morsel = cookie.get("dms_session")
        return morsel.value if morsel else None

    def current_session(self):
        sid = self.session_id()
        if not sid:
            return None
        token = hashlib.sha256(sid.encode()).hexdigest()
        with db_session() as db:
            row = db.execute("""SELECT u.id AS user_id, u.username, COALESCE(u.full_name, u.username) AS full_name, s.expires
                                FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash=?""", (token,)).fetchone()
            if row and row["expires"] > time.time():
                return dict(row)
            if row:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (token,))
        return None

    # ---------- routing ----------
    def handle_request(self, method):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path.startswith("/api/"):
                self.route_api(method, path[5:], parse_qs(parsed.query))
            elif method == "GET":
                self.serve_static(path)
            else:
                raise ApiError("Not found.", 404)
        except ApiError as err:
            self.send_json({"message": err.message}, err.status)
        except sqlite3.IntegrityError as exc:
            msg = str(exc)
            if "students.roll_no" in msg:
                self.send_json({"message": "That roll number already exists."}, 409)
            elif "courses.course_code" in msg:
                self.send_json({"message": "That course code already exists."}, 409)
            elif "users.username" in msg:
                self.send_json({"message": "That username already exists."}, 409)
            elif "FOREIGN KEY" in msg:
                self.send_json({"message": "A selected student or teacher was not found."}, 400)
            else:
                self.send_json({"message": "That record could not be saved (duplicate or invalid data)."}, 409)
        except Exception:
            traceback.print_exc()
            self.send_json({"message": "Server error. Please try again."}, 500)

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def do_PUT(self):
        self.handle_request("PUT")

    def do_DELETE(self):
        self.handle_request("DELETE")

    def route_api(self, method, route, query):
        parts = [p for p in route.split("/") if p]
        resource = parts[0] if parts else ""
        if not re.fullmatch(r"[a-z-]+", resource or ""):
            raise ApiError("Not found.", 404)

        # ----- public endpoints -----
        if method == "GET" and resource == "health":
            with db_session() as db:
                db.execute("SELECT 1")
            return self.send_json({"ok": True})
        if method == "GET" and resource == "me":
            s = self.current_session()
            return self.send_json({"loggedIn": bool(s),
                                   "username": s["username"] if s else None,
                                   "fullName": s["full_name"] if s else None})
        if method == "POST" and resource == "login":
            return self.do_login(self.body_json())
        if method == "POST" and resource == "logout":
            sid = self.session_id()
            if sid:
                with db_session() as db:
                    db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(sid.encode()).hexdigest(),))
            return self.send_json({"message": "Logged out"}, headers={"Set-Cookie": self.session_cookie("", 0)})

        # ----- everything below needs a valid login -----
        session = self.current_session()
        if not session:
            raise ApiError("Please log in again.", 401)
        handler = getattr(self, f"{method.lower()}_{resource.replace('-', '_')}", None)
        if method not in ("GET", "POST", "PUT", "DELETE") or not handler:
            raise ApiError("Not found.", 404)
        data = self.body_json() if method in ("POST", "PUT") else {}
        with db_session() as db:
            result = handler(db, parts[1:], data, query, session)
        status, payload = result if isinstance(result, tuple) else (200, result)
        self.send_json(payload, status)

    # ---------- static files ----------
    def serve_static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        try:
            file_path = (PUBLIC / path.lstrip("/")).resolve()
            ok = PUBLIC.resolve() in file_path.parents and file_path.is_file()
        except (ValueError, OSError):
            ok = False
        if not ok:
            raise ApiError("Not found.", 404)
        content = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(str(file_path))[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.security_headers()
        self.end_headers()
        self.wfile.write(content)

    # ---------- login / account ----------
    def do_login(self, data):
        username = str(data.get("username", "")).strip()
        password = str(data.get("password", ""))
        if not username or not password:
            raise ApiError("Enter your username and password.")
        key = (self.client_ip(), username.lower())
        now = time.time()
        record = FAILED_LOGINS.get(key)
        if record and record["locked_until"] > now:
            wait = int(record["locked_until"] - now) + 1
            raise ApiError(f"Too many failed attempts. Try again in {wait} seconds.", 429)

        with db_session() as db:
            user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            valid = verify_password(password, user["password_hash"] if user else DUMMY_HASH) and user is not None
            if not valid:
                record = FAILED_LOGINS.setdefault(key, {"count": 0, "locked_until": 0})
                record["count"] += 1
                if record["count"] >= MAX_FAILED_LOGINS:
                    record["count"] = 0
                    record["locked_until"] = now + LOCK_SECONDS
                    raise ApiError("Too many failed attempts. Login is locked for 5 minutes.", 429)
                raise ApiError("Invalid username or password.", 401)
            FAILED_LOGINS.pop(key, None)
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            sid = secrets.token_urlsafe(32)
            db.execute("INSERT INTO sessions(token_hash,user_id,expires) VALUES(?,?,?)",
                       (hashlib.sha256(sid.encode()).hexdigest(), user["id"], now + SESSION_TTL))
        self.send_json({"message": "Login successful", "username": user["username"],
                        "fullName": user["full_name"] or user["username"]},
                       headers={"Set-Cookie": self.session_cookie(sid, SESSION_TTL)})

    def post_change_password(self, db, args, data, query, session):
        current = str(data.get("current_password", ""))
        new = str(data.get("new_password", ""))
        user = db.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not user or not verify_password(current, user["password_hash"]):
            raise ApiError("Current password is incorrect.")
        if len(new) < 8:
            raise ApiError("New password must be at least 8 characters.")
        if new == current:
            raise ApiError("New password must be different from the current one.")
        db.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(new), user["id"]))
        keep = self.session_id()
        db.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
                   (user["id"], hashlib.sha256((keep or "").encode()).hexdigest()))
        return {"message": "Password changed successfully."}

    # ---------- dashboard ----------
    def get_dashboard(self, db, args, data, query, session):
        today = datetime.now().strftime("%Y-%m-%d")
        one = lambda sql, p=(): db.execute(sql, p).fetchone()[0]
        return {"students": one("SELECT COUNT(*) FROM students"),
                "faculty": one("SELECT COUNT(*) FROM faculty"),
                "courses": one("SELECT COUNT(*) FROM courses"),
                "activeCourses": one("SELECT COUNT(*) FROM courses WHERE is_active=1"),
                "presentToday": one("SELECT COUNT(*) FROM attendance WHERE attendance_date=? AND status='Present'", (today,)),
                "absentToday": one("SELECT COUNT(*) FROM attendance WHERE attendance_date=? AND status='Absent'", (today,))}

    # ---------- students ----------
    def get_students(self, db, args, data, query, session):
        return [dict(r) for r in db.execute("SELECT * FROM students ORDER BY id DESC")]

    def post_students(self, db, args, data, query, session):
        cur = db.execute("INSERT INTO students(roll_no,name,email,department,year_level) VALUES(?,?,?,?,?)",
                         student_values(data))
        return 201, {"id": cur.lastrowid, "message": "Student added successfully."}

    def put_students(self, db, args, data, query, session):
        cur = db.execute("UPDATE students SET roll_no=?,name=?,email=?,department=?,year_level=? WHERE id=?",
                         student_values(data) + (record_id(args),))
        if cur.rowcount == 0:
            raise ApiError("Student not found.", 404)
        return {"message": "Student updated successfully."}

    def delete_students(self, db, args, data, query, session):
        cur = db.execute("DELETE FROM students WHERE id=?", (record_id(args),))
        if cur.rowcount == 0:
            raise ApiError("Student not found.", 404)
        return {"message": "Student deleted successfully."}

    # ---------- faculty ----------
    def get_faculty(self, db, args, data, query, session):
        rows = db.execute("""SELECT f.*,
              (SELECT COUNT(*) FROM courses c WHERE c.faculty_id=f.id) AS course_count,
              (SELECT group_concat(c.course_code, ', ') FROM courses c WHERE c.faculty_id=f.id) AS course_codes
              FROM faculty f ORDER BY f.id DESC""")
        return [dict(r) for r in rows]

    def post_faculty(self, db, args, data, query, session):
        cur = db.execute("INSERT INTO faculty(name,email,subject,phone) VALUES(?,?,?,?)", faculty_values(data))
        return 201, {"id": cur.lastrowid, "message": "Faculty added successfully."}

    def put_faculty(self, db, args, data, query, session):
        fid = record_id(args)
        values = faculty_values(data)
        cur = db.execute("UPDATE faculty SET name=?,email=?,subject=?,phone=? WHERE id=?", values + (fid,))
        if cur.rowcount == 0:
            raise ApiError("Faculty not found.", 404)
        db.execute("UPDATE courses SET faculty_name=? WHERE faculty_id=?", (values[0], fid))
        return {"message": "Faculty updated successfully."}

    def delete_faculty(self, db, args, data, query, session):
        fid = record_id(args)
        freed = db.execute("UPDATE courses SET faculty_id=NULL, faculty_name=NULL WHERE faculty_id=?", (fid,)).rowcount
        cur = db.execute("DELETE FROM faculty WHERE id=?", (fid,))
        if cur.rowcount == 0:
            raise ApiError("Faculty not found.", 404)
        note = f" {freed} course(s) now have no teacher assigned." if freed else ""
        return {"message": "Faculty deleted successfully." + note}

    # ---------- courses ----------
    def get_courses(self, db, args, data, query, session):
        if args:
            row = db.execute(COURSE_SELECT + " WHERE c.id=?", (record_id(args),)).fetchone()
            if not row:
                raise ApiError("Course not found.", 404)
            return dict(row)
        return [dict(r) for r in db.execute(COURSE_SELECT + " ORDER BY c.id DESC")]

    def post_courses(self, db, args, data, query, session):
        code, name, duration, fid, fname, active = course_values(db, data)
        cur = db.execute("INSERT INTO courses(course_code,course_name,duration,faculty_id,faculty_name,is_active) VALUES(?,?,?,?,?,?)",
                         (code, name, duration, fid, fname, active))
        return 201, {"id": cur.lastrowid, "message": "Course added successfully."}

    def put_courses(self, db, args, data, query, session):
        cid = record_id(args)
        code, name, duration, fid, fname, active = course_values(db, data)
        cur = db.execute("UPDATE courses SET course_code=?,course_name=?,duration=?,faculty_id=?,faculty_name=?,is_active=? WHERE id=?",
                         (code, name, duration, fid, fname, active, cid))
        if cur.rowcount == 0:
            raise ApiError("Course not found.", 404)
        return {"message": "Course updated successfully."}

    def delete_courses(self, db, args, data, query, session):
        cur = db.execute("DELETE FROM courses WHERE id=?", (record_id(args),))
        if cur.rowcount == 0:
            raise ApiError("Course not found.", 404)
        return {"message": "Course deleted successfully."}

    # ---------- attendance ----------
    UPSERT = """INSERT INTO attendance(student_id,attendance_date,status) VALUES(?,?,?)
                ON CONFLICT(student_id,attendance_date) DO UPDATE SET status=excluded.status"""

    def get_attendance(self, db, args, data, query, session):
        sql = """SELECT a.id, a.student_id, s.roll_no, s.name, a.attendance_date, a.status
                 FROM attendance a JOIN students s ON s.id=a.student_id"""
        where, params = [], []
        date = (query.get("date") or [""])[0]
        if date:
            where.append("a.attendance_date=?")
            params.append(check_date(date))
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY a.attendance_date DESC, s.roll_no, a.id DESC LIMIT " + ("5000" if date else "200")
        return [dict(r) for r in db.execute(sql, params)]

    def post_attendance(self, db, args, data, query, session):
        if args == ["bulk"]:
            date = check_date(data.get("attendance_date", ""))
            records = data.get("records")
            if not isinstance(records, list) or not records:
                raise ApiError("Select at least one student.")
            if len(records) > 5000:
                raise ApiError("Too many records in one request.")
            rows = []
            for rec in records:
                try:
                    rows.append((int(rec.get("student_id")), date, check_status(rec.get("status"))))
                except (TypeError, ValueError, AttributeError):
                    raise ApiError("Invalid attendance record.")
            db.executemany(self.UPSERT, rows)
            return {"saved": len(rows), "message": f"Attendance saved for {len(rows)} student(s)."}
        try:
            student_id = int(data.get("student_id"))
        except (TypeError, ValueError):
            raise ApiError("Choose a student, valid date and status.")
        db.execute(self.UPSERT, (student_id, check_date(data.get("attendance_date", "")), check_status(data.get("status"))))
        return {"message": "Attendance saved successfully."}

    def delete_attendance(self, db, args, data, query, session):
        cur = db.execute("DELETE FROM attendance WHERE id=?", (record_id(args),))
        if cur.rowcount == 0:
            raise ApiError("Attendance record not found.", 404)
        return {"message": "Attendance record deleted."}

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args))


if __name__ == "__main__":
    if not (PUBLIC / "index.html").is_file():
        raise SystemExit("Cannot find public/index.html. Keep index.html, app.js and style.css inside a folder named 'public' next to server.py.")
    initialize_database()
    if BACKUPS:
        try:
            backup_database()
        except Exception:
            traceback.print_exc()
        threading.Thread(target=backup_loop, daemon=True).start()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    httpd.daemon_threads = True

    def stop(*_):
        print("\nShutting down...")
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print("Department Management System is ready.")
    print(f"Mode: {'production' if PRODUCTION else 'local'} | Database: {DB_PATH}")
    print(f"Listening on http://{HOST}:{PORT}")
    httpd.serve_forever()
    httpd.server_close()
    print("Server stopped.")
