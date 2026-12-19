#!/usr/bin/env python3
"""Pak Maweshi backend (runs on the phone in Termux). Python standard library only.

Stores users, ads, premium, banners in SQLite (maweshi.db).
Stores ad pictures in an Appwrite Storage bucket (server-side key, never sent to the browser).
Run:  python3 maweshi_server.py
"""
import base64
import hashlib
import json
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))


def load_cfg():
    cfg = {}
    p = os.path.join(HERE, "server_config.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            cfg = json.load(f)
    # environment variables win
    cfg["port"] = int(os.environ.get("PM_PORT", cfg.get("port", 8791)))
    cfg["admin_email"] = os.environ.get("PM_ADMIN_EMAIL", cfg.get("admin_email", "drrafiullahtajazai@gmail.com")).strip().lower()
    cfg["admin_password"] = os.environ.get("PM_ADMIN_PASSWORD", cfg.get("admin_password", ""))
    cfg["db"] = os.environ.get("PM_DB", cfg.get("db", os.path.join(HERE, "maweshi.db")))
    cfg["uploads_dir"] = os.path.join(HERE, "uploads")
    aw = cfg.get("appwrite", {})
    for k, env in (("endpoint", "AW_ENDPOINT"), ("project", "AW_PROJECT"), ("bucket", "AW_BUCKET"), ("key", "AW_KEY")):
        aw[k] = os.environ.get(env, aw.get(k, "")).strip()
    aw["endpoint"] = aw["endpoint"].rstrip("/")
    cfg["appwrite"] = aw
    sm = cfg.get("smtp", {})
    for k, env in (("host", "SMTP_HOST"), ("port", "SMTP_PORT"), ("user", "SMTP_USER"), ("password", "SMTP_PASSWORD")):
        sm[k] = str(os.environ.get(env, sm.get(k, "")) or "").strip()
    sm["host"] = sm["host"] or "smtp.gmail.com"
    sm["port"] = int(sm["port"] or 465)
    sm["from_name"] = sm.get("from_name") or "Pak Maweshi"
    cfg["smtp"] = sm
    return cfg


CFG = load_cfg()
AW = CFG["appwrite"]
AW_ON = all(AW.get(k) for k in ("endpoint", "project", "bucket", "key"))
ADMIN_EMAIL = CFG["admin_email"]
SM = CFG["smtp"]
SMTP_ON = bool(SM["user"] and SM["password"])
CODE_MINUTES, CODE_TRIES, CODE_COOLDOWN = 15, 5, 60

MAX_JSON = 64 * 1024
MAX_IMG = 2 * 1024 * 1024
FREE_DAILY, PREMIUM_DAILY, ADMIN_DAILY = 5, 20, 200
SESSION_DAYS = 60

SCHEMA = """
create table if not exists users(
  id integer primary key autoincrement, email text unique not null, name text default '',
  salt text not null, pw text not null, created text not null);
create table if not exists sessions(
  token text primary key, user_id integer not null references users(id) on delete cascade, created text not null);
create table if not exists ads(
  id text primary key, user_id integer not null references users(id) on delete cascade,
  animal text not null, title text not null, price integer not null, province text, city text not null,
  age text, weight integer, phone text not null, descr text, images text not null default '[]',
  featured integer not null default 0, created_at text not null, views integer not null default 0);
create index if not exists ads_created on ads(created_at desc);
create index if not exists ads_filter on ads(animal, city, price);
create table if not exists premium(user_id integer primary key references users(id) on delete cascade, until text not null);
create table if not exists banners(
  id integer primary key autoincrement, title text not null, text text, link text, image text,
  until text not null, created_at text not null);
create table if not exists links(
  id integer primary key autoincrement, title text not null, url text not null, created_at text not null);
create table if not exists visits(day text not null, vid text not null, primary key(day, vid));
create table if not exists adviews(day text not null, vid text not null, ad_id text not null, primary key(day, vid, ad_id));
create table if not exists codes(
  email text not null, purpose text not null, h text not null, expires text not null,
  tries integer not null default 0, sent text not null, primary key(email, purpose));
"""


def db():
    c = sqlite3.connect(CFG["db"], timeout=20)
    c.row_factory = sqlite3.Row
    c.execute("pragma foreign_keys=on")
    return c


def now():
    return datetime.now(timezone.utc)


def pk_day(back=0):
    """calendar day in Pakistan time (UTC+5), `back` days ago, as YYYY-MM-DD"""
    return (now() + timedelta(hours=5) - timedelta(days=back)).strftime("%Y-%m-%d")


def iso(d):
    return d.isoformat(timespec="seconds")


def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 150000).hex()


def init_db():
    with db() as c:
        c.executescript(SCHEMA)
        c.execute("pragma journal_mode=wal")
        # accounts made before email verification existed stay verified (default 1); new signups set 0 explicitly
        if not any(r["name"] == "verified" for r in c.execute("pragma table_info(users)")):
            c.execute("alter table users add column verified integer not null default 1")
        if not any(r["name"] == "views" for r in c.execute("pragma table_info(ads)")):
            c.execute("alter table ads add column views integer not null default 0")
        c.execute("update users set verified=1 where email=?", (ADMIN_EMAIL,))
        if CFG["admin_password"]:
            row = c.execute("select id from users where email=?", (ADMIN_EMAIL,)).fetchone()
            salt = secrets.token_hex(16)
            h = hash_pw(CFG["admin_password"], salt)
            if row:
                c.execute("update users set salt=?, pw=? where id=?", (salt, h, row["id"]))
            else:
                c.execute("insert into users(email,name,salt,pw,created) values(?,?,?,?,?)",
                          (ADMIN_EMAIL, "Admin", salt, h, iso(now())))
            print("admin account ready:", ADMIN_EMAIL)
        elif not c.execute("select 1 from users where email=?", (ADMIN_EMAIL,)).fetchone():
            print("WARNING: no admin password set. Put admin_password in server_config.json and restart.")


# ---------- Appwrite storage ----------
def sniff(data):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None, None


def aw_headers():
    return {"X-Appwrite-Project": AW["project"], "X-Appwrite-Key": AW["key"], "User-Agent": "maweshi-phone"}


def aw_public(fid):
    return f"{AW['endpoint']}/storage/buckets/{AW['bucket']}/files/{fid}/view?project={AW['project']}"


def aw_upload(data, ctype, ext):
    fid = "pm_" + secrets.token_hex(14)  # "pm_" keeps these files apart from other projects in the same bucket
    b = "----pm" + secrets.token_hex(12)
    out = []

    def field(name, value):
        out.append(f'--{b}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())

    field("fileId", fid)
    field("permissions[]", 'read("any")')
    out.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fid}.{ext}"\r\nContent-Type: {ctype}\r\n\r\n'.encode())
    out.append(data)
    out.append(f"\r\n--{b}--\r\n".encode())
    h = aw_headers()
    h["Content-Type"] = "multipart/form-data; boundary=" + b
    req = urllib.request.Request(f"{AW['endpoint']}/storage/buckets/{AW['bucket']}/files", data=b"".join(out), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            j = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError("appwrite " + str(e.code) + ": " + e.read().decode("utf-8", "replace")[:300])
    return aw_public(j["$id"])


def local_save(data, ext):
    os.makedirs(CFG["uploads_dir"], exist_ok=True)
    name = secrets.token_hex(12) + "." + ext
    with open(os.path.join(CFG["uploads_dir"], name), "wb") as f:
        f.write(data)
    return "/u/" + name


def image_ok(u):
    if not isinstance(u, str) or len(u) > 400:
        return False
    if u.startswith("/u/"):
        return re.fullmatch(r"/u/[a-f0-9]{24}\.(jpg|png|webp)", u) is not None
    return AW_ON and u.startswith(f"{AW['endpoint']}/storage/buckets/{AW['bucket']}/files/pm_")


def drop_images(urls):
    def work():
        for u in urls:
            try:
                if u.startswith("/u/"):
                    p = os.path.join(CFG["uploads_dir"], os.path.basename(u))
                    if os.path.exists(p):
                        os.remove(p)
                elif AW_ON:
                    m = re.search(r"/files/(pm_[A-Za-z0-9]+)/view", u)
                    if m:
                        req = urllib.request.Request(f"{AW['endpoint']}/storage/buckets/{AW['bucket']}/files/{m.group(1)}",
                                                     headers=aw_headers(), method="DELETE")
                        urllib.request.urlopen(req, timeout=30).read()
            except Exception as e:  # best effort
                print("image cleanup failed:", e)
    threading.Thread(target=work, daemon=True).start()


# ---------- helpers ----------
class ApiError(Exception):
    def __init__(self, code, msg):
        self.code, self.msg = code, msg


FAILS = {}


def throttle(key):
    t = time.time()
    n, t0 = FAILS.get(key, (0, t))
    if t - t0 > 600:
        n, t0 = 0, t
    if n >= 8:
        raise ApiError(429, "too_many_attempts")
    return n, t0


RATE = {}


def rate(key, limit, window):
    t = time.time()
    hits = [x for x in RATE.get(key, []) if t - x < window]
    if len(hits) >= limit:
        RATE[key] = hits
        raise ApiError(429, "too_many_attempts")
    hits.append(t)
    RATE[key] = hits


def code_hash(email, purpose, code):
    return hashlib.sha256(("%s:%s:%s" % (email, purpose, code)).encode()).hexdigest()


def issue_code(c, email, purpose):
    r = c.execute("select sent from codes where email=? and purpose=?", (email, purpose)).fetchone()
    if r and (now() - datetime.fromisoformat(r["sent"])).total_seconds() < CODE_COOLDOWN:
        raise ApiError(429, "wait_a_minute")
    code = "%06d" % secrets.randbelow(1000000)
    c.execute("insert or replace into codes(email,purpose,h,expires,tries,sent) values(?,?,?,?,0,?)",
              (email, purpose, code_hash(email, purpose, code), iso(now() + timedelta(minutes=CODE_MINUTES)), iso(now())))
    return code


def check_code(c, email, purpose, code):
    r = c.execute("select * from codes where email=? and purpose=?", (email, purpose)).fetchone()
    if not r:
        raise ApiError(400, "bad_code")
    if r["expires"] < iso(now()):
        c.execute("delete from codes where email=? and purpose=?", (email, purpose))
        c.commit()
        raise ApiError(400, "code_expired")
    if r["tries"] >= CODE_TRIES:
        raise ApiError(429, "too_many_attempts")
    if not secrets.compare_digest(r["h"], code_hash(email, purpose, code)):
        c.execute("update codes set tries=tries+1 where email=? and purpose=?", (email, purpose))
        c.commit()  # keep the counter even though we raise
        raise ApiError(400, "bad_code")
    c.execute("delete from codes where email=? and purpose=?", (email, purpose))


def send_mail(to, subject, body):
    m = EmailMessage()
    m["From"] = formataddr((SM["from_name"], SM["user"]))
    m["To"] = to
    m["Subject"] = subject
    m.set_content(body)
    if SM["port"] == 587:
        with smtplib.SMTP(SM["host"], 587, timeout=20) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(SM["user"], SM["password"])
            s.send_message(m)
    else:
        with smtplib.SMTP_SSL(SM["host"], SM["port"], timeout=20, context=ssl.create_default_context()) as s:
            s.login(SM["user"], SM["password"])
            s.send_message(m)


def user_json(u):
    return {"id": u["id"], "email": u["email"], "name": u["name"] or ""}


def premium_until(c, uid):
    r = c.execute("select until from premium where user_id=?", (uid,)).fetchone()
    if r and r["until"] > iso(now()):
        return r["until"]
    return None


def ad_json(r):
    d = dict(r)
    d["images"] = json.loads(d["images"] or "[]")
    d["featured"] = bool(d["featured"])
    return d


def clean(s, n):
    return str(s or "").strip()[:n]


class H(BaseHTTPRequestHandler):
    server_version = "Maweshi/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % a))

    # ---- plumbing
    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, bypass-tunnel-reminder")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Max-Age", "86400")

    def send_json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self, limit):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            self.rfile.read(min(n, limit))
            raise ApiError(413, "too_large")
        return self.rfile.read(n) if n else b""

    def json_body(self):
        raw = self.body(MAX_JSON)
        try:
            j = json.loads(raw or b"{}")
        except ValueError:
            raise ApiError(400, "bad_json")
        if not isinstance(j, dict):
            raise ApiError(400, "bad_json")
        return j

    def ip(self):
        return (self.headers.get("CF-Connecting-IP") or self.client_address[0])[:64]

    def queue_code(self, c, email, purpose):
        code = issue_code(c, email, purpose)
        if purpose == "verify":
            subj = "پاک مویشی: ای میل کی تصدیق"
            txt = ("آپ کا تصدیقی کوڈ: %s\nیہ کوڈ %d منٹ تک چلے گا۔ اگر آپ نے پاک مویشی پر اکاؤنٹ نہیں بنایا تو اس ای میل کو نظر انداز کر دیں۔\n\n"
                   "Your Pak Maweshi verification code: %s (valid %d minutes).") % (code, CODE_MINUTES, code, CODE_MINUTES)
        else:
            subj = "پاک مویشی: پاس ورڈ بدلنے کا کوڈ"
            txt = ("پاس ورڈ بدلنے کا کوڈ: %s\nیہ کوڈ %d منٹ تک چلے گا۔ اگر آپ نے یہ درخواست نہیں کی تو اس ای میل کو نظر انداز کر دیں۔\n\n"
                   "Your Pak Maweshi password reset code: %s (valid %d minutes).") % (code, CODE_MINUTES, code, CODE_MINUTES)
        self.outbox = (email, subj, txt)

    def auth(self, c, required=True):
        h = self.headers.get("Authorization", "")
        tok = h[7:].strip() if h.startswith("Bearer ") else ""
        u = None
        if tok:
            u = c.execute("select u.* from sessions s join users u on u.id=s.user_id where s.token=? and s.created>?",
                          (tok, iso(now() - timedelta(days=SESSION_DAYS)))).fetchone()
        if required and not u:
            raise ApiError(401, "login_required")
        return u

    def admin(self, c):
        u = self.auth(c)
        if u["email"].lower() != ADMIN_EMAIL:
            raise ApiError(403, "not allowed")
        return u

    def dispatch(self, method):
        try:
            p = urllib.parse.urlparse(self.path)
            path, qs = p.path.rstrip("/") or "/", urllib.parse.parse_qs(p.query)
            if method == "OPTIONS":
                self.send_response(204)
                self.cors()
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path.startswith("/u/") and method == "GET":
                return self.serve_local(path)
            self.outbox = None
            res = self.route(method, path, qs)
            if self.outbox:  # send mail after the database transaction is committed
                try:
                    send_mail(*self.outbox)
                except Exception as e:
                    print("MAIL ERROR", repr(e))
                    raise ApiError(502, "email_failed")
            self.send_json(200, res)
        except ApiError as e:
            self.send_json(e.code, {"error": e.msg})
        except Exception as e:
            print("ERROR", method, self.path, repr(e))
            self.send_json(500, {"error": "server_error"})

    do_GET = lambda self: self.dispatch("GET")
    do_POST = lambda self: self.dispatch("POST")
    do_PUT = lambda self: self.dispatch("PUT")
    do_DELETE = lambda self: self.dispatch("DELETE")
    do_OPTIONS = lambda self: self.dispatch("OPTIONS")

    def serve_local(self, path):
        name = os.path.basename(path)
        f = os.path.join(CFG["uploads_dir"], name)
        if not re.fullmatch(r"[a-f0-9]{24}\.(jpg|png|webp)", name) or not os.path.exists(f):
            raise ApiError(404, "not_found")
        data = open(f, "rb").read()
        self.send_response(200)
        self.cors()
        self.send_header("Content-Type", sniff(data)[0] or "application/octet-stream")
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # ---- routes
    def route(self, method, path, qs):
        with db() as c:
            if path == "/api/ping":
                return {"ok": True, "appwrite": AW_ON}

            if path == "/api/signup" and method == "POST":
                j = self.json_body()
                email, pw, name = clean(j.get("email"), 120).lower(), str(j.get("password") or ""), clean(j.get("name"), 60)
                if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                    raise ApiError(400, "bad_email")
                if len(pw) < 6 or len(pw) > 100:
                    raise ApiError(400, "bad_password")
                if email == ADMIN_EMAIL:
                    raise ApiError(403, "reserved_email")
                if not SMTP_ON:
                    raise ApiError(503, "email_not_configured")
                rate("signup:" + self.ip(), 5, 3600)
                c.execute("delete from users where verified=0 and created<?", (iso(now() - timedelta(days=3)),))
                u = c.execute("select * from users where email=?", (email,)).fetchone()
                if u and u["verified"]:
                    raise ApiError(409, "email_exists")
                salt = secrets.token_hex(16)
                if u:  # an unverified signup can be redone; it never blocks the real owner of the email
                    c.execute("update users set name=?, salt=?, pw=? where id=?", (name, salt, hash_pw(pw, salt), u["id"]))
                else:
                    c.execute("insert into users(email,name,salt,pw,created,verified) values(?,?,?,?,?,0)",
                              (email, name, salt, hash_pw(pw, salt), iso(now())))
                self.queue_code(c, email, "verify")
                return {"need_verify": True, "email": email}

            if path == "/api/verify" and method == "POST":
                j = self.json_body()
                email, code = clean(j.get("email"), 120).lower(), clean(j.get("code"), 10)
                rate("verify:" + self.ip(), 30, 600)
                u = c.execute("select * from users where email=?", (email,)).fetchone()
                if not u or u["verified"]:
                    raise ApiError(400, "bad_code")
                check_code(c, email, "verify", code)
                c.execute("update users set verified=1 where id=?", (u["id"],))
                return self.new_session(c, u["id"])

            if path == "/api/resend" and method == "POST":
                email = clean(self.json_body().get("email"), 120).lower()
                rate("resend:" + self.ip(), 10, 3600)
                u = c.execute("select * from users where email=?", (email,)).fetchone()
                if u and not u["verified"]:
                    self.queue_code(c, email, "verify")
                return {"ok": True}

            if path == "/api/forgot" and method == "POST":
                email = clean(self.json_body().get("email"), 120).lower()
                if not SMTP_ON:
                    raise ApiError(503, "email_not_configured")
                rate("forgot:" + self.ip(), 5, 3600)
                u = c.execute("select * from users where email=?", (email,)).fetchone()
                if u and u["verified"] and email != ADMIN_EMAIL:
                    try:
                        self.queue_code(c, email, "reset")
                    except ApiError as e:  # same answer either way, so the form cannot be used to probe emails
                        if e.msg != "wait_a_minute":
                            raise
                return {"ok": True}

            if path == "/api/reset" and method == "POST":
                j = self.json_body()
                email, code, pw = clean(j.get("email"), 120).lower(), clean(j.get("code"), 10), str(j.get("password") or "")
                if len(pw) < 6 or len(pw) > 100 or email == ADMIN_EMAIL:
                    raise ApiError(400, "bad_password")
                rate("reset:" + self.ip(), 30, 600)
                u = c.execute("select * from users where email=?", (email,)).fetchone()
                if not u or not u["verified"]:
                    raise ApiError(400, "bad_code")
                check_code(c, email, "reset", code)
                salt = secrets.token_hex(16)
                c.execute("update users set salt=?, pw=? where id=?", (salt, hash_pw(pw, salt), u["id"]))
                c.execute("delete from sessions where user_id=?", (u["id"],))
                return self.new_session(c, u["id"])

            if path == "/api/login" and method == "POST":
                j = self.json_body()
                email, pw = clean(j.get("email"), 120).lower(), str(j.get("password") or "")
                key = email
                n, t0 = throttle(key)
                u = c.execute("select * from users where email=?", (email,)).fetchone()
                if not u or not secrets.compare_digest(hash_pw(pw, u["salt"]), u["pw"]):
                    FAILS[key] = (n + 1, t0)
                    raise ApiError(401, "bad_login")
                FAILS.pop(key, None)
                if not u["verified"]:
                    raise ApiError(403, "not_verified")
                return self.new_session(c, u["id"])

            if path == "/api/logout" and method == "POST":
                h = self.headers.get("Authorization", "")
                if h.startswith("Bearer "):
                    c.execute("delete from sessions where token=?", (h[7:].strip(),))
                return {"ok": True}

            if path == "/api/me":
                u = self.auth(c)
                until = premium_until(c, u["id"])
                return {"user": user_json(u), "premium": bool(until), "until": until,
                        "admin": u["email"].lower() == ADMIN_EMAIL}

            if path == "/api/ads" and method == "GET":
                return self.list_ads(c, qs)

            if path == "/api/ads" and method == "POST":
                return self.create_ad(c)

            m = re.fullmatch(r"/api/ads/([a-f0-9]+)", path)
            if m and method == "PUT":
                return self.update_ad(c, m.group(1))
            if m and method == "DELETE":
                u = self.auth(c)
                ad = c.execute("select * from ads where id=?", (m.group(1),)).fetchone()
                if not ad:
                    raise ApiError(404, "not_found")
                if ad["user_id"] != u["id"] and u["email"].lower() != ADMIN_EMAIL:
                    raise ApiError(403, "not allowed")
                c.execute("delete from ads where id=?", (ad["id"],))
                drop_images(json.loads(ad["images"] or "[]"))
                return {"ok": True}

            if path == "/api/upload" and method == "POST":
                u = self.auth(c)
                data = self.body(MAX_IMG)
                ctype, ext = sniff(data)
                if not ctype:
                    raise ApiError(415, "bad_image")
                if AW_ON:
                    try:
                        url = aw_upload(data, ctype, ext)
                    except Exception as e:
                        print("UPLOAD FAILED", e)
                        raise ApiError(502, "storage_failed")
                else:
                    url = local_save(data, ext)
                return {"url": url}

            if path == "/api/banners" and method == "GET":
                rows = c.execute("select id,title,text,link,image,until from banners where until>? order by id desc limit 10",
                                 (iso(now()),)).fetchall()
                return {"data": [dict(r) for r in rows]}

            if path == "/api/links" and method == "GET":
                rows = c.execute("select id,title,url from links order by id desc limit 100").fetchall()
                return {"data": [dict(r) for r in rows]}

            if path == "/api/hit" and method == "POST":
                vid = clean(self.json_body().get("vid"), 40)
                if re.fullmatch(r"[A-Za-z0-9]{8,40}", vid):
                    day = pk_day()
                    if c.execute("select count(*) from visits where day=?", (day,)).fetchone()[0] < 50000:
                        c.execute("insert or ignore into visits(day,vid) values(?,?)", (day, vid))
                return {"ok": True}

            m = re.fullmatch(r"/api/ads/([a-f0-9]+)/view", path)
            if m and method == "POST":
                vid = clean(self.json_body().get("vid"), 40)
                if re.fullmatch(r"[A-Za-z0-9]{8,40}", vid) and c.execute("select 1 from ads where id=?", (m.group(1),)).fetchone():
                    cur = c.execute("insert or ignore into adviews(day,vid,ad_id) values(?,?,?)", (pk_day(), vid, m.group(1)))
                    if cur.rowcount == 1:      # one view per visitor per ad per day
                        c.execute("update ads set views=views+1 where id=?", (m.group(1),))
                return {"ok": True}

            # ---- admin only
            if path == "/api/admin/links" and method == "POST":
                self.admin(c)
                j = self.json_body()
                title, url = clean(j.get("title"), 120), clean(j.get("url"), 400)
                if not title or not re.match(r"https?://", url):
                    raise ApiError(400, "bad_link")
                if c.execute("select count(*) from links").fetchone()[0] >= 100:
                    raise ApiError(400, "too_many_links")
                c.execute("insert into links(title,url,created_at) values(?,?,?)", (title, url, iso(now())))
                return {"ok": True}

            m = re.fullmatch(r"/api/admin/links/(\d+)", path)
            if m and method == "DELETE":
                self.admin(c)
                c.execute("delete from links where id=?", (int(m.group(1)),))
                return {"ok": True}

            if path == "/api/admin/stats" and method == "GET":
                self.admin(c)
                days = [pk_day(i) for i in range(7)]
                vis = {r[0]: r[1] for r in c.execute("select day,count(*) from visits where day>=? group by day", (days[-1],))}
                vws = {r[0]: r[1] for r in c.execute("select day,count(*) from adviews where day>=? group by day", (days[-1],))}
                one = lambda q, *a: c.execute(q, a).fetchone()[0]
                return {"stats": {
                    "today_visitors": vis.get(days[0], 0), "today_views": vws.get(days[0], 0),
                    "week_visitors": one("select count(distinct vid) from visits where day>=?", days[-1]),
                    "total_visitors": one("select count(distinct vid) from visits"),
                    "total_views": one("select coalesce(sum(views),0) from ads"),
                    "ads": one("select count(*) from ads"), "users": one("select count(*) from users"),
                    "days": [{"day": d, "visitors": vis.get(d, 0), "views": vws.get(d, 0)} for d in days],
                    "top": [dict(r) for r in c.execute("select id,title,views from ads where views>0 order by views desc limit 10")]}}

            if path == "/api/admin/premium" and method == "GET":
                self.admin(c)
                rows = c.execute("select u.email, p.until from premium p join users u on u.id=p.user_id order by p.until desc").fetchall()
                return {"data": [dict(r) for r in rows]}

            if path == "/api/admin/premium" and method == "POST":
                self.admin(c)
                j = self.json_body()
                email, months = clean(j.get("email"), 120).lower(), int(j.get("months") or 0)
                if months < 1 or months > 36:
                    raise ApiError(400, "bad_months")
                u = c.execute("select id from users where email=?", (email,)).fetchone()
                if not u:
                    raise ApiError(404, "user not found")
                cur = c.execute("select until from premium where user_id=?", (u["id"],)).fetchone()
                start = now()
                if cur and cur["until"] > iso(start):
                    start = datetime.fromisoformat(cur["until"])
                until = iso(start + timedelta(days=30 * months))
                c.execute("insert into premium(user_id,until) values(?,?) on conflict(user_id) do update set until=excluded.until",
                          (u["id"], until))
                return {"until": until}

            if path == "/api/admin/banners" and method == "GET":
                self.admin(c)
                rows = c.execute("select id,title,until from banners order by id desc limit 50").fetchall()
                return {"data": [dict(r) for r in rows]}

            if path == "/api/admin/banners" and method == "POST":
                self.admin(c)
                j = self.json_body()
                title, days = clean(j.get("title"), 120), int(j.get("days") or 0)
                link, image = clean(j.get("link"), 300), clean(j.get("image"), 400)
                if not title or days not in (7, 15, 30):
                    raise ApiError(400, "bad_banner")
                if link and not re.match(r"https?://", link):
                    raise ApiError(400, "bad_link")
                if image and not image_ok(image):
                    raise ApiError(400, "bad_image")
                c.execute("insert into banners(title,text,link,image,until,created_at) values(?,?,?,?,?,?)",
                          (title, clean(j.get("text"), 200), link, image, iso(now() + timedelta(days=days)), iso(now())))
                return {"ok": True}

            m = re.fullmatch(r"/api/admin/banners/(\d+)", path)
            if m and method == "DELETE":
                self.admin(c)
                r = c.execute("select image from banners where id=?", (int(m.group(1)),)).fetchone()
                c.execute("delete from banners where id=?", (int(m.group(1)),))
                if r and r["image"]:
                    drop_images([r["image"]])
                return {"ok": True}

            if path == "/api/admin/reset" and method == "POST":
                self.admin(c)
                j = self.json_body()
                email, pw = clean(j.get("email"), 120).lower(), str(j.get("password") or "")
                if len(pw) < 6 or email == ADMIN_EMAIL:
                    raise ApiError(400, "bad_request")
                u = c.execute("select id from users where email=?", (email,)).fetchone()
                if not u:
                    raise ApiError(404, "user not found")
                salt = secrets.token_hex(16)
                c.execute("update users set salt=?, pw=? where id=?", (salt, hash_pw(pw, salt), u["id"]))
                c.execute("delete from sessions where user_id=?", (u["id"],))
                return {"ok": True}

        raise ApiError(404, "not_found")

    def new_session(self, c, uid):
        tok = secrets.token_urlsafe(32)
        c.execute("insert into sessions(token,user_id,created) values(?,?,?)", (tok, uid, iso(now())))
        c.execute("delete from sessions where created<?", (iso(now() - timedelta(days=SESSION_DAYS)),))
        u = c.execute("select * from users where id=?", (uid,)).fetchone()
        return {"token": tok, "user": user_json(u), "admin": u["email"].lower() == ADMIN_EMAIL}

    def list_ads(self, c, qs):
        g = lambda k: (qs.get(k) or [""])[0]
        w, a = [], []
        if g("animal"):
            w.append("animal=?"); a.append(g("animal"))
        if g("city"):
            w.append("city=?"); a.append(g("city"))
        elif g("cities"):
            try:
                cities = [str(x) for x in json.loads(g("cities"))][:400]
            except ValueError:
                cities = []
            w.append("city in (%s)" % ",".join("?" * len(cities)) if cities else "0")
            a += cities
        if g("min").isdigit():
            w.append("price>=?"); a.append(int(g("min")))
        if g("max").isdigit() and int(g("max")) > 0:
            w.append("price<=?"); a.append(int(g("max")))
        if g("q"):
            q = g("q")[:80].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            w.append("title like ? escape '\\'"); a.append("%" + q + "%")
        if g("featured") == "1":
            w.append("featured=1")
        if g("mine") == "1":
            u = self.auth(c)
            w.append("user_id=?"); a.append(u["id"])
        order = {"lo": "price asc", "hi": "price desc"}.get(g("sort"), "created_at desc")
        limit = min(int(g("limit")), 100) if g("limit").isdigit() and int(g("limit")) > 0 else 60
        sql = "select * from ads" + (" where " + " and ".join(w) if w else "") + f" order by {order} limit {limit}"
        return {"data": [ad_json(r) for r in c.execute(sql, a).fetchall()]}

    def create_ad(self, c):
        u = self.auth(c)
        j = self.json_body()
        title, city, animal = clean(j.get("title"), 120), clean(j.get("city"), 60), clean(j.get("animal"), 40)
        try:
            price = int(j.get("price"))
        except (TypeError, ValueError):
            price = 0
        phone = clean(j.get("phone"), 20)
        if not title or not city or not animal or price <= 0 or not re.fullmatch(r"\+?\d{6,16}", phone):
            raise ApiError(400, "bad_ad")
        imgs = j.get("images") or []
        if not isinstance(imgs, list) or len(imgs) > 4 or not all(image_ok(x) for x in imgs):
            raise ApiError(400, "bad_image")
        try:
            weight = int(j.get("weight")) if j.get("weight") else None
        except (TypeError, ValueError):
            weight = None
        is_admin = u["email"].lower() == ADMIN_EMAIL
        prem = premium_until(c, u["id"])
        lim = ADMIN_DAILY if is_admin else PREMIUM_DAILY if prem else FREE_DAILY
        n = c.execute("select count(*) from ads where user_id=? and created_at>?",
                      (u["id"], iso(now() - timedelta(hours=24)))).fetchone()[0]
        if n >= lim:
            raise ApiError(429, "daily_limit")
        aid = secrets.token_hex(8)
        c.execute("insert into ads(id,user_id,animal,title,price,province,city,age,weight,phone,descr,images,featured,created_at) "
                  "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (aid, u["id"], animal, title, price, clean(j.get("province"), 60), city, clean(j.get("age"), 40), weight,
                   phone, clean(j.get("descr"), 2000), json.dumps(imgs), 1 if (prem or is_admin) else 0, iso(now())))
        return {"id": aid}


    def update_ad(self, c, aid):
        u = self.auth(c)
        ad = c.execute("select * from ads where id=?", (aid,)).fetchone()
        if not ad:
            raise ApiError(404, "not_found")
        if ad["user_id"] != u["id"] and u["email"].lower() != ADMIN_EMAIL:
            raise ApiError(403, "not allowed")
        j = self.json_body()
        title, city, animal = clean(j.get("title"), 120), clean(j.get("city"), 60), clean(j.get("animal"), 40)
        try:
            price = int(j.get("price"))
        except (TypeError, ValueError):
            price = 0
        phone = clean(j.get("phone"), 20)
        if not title or not city or not animal or price <= 0 or not re.fullmatch(r"\+?\d{6,16}", phone):
            raise ApiError(400, "bad_ad")
        imgs = j.get("images") or []
        if not isinstance(imgs, list) or len(imgs) > 4 or not all(image_ok(x) for x in imgs):
            raise ApiError(400, "bad_image")
        try:
            weight = int(j.get("weight")) if j.get("weight") else None
        except (TypeError, ValueError):
            weight = None
        old = json.loads(ad["images"] or "[]")
        c.execute("update ads set animal=?,title=?,price=?,province=?,city=?,age=?,weight=?,phone=?,descr=?,images=? where id=?",
                  (animal, title, price, clean(j.get("province"), 60), city, clean(j.get("age"), 40), weight,
                   phone, clean(j.get("descr"), 2000), json.dumps(imgs), aid))
        drop_images([x for x in old if x not in imgs])   # only pictures that belonged to this ad
        return {"ok": True}


def main():
    init_db()
    print("Maweshi server on port", CFG["port"], "| pictures:", "Appwrite" if AW_ON else "LOCAL DISK (Appwrite not configured)")
    ThreadingHTTPServer(("127.0.0.1", CFG["port"]), H).serve_forever()


if __name__ == "__main__":
    main()
