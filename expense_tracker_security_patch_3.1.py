#!/usr/bin/env python3
"""
Expense Tracker  -  Security Patch 3.1
======================================
Standard library only (Python 3.8+).

  Quick start      python expense_tracker_patch_3.1.py     -> http://127.0.0.1:8000
  Production WSGI  pip install waitress
                   waitress-serve --listen=0.0.0.0:8000 expense_tracker_patch_3.1:application

Default login (created automatically on first start)
  User name : AUSTIN TOM BIJU
  Password  : Austin@2002
  Change the password after first sign-in, or set ALLOW_REGISTER=0 to keep new users out.

Environment
  HOST, PORT          bind address (default 127.0.0.1:8000)
  EXPENSE_DB          database path (default expenses_tracker.db next to this file)
  EXPENSE_V2_DB       optional: copy users and day-book data from an older database, once
  HTTPS=1             secure cookies
  ALLOW_REGISTER=1    allow new sign-ups (default 0 in this patch)

Shortcuts  F5 Payment | F6 Receipt | F7 Salary
"""
import calendar
import csv
import datetime as dt
import hashlib
import hmac
import html
import io
import json
import math
import os
import re
import secrets
import sqlite3
import time
import traceback
from collections import defaultdict
from http.cookies import CookieError, SimpleCookie
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, quote
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("EXPENSE_DB", os.path.join(HERE, "expenses_tracker.db"))
V2_DB = os.environ.get("EXPENSE_V2_DB", "")
CUR = "\u20b9"
SECURE = os.environ.get("HTTPS") == "1"
OPEN_REG = os.environ.get("ALLOW_REGISTER", "0") == "1"
SESSION_DAYS = 30
SOON = 3  # "due soon" window, in days
DEFAULT_USER = "AUSTIN TOM BIJU"
DEFAULT_PW = "Austin@2002"
FOOTER = "Expense Tracker Austin Tom Biju ALL RIGHT RESERVED"

SECTIONS = [("/", "Dashboard", "\U0001F3E0"), ("/daybook", "Day Book", "\U0001F4D2"),
            ("/calendar", "Calendar", "\U0001F4C5"), ("/salary", "Salary", "\U0001F4BC"),
            ("/reports", "Reports", "\U0001F4CA"), ("/masters", "Masters", "\u2699\ufe0f")]
STAT = {"Payment": ["Paid", "Due"], "Receipt": ["Received", "Upcoming"], "Salary": ["Upcoming", "Received"]}
SETTLED = ("Paid", "Received")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE COLLATE NOCASE,
  salt TEXT, pw TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER, csrf TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS ledgers(user_id INTEGER, name TEXT, grp TEXT, UNIQUE(user_id, name, grp));
CREATE TABLE IF NOT EXISTS vouchers(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, date TEXT, vtype TEXT,
  ledger TEXT, amount REAL, mode TEXT, status TEXT, narration TEXT);
CREATE INDEX IF NOT EXISTS v_user ON vouchers(user_id, date);
"""
SEED = {"Expense": ["Food", "Groceries", "Rent", "Electricity", "Water", "Mobile Recharge", "Travel", "Medical",
                    "EMI / Loan", "Other"],
        "Income": ["Salary", "Other Income"], "Mode": ["Cash", "Bank", "Card", "UPI"]}


# ------------------------------------------------------------------ database & helpers
def db():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    return c


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt, hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()


def seed_ledgers(conn, uid):
    for g, names in SEED.items():
        for n in names:
            conn.execute("INSERT OR IGNORE INTO ledgers VALUES(?,?,?)", (uid, n, g))


def init_db():
    c = db()
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    c.commit()
    if V2_DB and os.path.exists(V2_DB) and not c.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        c.execute("ATTACH DATABASE ? AS old", (V2_DB,))
        c.execute("INSERT INTO users(id,username,salt,pw,created) SELECT id,username,salt,pw,created FROM old.users")
        c.execute("INSERT INTO ledgers(user_id,name,grp) SELECT user_id,name,grp FROM old.ledgers")
        c.execute("INSERT INTO vouchers(id,user_id,date,vtype,ledger,amount,mode,status,narration)"
                  " SELECT id,user_id,date,vtype,ledger,amount,mode,status,narration FROM old.vouchers")
        c.commit()
        c.execute("DETACH DATABASE old")
    # Default sign-in: created once. Existing accounts are never overwritten.
    if not c.execute("SELECT 1 FROM users WHERE username=?", (DEFAULT_USER,)).fetchone():
        salt, h = hash_pw(DEFAULT_PW)
        cur = c.execute("INSERT INTO users(username,salt,pw,created) VALUES(?,?,?,?)",
                        (DEFAULT_USER, salt, h, dt.datetime.now().isoformat(timespec="seconds")))
        seed_ledgers(c, cur.lastrowid)
        c.commit()
    c.close()


def esc(s):
    return html.escape("" if s is None else str(s), quote=True)


def money(x):
    return f"{x or 0:,.2f}"


def rupee(x):
    return f"{CUR}{money(x)}"


def num(s, d=None):
    try:
        v = float(str(s).replace(",", ""))
        return v if math.isfinite(v) else d
    except (ValueError, TypeError):
        return d


def vdate(s):
    try:
        return dt.date.fromisoformat(s or "").isoformat()
    except ValueError:
        return None


def vmonth(s):
    return bool(s) and bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", s))


def today():
    return dt.date.today()


def ledger_names(conn, uid, grp):
    return [r[0] for r in conn.execute("SELECT name FROM ledgers WHERE user_id=? AND grp=? ORDER BY name", (uid, grp))]


def totals(conn, uid):
    r = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN vtype='Payment' AND status='Paid' THEN amount END),0) pd,"
        " COALESCE(SUM(CASE WHEN vtype!='Payment' AND status='Received' THEN amount END),0) rc,"
        " COALESCE(SUM(CASE WHEN vtype='Payment' AND status='Due' THEN amount END),0) due,"
        " COALESCE(SUM(CASE WHEN vtype!='Payment' AND status='Upcoming' THEN amount END),0) up,"
        " COALESCE(SUM(CASE WHEN vtype='Payment' THEN amount END),0) td,"
        " COALESCE(SUM(CASE WHEN vtype!='Payment' THEN amount END),0) tc"
        " FROM vouchers WHERE user_id=?", (uid,)).fetchone()
    return dict(r, bal=r["rc"] - r["pd"])


def timing(status, vtype, due, now=None):
    """Return (key, label) describing where an entry stands today. Automatic: no manual status needed."""
    if status in SETTLED:
        return "done", status
    now = now or today()
    pay = vtype == "Payment"
    diff = (due - now).days
    word = "Due" if pay else "Expected"
    if diff < 0:
        return "overdue", ("Overdue " if pay else "Late ") + f"{-diff}d"
    if diff == 0:
        return "today", "Due today" if pay else "Expected today"
    if diff <= SOON:
        return "soon", f"{word} in {diff}d"
    return "later", f"{word} in {diff}d"


def pending_items(conn, uid):
    items = []
    for r in conn.execute("SELECT * FROM vouchers WHERE user_id=? AND status NOT IN ('Paid','Received')"
                          " ORDER BY date, id", (uid,)):
        due = dt.date.fromisoformat(r["date"])
        key, label = timing(r["status"], r["vtype"], due)
        items.append({"id": r["id"], "date": due, "amount": r["amount"], "pay": r["vtype"] == "Payment",
                      "title": r["ledger"], "sub": r["vtype"] + (f" \u00b7 {r['narration']}" if r["narration"] else ""),
                      "key": key, "label": label, "status": r["status"]})
    return sorted(items, key=lambda x: x["date"])


def badge(key, label):
    return f'<span class="badge {esc(key)}">{esc(label)}</span>'


# ------------------------------------------------------------------ request / response
class Req:
    def __init__(self, env):
        self.env, self.method = env, env["REQUEST_METHOD"]
        self.path = env.get("PATH_INFO") or "/"
        self.q = {k: v[0] for k, v in parse_qs(env.get("QUERY_STRING", "")).items()}
        self.multi = {}
        if self.method == "POST":
            n = min(int(env.get("CONTENT_LENGTH") or 0), 500_000)
            self.multi = parse_qs(env["wsgi.input"].read(n).decode("utf-8", "replace"), keep_blank_values=True)
        self.f = {k: v[0].strip() for k, v in self.multi.items()}
        self.conn, self.user, self.csrf, self.sid = db(), None, "", None
        try:
            ck = SimpleCookie(env.get("HTTP_COOKIE", ""))
            self.sid = ck["sid"].value if "sid" in ck else None
        except CookieError:
            pass
        if self.sid:
            r = self.conn.execute(
                "SELECT u.id, u.username, s.csrf FROM sessions s JOIN users u ON u.id=s.user_id"
                " WHERE s.token=? AND s.created>?", (self.sid, int(time.time()) - SESSION_DAYS * 86400)).fetchone()
            if r:
                self.user, self.csrf = r, r["csrf"]

    @property
    def uid(self):
        return self.user["id"]

    def here(self):
        qs = self.env.get("QUERY_STRING", "")
        return self.path + ("?" + qs if qs else "")


def resp(body, status="200 OK", headers=None, ctype="text/html; charset=utf-8"):
    b = body.encode() if isinstance(body, str) else body
    h = [("Content-Type", ctype), ("Content-Length", str(len(b))), ("X-Frame-Options", "DENY"),
         ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "same-origin"),
         ("Cache-Control", "no-store")]
    return status, h + (headers or []), [b]


def redirect(url, headers=None):
    return "303 See Other", [("Location", url), ("Content-Length", "0")] + (headers or []), [b""]


def safe_next(n, default="/"):
    return n if n and n.startswith("/") and not n.startswith("//") and "\\" not in n else default


def start_session(conn, uid):
    tok, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(16)
    conn.execute("DELETE FROM sessions WHERE created<?", (int(time.time()) - SESSION_DAYS * 86400,))
    conn.execute("INSERT INTO sessions VALUES(?,?,?,?)", (tok, uid, csrf, int(time.time())))
    conn.commit()
    ck = f"sid={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_DAYS * 86400}" + ("; Secure" if SECURE else "")
    return [("Set-Cookie", ck)]


ROUTES = {}


def route(method, path):
    def deco(fn):
        ROUTES[(method, path)] = fn
        return fn
    return deco


def application(env, start_response):
    req = Req(env)
    try:
        p = req.path
        if p in ("/login", "/register"):
            out = (login if p == "/login" else register)(req)
        elif not req.user:
            out = redirect("/login")
        elif req.method == "POST" and not hmac.compare_digest(req.f.get("csrf", ""), req.csrf):
            out = resp("Bad or missing CSRF token. Go back and reload the page.", "403 Forbidden")
        else:
            h = ROUTES.get((req.method, p))
            out = h(req) if h else resp(
                "<h3 style='font-family:sans-serif'>404 - page not found</h3><a href='/'>Dashboard</a>", "404 Not Found")
    except Exception:
        traceback.print_exc()
        out = resp("<h3>Something went wrong.</h3><a href='/'>Back to the dashboard</a>", "500 Internal Server Error")
    finally:
        req.conn.close()
    start_response(*out[:2])
    return out[2]


# ------------------------------------------------------------------ look & feel
CSS = """
:root{--bg:#f4f6fb;--card:#ffffff;--ink:#1c2233;--mut:#6b7389;--line:#e4e8f2;--soft:#f1f4fb;--pri:#4f46e5;
--pri2:#6366f1;--side:#111827;--side-ink:#cbd5e1;--ok:#0f9d58;--bad:#e11d48;--r:14px;
--sh:0 1px 2px rgba(16,24,40,.05),0 6px 18px rgba(16,24,40,.05)}
@media (prefers-color-scheme:dark){:root{--bg:#0b1020;--card:#131a2e;--ink:#e6eaf5;--mut:#8f9bb8;--line:#222d48;
--soft:#1a2340;--sh:none}}
[hidden]{display:none!important}
*{box-sizing:border-box}html,body{height:100%;margin:0}
body{font:14px/1.45 Inter,system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;background:var(--bg);color:var(--ink);
-webkit-font-smoothing:antialiased}
a{color:var(--pri);text-decoration:none}
.app{display:flex;min-height:100vh}
.side{width:236px;flex:none;background:var(--side);color:var(--side-ink);display:flex;flex-direction:column;
padding:18px 14px;position:sticky;top:0;height:100vh;overflow-y:auto}
.brand{display:flex;align-items:center;gap:10px;padding:4px 8px 18px;color:#fff;font-weight:700}
.logo{width:36px;height:36px;border-radius:10px;background:linear-gradient(135deg,#6366f1,#22d3ee);display:grid;
place-items:center;font-weight:700;color:#fff}
.nav{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:10px;color:var(--side-ink);margin:2px 0}
.nav:hover{background:rgba(255,255,255,.06);color:#fff}
.nav.on{background:rgba(99,102,241,.25);color:#fff;font-weight:600}
.ic{width:20px;text-align:center}
.quick{margin:18px 0;display:grid;gap:8px}
.qbtn{display:flex;justify-content:space-between;align-items:center;padding:9px 12px;border-radius:10px;color:#fff;font-weight:600}
.qbtn:hover{filter:brightness(1.08);color:#fff}
.qbtn kbd{opacity:.85;font:11px ui-monospace,Menlo,monospace;background:rgba(255,255,255,.2);padding:1px 6px;border-radius:6px}
.pay{background:#e11d48}.rcv{background:#0f9d58}.sal{background:#2563eb}
.who{margin-top:auto;display:flex;align-items:center;gap:10px;padding-top:14px;border-top:1px solid rgba(255,255,255,.08)}
.who b{color:#fff;display:block;font-size:13px;word-break:break-word}
.avatar{width:34px;height:34px;border-radius:50%;background:#334155;color:#fff;display:grid;place-items:center;font-weight:600;flex:none}
button.link{background:none;border:0;color:#94a3b8;padding:0;cursor:pointer;font:inherit}button.link:hover{color:#fff}
.col{flex:1;min-width:0;display:flex;flex-direction:column}
.top{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:20px 28px 8px;flex-wrap:wrap}
.top h1{margin:0;font-size:22px;letter-spacing:-.01em}
.acts{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.content{padding:10px 28px 20px;flex:1}
.foot{padding:14px 28px;color:var(--mut);font-size:12px;text-align:center;border-top:1px solid var(--line)}
.status{position:sticky;bottom:0;background:var(--card);border-top:1px solid var(--line);padding:10px 28px;
display:flex;gap:24px;flex-wrap:wrap;color:var(--mut);font-size:13px}
.status b{color:var(--ink)}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);box-shadow:var(--sh);padding:18px;margin-bottom:16px}
.card h3{margin:0 0 12px;font-size:15px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px;margin-bottom:16px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:16px;box-shadow:var(--sh);
position:relative;overflow:hidden}
.kpi:before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--c,var(--pri))}
.kpi .lb{color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.06em}
.kpi .v{font-size:24px;font-weight:700;margin-top:6px;font-variant-numeric:tabular-nums}
.kpi .s{color:var(--mut);font-size:12px;margin-top:2px}
.row2{display:grid;grid-template-columns:1.4fr 1fr;gap:16px;align-items:start}
@media(max-width:1100px){.row2{grid-template-columns:1fr}}
.tblwrap{overflow:auto;border:1px solid var(--line);border-radius:var(--r);background:var(--card)}
.tbl{width:100%;border-collapse:separate;border-spacing:0;font-variant-numeric:tabular-nums}
.tbl th{position:sticky;top:0;background:var(--soft);color:var(--mut);font-weight:600;text-align:left;font-size:12px;
text-transform:uppercase;letter-spacing:.04em;padding:10px 12px;border-bottom:1px solid var(--line);z-index:1}
.tbl td{padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:middle;white-space:nowrap}
.tbl tbody tr:last-child td{border-bottom:0}
.tbl tbody tr:hover td{background:rgba(99,102,241,.07)}
.tbl .r{text-align:right}
.tbl tfoot td{font-weight:700;background:var(--soft)}
.tbl tr.od td:first-child{box-shadow:inset 3px 0 0 var(--bad)}
.tbl .empty{text-align:center;color:var(--mut);padding:36px}
.muted{color:var(--mut)}
.badge{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap}
.badge:before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.badge.overdue{background:rgba(225,29,72,.14);color:#e11d48}
.badge.today{background:rgba(217,119,6,.16);color:#d97706}
.badge.soon{background:rgba(217,119,6,.10);color:#b45309}
.badge.later{background:rgba(79,70,229,.12);color:#4f46e5}
.badge.done{background:rgba(15,157,88,.14);color:#0f9d58}
.btn{display:inline-flex;align-items:center;gap:6px;padding:8px 14px;border-radius:10px;border:1px solid var(--line);
background:var(--card);color:var(--ink);font:inherit;font-weight:600;cursor:pointer;text-decoration:none;white-space:nowrap}
.btn:hover{border-color:var(--pri);color:var(--pri)}
.btn.pri{background:var(--pri);border-color:var(--pri);color:#fff}.btn.pri:hover{background:var(--pri2);color:#fff}
.btn.sm{padding:4px 10px;font-size:12px;border-radius:8px}
.btn.danger{color:var(--bad)}.btn.danger:hover{border-color:var(--bad);color:var(--bad)}
.field{display:flex;flex-direction:column;gap:6px;margin-bottom:12px;min-width:0}
.field label{font-size:12px;color:var(--mut);font-weight:600}
input,select,textarea{font:inherit;padding:9px 11px;border:1px solid var(--line);border-radius:10px;background:var(--card);
color:var(--ink);width:100%;min-width:0}
input:focus,select:focus{outline:none;border-color:var(--pri);box-shadow:0 0 0 3px rgba(99,102,241,.2)}
.form-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:4px 16px}
.inline{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap}
.inline .field{margin:0;flex:1;min-width:150px}
.inl{display:inline;margin:0}
.alert{padding:10px 14px;border-radius:10px;background:rgba(225,29,72,.12);color:#e11d48;margin-bottom:12px;font-weight:600}
.hint{color:var(--mut);font-size:12px;margin:6px 0 0}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.chip{padding:4px 10px;border-radius:999px;border:1px solid var(--line);background:var(--card);cursor:pointer;color:var(--mut);
font-size:12px;font-weight:600}
.chip:hover{color:var(--pri);border-color:var(--pri)}
.filters{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;margin-bottom:14px}
.filters .field{margin:0;min-width:140px}
.filters label.chk{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--ink);padding-bottom:10px}
.filters label.chk input{width:auto}
.pos{color:var(--ok)!important}.neg{color:var(--bad)!important}
.cal-grid{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:6px}
.cal-head{font-size:12px;color:var(--mut);text-align:center;font-weight:600;padding:6px}
.day{background:var(--card);border:1px solid var(--line);border-radius:10px;min-height:108px;padding:6px;cursor:pointer;overflow:hidden}
.day:hover{border-color:var(--pri)}
.day.out{opacity:.45}.day.today{box-shadow:0 0 0 2px var(--pri) inset}
.day.od{background:rgba(225,29,72,.10)}.day.due{background:rgba(217,119,6,.10)}.day.up{background:rgba(15,157,88,.10)}
.day .n{font-weight:700;font-size:13px}
.ev{font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;border-radius:6px;padding:2px 6px;margin-top:3px;
background:var(--soft)}
.ev.od{background:rgba(225,29,72,.18);color:#e11d48}.ev.due{background:rgba(217,119,6,.18);color:#b45309}
.ev.up{background:rgba(15,157,88,.18);color:#0f9d58}
.more{font-size:11px;color:var(--mut)}
.legend{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px}
.legend span.sw{padding:3px 10px;border-radius:999px;font-size:12px}
#detail{white-space:pre-line;margin-top:14px;padding:14px;border-radius:var(--r);background:var(--soft);min-height:52px}
kbd{font:11px ui-monospace,Menlo,monospace;border:1px solid var(--line);border-radius:5px;padding:1px 5px}
.auth{min-height:100vh;display:grid;place-items:center;padding:20px;
background:radial-gradient(circle at 20% 15%,rgba(99,102,241,.35),transparent 40%),
radial-gradient(circle at 85% 85%,rgba(34,211,238,.30),transparent 40%),var(--bg)}
.auth .card{width:380px;margin:0;padding:30px;box-shadow:0 20px 50px rgba(16,24,40,.15)}
.auth h2{margin:0 0 4px;font-size:22px}
.auth .hint{margin:0 0 18px;font-size:13px}
/* mini calculator */
.calcfab{position:fixed;right:20px;bottom:64px;width:52px;height:52px;border-radius:50%;border:0;cursor:pointer;
background:linear-gradient(135deg,#6366f1,#22d3ee);color:#fff;font-size:22px;box-shadow:0 10px 25px rgba(79,70,229,.4);z-index:50}
.calc{position:fixed;right:20px;bottom:126px;width:250px;background:var(--card);border:1px solid var(--line);border-radius:16px;
box-shadow:0 20px 50px rgba(16,24,40,.25);padding:12px;z-index:50}
.calc .disp{width:100%;text-align:right;font:600 22px ui-monospace,Menlo,monospace;padding:10px;background:var(--soft);
border:0;border-radius:10px;color:var(--ink);margin-bottom:10px;overflow:hidden}
.calc .keys{display:grid;grid-template-columns:repeat(4,1fr);gap:6px}
.calc button{padding:12px 0;border:0;border-radius:10px;font-weight:600;font-size:15px;font-family:inherit;background:var(--soft);color:var(--ink);cursor:pointer}
.calc button:hover{filter:brightness(.96)}
.calc button.op{background:rgba(99,102,241,.16);color:var(--pri)}
.calc button.eq{background:var(--pri);color:#fff}
.calc button.clr{color:var(--bad)}
@media(max-width:860px){
 .app{flex-direction:column}
 .side{width:100%;height:auto;position:static;flex-direction:row;flex-wrap:wrap;align-items:center;gap:4px;padding:10px}
 .brand{padding:0 8px 0 0}
 .nav{padding:7px 9px;font-size:13px;margin:0}.nav .ic{width:auto}
 .quick{display:none}
 .who{margin:0 0 0 auto;border:0;padding:0}
 .top{padding:14px 14px 4px}.content{padding:10px 14px 20px}
 .status{padding:10px 14px}
 .day{min-height:76px}.ev{font-size:10px}
 .calc{right:10px;left:10px;width:auto;bottom:120px}.calcfab{right:14px;bottom:60px}
}
@media print{.side,.top,.status,.filters,.noprint{display:none!important}.content{padding:0}}
"""

JS = """
const $=id=>document.getElementById(id);
function iso(d){return new Date(d.getTime()-d.getTimezoneOffset()*6e4).toISOString().slice(0,10)}
document.addEventListener('keydown',e=>{
 if(e.target.tagName==='INPUT'||e.target.tagName==='SELECT'||e.target.tagName==='TEXTAREA')return;
 const m={F5:'Payment',F6:'Receipt',F7:'Salary'}[e.key];
 if(m&&!e.ctrlKey&&!e.metaKey&&!e.altKey){e.preventDefault();location='/voucher/new?type='+m}
});
document.addEventListener('click',e=>{
 const d=e.target.closest('[data-d]');
 if(d&&$('detail')){$('detail').textContent=d.dataset.d}
});
let ce='';
function cshow(){$('cd').value=ce||'0'}
function cin(k){
 if(k==='C'){ce=''}
 else if(k==='DEL'){ce=ce.slice(0,-1)}
 else if(k==='='){
  try{
   const x=ce.replace(/\\u00d7/g,'*').replace(/\\u00f7/g,'/').replace(/%/g,'/100');
   if(!/^[0-9+\\-*\\/.() ]+$/.test(x)||!x)throw 0;
   const r=Function('"use strict";return ('+x+')')();
   ce=Number.isFinite(r)?String(Math.round(r*1e10)/1e10):'Error';
  }catch(_){ce='Error'}
 }
 else{if(ce==='Error')ce='';ce+=k}
 cshow();
}
function ctoggle(){const c=$('calc');c.hidden=!c.hidden;if(!c.hidden)cshow()}
document.addEventListener('keydown',e=>{
 const c=$('calc');if(!c||c.hidden)return;
 const map={Enter:'=',Backspace:'DEL',Escape:'C','*':'*','/':'\\u00f7','+':'+','-':'-','.':'.','%':'%'};
 let k=map[e.key]||(/^[0-9]$/.test(e.key)?e.key:null);
 if(k){e.preventDefault();cin(k)}
});
"""

CALC_HTML = ('<button class="calcfab" id="calcbtn" title="Calculator" onclick="ctoggle()">\U0001F9EE</button>'
             '<div class="calc" id="calc" hidden><input class="disp" id="cd" readonly value="0">'
             '<div class="keys">'
             '<button class="clr" onclick="cin(\'C\')">C</button><button class="op" onclick="cin(\'DEL\')">\u232b</button>'
             '<button class="op" onclick="cin(\'%\')">%</button><button class="op" onclick="cin(\'\u00f7\')">\u00f7</button>'
             '<button onclick="cin(\'7\')">7</button><button onclick="cin(\'8\')">8</button>'
             '<button onclick="cin(\'9\')">9</button><button class="op" onclick="cin(\'\u00d7\')">\u00d7</button>'
             '<button onclick="cin(\'4\')">4</button><button onclick="cin(\'5\')">5</button>'
             '<button onclick="cin(\'6\')">6</button><button class="op" onclick="cin(\'-\')">\u2212</button>'
             '<button onclick="cin(\'1\')">1</button><button onclick="cin(\'2\')">2</button>'
             '<button onclick="cin(\'3\')">3</button><button class="op" onclick="cin(\'+\')">+</button>'
             '<button onclick="cin(\'0\')">0</button><button onclick="cin(\'00\')">00</button>'
             '<button onclick="cin(\'.\')">.</button><button class="eq" onclick="cin(\'=\')">=</button>'
             '</div></div>')

QUICK = ('<div class="quick">'
         '<a class="qbtn pay" href="/voucher/new?type=Payment">Payment <kbd>F5</kbd></a>'
         '<a class="qbtn rcv" href="/voucher/new?type=Receipt">Receipt <kbd>F6</kbd></a>'
         '<a class="qbtn sal" href="/voucher/new?type=Salary">Salary <kbd>F7</kbd></a></div>')


def form_btn(req, action, label, cls="btn sm", confirm="", **fields):
    hid = "".join(f'<input type="hidden" name="{k}" value="{esc(v)}">' for k, v in fields.items())
    oc = f' onsubmit="return confirm(\'{confirm}\')"' if confirm else ""
    return (f'<form method="post" action="{action}" class="inl"{oc}><input type="hidden" name="csrf" '
            f'value="{esc(req.csrf)}">{hid}<button class="{cls}">{label}</button></form>')


def csrf_field(req):
    return f'<input type="hidden" name="csrf" value="{esc(req.csrf)}">'


def page(req, active, body, actions="", status="", title="Dashboard"):
    t = totals(req.conn, req.uid)
    nav = "".join(f'<a class="nav{" on" if p == active else ""}" href="{p}"><span class="ic">{ic}</span>{n}</a>'
                  for p, n, ic in SECTIONS)
    bal_cls = "pos" if t["bal"] >= 0 else "neg"
    chips = (f'<span>Balance <b class="{bal_cls}">{rupee(t["bal"])}</b></span>'
             f'<span>Due (payments) <b>{rupee(t["due"])}</b></span>'
             f'<span>Expected (receipts) <b>{rupee(t["up"])}</b></span>')
    if status:
        chips += f"<span>{status}</span>"
    user = esc(req.user["username"])
    out = (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<title>{esc(title)} \u00b7 Expense Tracker</title><style>{CSS}</style></head><body>'
           f'<div class="app"><aside class="side">'
           f'<div class="brand"><span class="logo">ET</span><div>Expense Tracker</div></div>'
           f'<nav>{nav}</nav>{QUICK}'
           f'<div class="who"><span class="avatar">{user[:1].upper()}</span><div><b>{user}</b>'
           f'<form method="post" action="/logout" class="inl">{csrf_field(req)}<button class="link">Sign out</button>'
           f'</form></div></div></aside>'
           f'<div class="col"><header class="top"><h1>{esc(title)}</h1><div class="acts">{actions}</div></header>'
           f'<main class="content">{body}</main>'
           f'<footer class="foot">{esc(FOOTER)}</footer>'
           f'<footer class="status">{chips}</footer></div></div>'
           f'{CALC_HTML}<script>{JS}</script></body></html>')
    return resp(out)


def row(cells, cls="", right=()):
    tds = "".join(f'<td class="{"r" if i in right else ""}">{c}</td>' for i, c in enumerate(cells))
    return f'<tr class="{cls}">{tds}</tr>'


def table(heads, body, foot="", right=()):
    th = "".join(f'<th class="{"r" if i in right else ""}">{h}</th>' for i, h in enumerate(heads))
    if not body:
        body = f'<tr><td colspan="{len(heads)}" class="empty">Nothing here yet.</td></tr>'
    tf = f"<tfoot>{foot}</tfoot>" if foot else ""
    return (f'<div class="tblwrap"><table class="tbl"><thead><tr>{th}</tr></thead>'
            f'<tbody>{body}</tbody>{tf}</table></div>')


def kpi(label, value, sub, color):
    return (f'<div class="kpi" style="--c:{color}"><div class="lb">{label}</div>'
            f'<div class="v">{value}</div><div class="s">{sub}</div></div>')


def settle_btn(req, i, nxt):
    return form_btn(req, "/voucher/settle", "Mark " + ("paid" if i["pay"] else "received"), "btn sm pri",
                    id=i["id"], next=nxt)


# ------------------------------------------------------------------ auth
def auth_page(kind, err="", name=""):
    login_ = kind == "login"
    extra = "" if login_ else ('<div class="field"><label>Confirm password</label>'
                               '<input type="password" name="pw2" required></div>')
    if login_:
        link = ('<p class="hint" style="text-align:center;margin-top:14px"><a href="/register">Create a new account</a></p>'
                if OPEN_REG else "")
    else:
        link = '<p class="hint" style="text-align:center;margin-top:14px"><a href="/login">I already have an account</a></p>'
    e = f'<div class="alert">{esc(err)}</div>' if err else ""
    return resp(
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
        f'content="width=device-width,initial-scale=1"><title>Sign in \u00b7 Expense Tracker</title><style>{CSS}</style></head>'
        f'<body><div class="auth"><div class="card">'
        f'<div style="display:flex;align-items:center;gap:10px;margin-bottom:18px"><span class="logo">ET</span>'
        f'<b style="font-size:16px">Expense Tracker</b></div>'
        f'<h2>{"Welcome back" if login_ else "Create your account"}</h2>'
        f'<p class="hint">{"Sign in to continue to your books." if login_ else "Takes less than a minute."}</p>'
        f'<form method="post">{e}'
        f'<div class="field"><label>User name</label><input name="username" value="{esc(name)}" required autofocus></div>'
        f'<div class="field"><label>Password</label><input type="password" name="pw" required></div>{extra}'
        f'<button class="btn pri" style="width:100%;justify-content:center;padding:11px">'
        f'{"Sign in" if login_ else "Create account"}</button>{link}</form></div></div>'
        f'<footer class="foot" style="background:transparent;border:0;position:fixed;bottom:0;left:0;right:0">{esc(FOOTER)}</footer>'
        f'</body></html>')


def login(req):
    if req.user:
        return redirect("/")
    if req.method == "GET":
        return auth_page("login")
    u = req.conn.execute("SELECT * FROM users WHERE username=?", (req.f.get("username", ""),)).fetchone()
    salt, h = hash_pw(req.multi.get("pw", [""])[0], u["salt"] if u else "00" * 16)
    if u and hmac.compare_digest(h, u["pw"]):
        return redirect("/", start_session(req.conn, u["id"]))
    return auth_page("login", "Wrong user name or password.", req.f.get("username", ""))


def register(req):
    if not OPEN_REG:
        return resp("Registration is closed.", "403 Forbidden")
    if req.method == "GET":
        return auth_page("register")
    n, pw = req.f.get("username", ""), req.multi.get("pw", [""])[0]
    err = ("User name must be 3-30 letters, digits, . _ -" if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", n)
           else "Password must be at least 6 characters." if len(pw) < 6
           else "Passwords do not match." if pw != req.multi.get("pw2", [""])[0] else "")
    if not err:
        try:
            salt, h = hash_pw(pw)
            cur = req.conn.execute("INSERT INTO users(username,salt,pw,created) VALUES(?,?,?,?)",
                                   (n, salt, h, dt.datetime.now().isoformat(timespec="seconds")))
            seed_ledgers(req.conn, cur.lastrowid)
            req.conn.commit()
            return redirect("/", start_session(req.conn, cur.lastrowid))
        except sqlite3.IntegrityError:
            err = "That user name is already taken."
    return auth_page("register", err, n)


@route("POST", "/logout")
def logout(req):
    req.conn.execute("DELETE FROM sessions WHERE token=?", (req.sid,))
    req.conn.commit()
    return redirect("/login", [("Set-Cookie", "sid=; Path=/; Max-Age=0")])


# ------------------------------------------------------------------ dashboard
@route("GET", "/")
def dashboard(req):
    t = totals(req.conn, req.uid)
    items = pending_items(req.conn, req.uid)
    now = today()
    od_pay = [i for i in items if i["pay"] and i["key"] == "overdue"]
    next7 = [i for i in items if i["pay"] and 0 <= (i["date"] - now).days <= 7]
    recv30 = [i for i in items if not i["pay"] and (i["date"] - now).days <= 30]
    cards = (kpi("Balance (settled)", rupee(t["bal"]), "Received minus paid", "#4f46e5")
             + kpi("Overdue payments", rupee(sum(i["amount"] for i in od_pay)), f"{len(od_pay)} past due", "#e11d48")
             + kpi("Due in 7 days", rupee(sum(i["amount"] for i in next7)), f"{len(next7)} payments", "#d97706")
             + kpi("Expected in 30 days", rupee(sum(i["amount"] for i in recv30)),
                   f"{len(recv30)} receipts &amp; salary", "#0f9d58"))
    attention = [i for i in items if i["key"] in ("overdue", "today", "soon")][:12]
    body = "".join(row([esc(i["date"].strftime("%d %b %Y")),
                        f'<span>{esc(i["title"])}</span><br><span class="muted" style="font-size:12px">{esc(i["sub"])}</span>',
                        badge(i["key"], i["label"]),
                        f'<span class="{"neg" if i["pay"] else "pos"}">{"-" if i["pay"] else "+"}{rupee(i["amount"])}</span>',
                        settle_btn(req, i, "/")], "od" if i["key"] == "overdue" else "", (3,))
                   for i in attention)
    attn = table(["Due", "Entry", "Timing", "Amount", "Action"], body, right=(3,))
    recent = req.conn.execute("SELECT * FROM vouchers WHERE user_id=? ORDER BY id DESC LIMIT 8", (req.uid,)).fetchall()
    rbody = ""
    for r in recent:
        key, label = timing(r["status"], r["vtype"], dt.date.fromisoformat(r["date"]), now)
        pay = r["vtype"] == "Payment"
        rbody += row([esc(r["date"]), esc(r["ledger"]), esc(r["vtype"]),
                      f'<span class="{"neg" if pay else "pos"}">{"-" if pay else "+"}{rupee(r["amount"])}</span>',
                      badge(key, label)], "", (3,))
    recent_tbl = table(["Date", "Particulars", "Voucher", "Amount", "Status"], rbody, right=(3,))
    body_html = (f'<div class="cards">{cards}</div>'
                 f'<div class="row2"><div><h3 style="margin:0 0 10px">Needs attention</h3>{attn}</div>'
                 f'<div><h3 style="margin:0 0 10px">Recent entries</h3>{recent_tbl}</div></div>')
    return page(req, "/", body_html, '<a class="btn pri" href="/voucher/new">+ New voucher</a>', title="Dashboard")


# ------------------------------------------------------------------ day book
def query_vouchers(req):
    cur = today().strftime("%Y-%m")
    month = req.q.get("month", cur)
    month = month if month == "all" or vmonth(month) else cur
    vt, s = req.q.get("type", ""), req.q.get("s", "")[:60]
    pend = bool(req.q.get("pending"))
    sql, a = "SELECT * FROM vouchers WHERE user_id=?", [req.uid]
    if month != "all":
        sql += " AND substr(date,1,7)=?"
        a.append(month)
    if vt in STAT:
        sql += " AND vtype=?"
        a.append(vt)
    if s:
        sql += " AND (ledger LIKE ? OR narration LIKE ?)"
        a += [f"%{s}%"] * 2
    if pend:
        sql += " AND status NOT IN ('Paid','Received')"
    return req.conn.execute(sql + " ORDER BY date, id", a).fetchall(), month, vt, s, pend


@route("GET", "/daybook")
def daybook(req):
    rows, month, vt, s, pend = query_vouchers(req)
    now = today()
    opening = 0.0
    if month != "all" and not vt and not s and not pend:
        opening = req.conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN vtype!='Payment' AND status='Received' THEN amount END),0)"
            "-COALESCE(SUM(CASE WHEN vtype='Payment' AND status='Paid' THEN amount END),0) FROM vouchers"
            " WHERE user_id=? AND date<?", (req.uid, month + "-01")).fetchone()[0]
    td = tc = pd = pc = 0.0
    bal, nxt, body = opening, req.here(), ""
    R = (4, 5, 6)
    if opening:
        body += row(["", "Opening balance", "", "", "", "", money(opening), "", "", ""], "", R)
    for r in rows:
        pay, a = r["vtype"] == "Payment", r["amount"]
        td, tc = (td + a, tc) if pay else (td, tc + a)
        if r["status"] in SETTLED:
            bal += -a if pay else a
            bcell = money(bal)
        else:
            pd, pc = (pd + a, pc) if pay else (pd, pc + a)
            bcell = "-"
        key, label = timing(r["status"], r["vtype"], dt.date.fromisoformat(r["date"]), now)
        act = (form_btn(req, "/voucher/settle", "Mark " + ("paid" if pay else "received"), "btn sm pri",
                        id=r["id"], next=nxt) if r["status"] not in SETTLED else "")
        act += " " + form_btn(req, "/voucher/delete", "Delete", "btn sm danger", "Delete this entry?",
                              id=r["id"], next=nxt)
        body += row([esc(r["date"]), esc(r["vtype"]), esc(r["ledger"]), esc(r["mode"]),
                     money(a) if pay else "", "" if pay else money(a), bcell, badge(key, label),
                     f'<span class="muted">{esc(r["narration"])}</span>', act],
                    "od" if key == "overdue" else "", R)
    foot = (row(["", "", "<b>TOTAL</b>", "", money(td), money(tc), "", "", "", ""], "", R)
            + row(["", "", "<b>Pending (Due / Upcoming)</b>", "", money(pd), money(pc), "", "", "", ""], "", R)
            + row(["", "", "<b>CLOSING BALANCE (settled)</b>", "", "", "", money(bal), "", "", ""], "", R))
    months = [r[0] for r in req.conn.execute(
        "SELECT DISTINCT substr(date,1,7) FROM vouchers WHERE user_id=? ORDER BY 1 DESC", (req.uid,))]
    cur = now.strftime("%Y-%m")
    if cur not in months:
        months.insert(0, cur)
    mo = "".join(f'<option value="{m}"{" selected" if m == month else ""}>{m}</option>' for m in ["all"] + months)
    to = "".join(f'<option value="{x}"{" selected" if x == vt else ""}>{x or "All types"}</option>'
                 for x in [""] + list(STAT))
    filters = (f'<form class="filters" method="get">'
               f'<div class="field"><label>Month</label><select name="month">{mo}</select></div>'
               f'<div class="field"><label>Type</label><select name="type">{to}</select></div>'
               f'<div class="field" style="flex:1"><label>Search</label><input name="s" value="{esc(s)}" '
               f'placeholder="Ledger or narration"></div>'
               f'<label class="chk"><input type="checkbox" name="pending" value="1"{" checked" if pend else ""}>'
               f'Pending only</label>'
               f'<button class="btn pri">Apply</button>'
               f'<a class="btn" href="/export.csv?{esc(req.env.get("QUERY_STRING", ""))}">Export CSV</a></form>')
    st = f'Showing: Debit <b>{rupee(td)}</b> \u00b7 Credit <b>{rupee(tc)}</b> \u00b7 {len(rows)} entries'
    grid = table(["Date", "Voucher", "Particulars", "Through", "Debit (paid)", "Credit (received)", "Balance",
                  "Timing", "Narration", "Action"], body, foot, R)
    return page(req, "/daybook", filters + grid, '<a class="btn pri" href="/voucher/new">+ New voucher</a>',
                status=st, title="Day Book")


@route("GET", "/export.csv")
def export(req):
    rows, *_ = query_vouchers(req)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date", "Voucher", "Particulars", "Through", "Debit", "Credit", "Status", "Narration"])
    for r in rows:
        pay = r["vtype"] == "Payment"
        w.writerow([r["date"], r["vtype"], r["ledger"], r["mode"], r["amount"] if pay else "",
                    "" if pay else r["amount"], r["status"], r["narration"]])
    return resp(out.getvalue(), headers=[("Content-Disposition", 'attachment; filename="daybook.csv"')],
                ctype="text/csv; charset=utf-8")


# ------------------------------------------------------------------ vouchers
def voucher_form(req, v, err=""):
    vt = v.get("vtype") if v.get("vtype") in STAT else "Payment"
    L = {"e": ledger_names(req.conn, req.uid, "Expense"), "i": ledger_names(req.conn, req.uid, "Income")}
    opt = lambda lst, sel: "".join(f'<option{" selected" if x == sel else ""}>{esc(x)}</option>' for x in lst)
    lg = "".join(f'<option value="{esc(x)}">' for x in (L["e"] if vt == "Payment" else L["i"]))
    md = "".join(f'<option value="{esc(x)}">' for x in ledger_names(req.conn, req.uid, "Mode"))
    led = v.get("ledger", "Salary" if vt == "Salary" and "ledger" not in v else "")
    e = f'<div class="alert">{esc(err)}</div>' if err else ""
    data = json.dumps({"L": L, "S": STAT}).replace("<", "\\u003c")
    date_v = esc(v.get("date") or today().isoformat())
    body = (f'<div class="card" style="max-width:760px"><h3>New voucher</h3>{e}'
            f'<form method="post" action="/voucher/new">{csrf_field(req)}'
            f'<input type="hidden" name="next" value="{esc(v.get("next", ""))}"><div class="form-grid">'
            f'<div class="field"><label>Voucher type</label><select name="vtype" id="vtype">{opt(list(STAT), vt)}</select></div>'
            f'<div class="field"><label>Date</label><input type="date" name="date" id="date" value="{date_v}" required>'
            f'<div class="chips"><span class="chip" onclick="setDays(0)">Today</span>'
            f'<span class="chip" onclick="setDays(7)">+7 days</span>'
            f'<span class="chip" onclick="setDays(15)">+15 days</span>'
            f'<span class="chip" onclick="setDays(30)">+30 days</span></div></div>'
            f'<div class="field"><label>Particulars (ledger)</label><input name="ledger" id="ledger" list="lg" '
            f'value="{esc(led)}" required autofocus autocomplete="off"><datalist id="lg">{lg}</datalist></div>'
            f'<div class="field"><label>Amount ({CUR})</label><input name="amount" type="number" step="0.01" '
            f'min="0.01" value="{esc(v.get("amount"))}" required></div>'
            f'<div class="field"><label>Paid / received through</label><input name="mode" list="md" '
            f'value="{esc(v.get("mode", "Bank"))}"><datalist id="md">{md}</datalist></div>'
            f'<div class="field"><label>Status</label><select name="status" id="status">'
            f'{opt(STAT[vt], v.get("status"))}</select></div>'
            f'<div class="field" style="grid-column:1/-1"><label>Narration</label>'
            f'<input name="narr" maxlength="200" value="{esc(v.get("narr"))}"></div></div>'
            f'<div id="hint" class="hint"></div>'
            f'<div class="acts" style="margin-top:16px"><button class="btn pri">Save</button>'
            f'<button class="btn" name="again" value="1">Save &amp; new</button>'
            f'<a class="btn" href="/">Cancel</a></div></form></div>'
            f'<script>const D={data};'
            'function setDays(n){const d=new Date();d.setDate(d.getDate()+n);$("date").value=iso(d);hint()}'
            'function hint(){const v=$("date").value;if(!v)return;const t=new Date(v+"T00:00:00"),n=new Date();'
            'n.setHours(0,0,0,0);const k=Math.round((t-n)/864e5),pay=$("vtype").value==="Payment";let m;'
            'if(k<0)m=(pay?"Overdue by ":"Late by ")+(-k)+" day(s) - shows as overdue until it is settled";'
            'else if(k===0)m=pay?"Due today":"Expected today";'
            'else m=(pay?"Due in ":"Expected in ")+k+" day(s) - the status updates automatically on that date";'
            '$("hint").textContent=m}'
            '$("date").oninput=hint;'
            '$("vtype").onchange=()=>{const t=$("vtype").value;'
            '$("lg").innerHTML=(t=="Payment"?D.L.e:D.L.i).map(x=>{const o=document.createElement("option");o.value=x;return o.outerHTML}).join("");'
            '$("status").innerHTML=D.S[t].map(x=>"<option>"+x+"</option>").join("");'
            '$("ledger").value=t=="Salary"?"Salary":"";hint()};'
            'hint();</script>')
    return page(req, "/daybook", body, title="New voucher")


@route("GET", "/voucher/new")
def voucher_new(req):
    return voucher_form(req, {"vtype": req.q.get("type"), "next": safe_next(req.q.get("next"), "")})


@route("POST", "/voucher/new")
def voucher_save(req):
    f = req.f
    vt, date, amt = f.get("vtype"), vdate(f.get("date")), num(f.get("amount"))
    led, mode, st = f.get("ledger", "")[:60], f.get("mode", "")[:30], f.get("status")
    err = ("Choose a valid voucher type." if vt not in STAT else "Enter a valid date." if not date
           else "Amount must be greater than zero." if not amt or amt <= 0
           else "Particulars (ledger) is required." if not led else "Invalid status." if st not in STAT[vt] else "")
    if err:
        return voucher_form(req, f, err)
    req.conn.execute("INSERT OR IGNORE INTO ledgers VALUES(?,?,?)",
                     (req.uid, led, "Expense" if vt == "Payment" else "Income"))
    if mode:
        req.conn.execute("INSERT OR IGNORE INTO ledgers VALUES(?,?,?)", (req.uid, mode, "Mode"))
    req.conn.execute("INSERT INTO vouchers(user_id,date,vtype,ledger,amount,mode,status,narration) VALUES(?,?,?,?,?,?,?,?)",
                     (req.uid, date, vt, led, round(amt, 2), mode, st, f.get("narr", "")[:200]))
    req.conn.commit()
    if "again" in f:
        return redirect(f"/voucher/new?type={quote(vt)}&next={quote(safe_next(f.get('next'), ''))}")
    return redirect(safe_next(f.get("next"), f"/daybook?month={date[:7]}"))


@route("POST", "/voucher/settle")
def voucher_settle(req):
    req.conn.execute("UPDATE vouchers SET status=CASE status WHEN 'Due' THEN 'Paid' WHEN 'Upcoming' THEN 'Received' "
                     "ELSE status END WHERE id=? AND user_id=?", (req.f.get("id"), req.uid))
    req.conn.commit()
    return redirect(safe_next(req.f.get("next")))


@route("POST", "/voucher/delete")
def voucher_delete(req):
    req.conn.execute("DELETE FROM vouchers WHERE id=? AND user_id=?", (req.f.get("id"), req.uid))
    req.conn.commit()
    return redirect(safe_next(req.f.get("next")))


# ------------------------------------------------------------------ calendar
def shift_month(y, m, d):
    m += d
    return (y - 1, 12) if m < 1 else (y + 1, 1) if m > 12 else (y, m)


@route("GET", "/calendar")
def calendar_page(req):
    now = today()
    m = req.q.get("month", now.strftime("%Y-%m"))
    y, mo = (int(m[:4]), int(m[5:])) if vmonth(m) else (now.year, now.month)
    key = f"{y}-{mo:02d}"
    items = defaultdict(list)
    d = c = 0.0
    for r in req.conn.execute("SELECT * FROM vouchers WHERE user_id=? AND substr(date,1,7)=? ORDER BY id", (req.uid, key)):
        pay = r["vtype"] == "Payment"
        d, c = (d + r["amount"], c) if pay else (d, c + r["amount"])
        k, _ = timing(r["status"], r["vtype"], dt.date.fromisoformat(r["date"]), now)
        cls = "od" if k == "overdue" else "due" if k in ("today", "soon") else "up" if (k == "later" and not pay) else "ok"
        items[r["date"]].append((cls, f'{r["ledger"]} {"-" if pay else "+"}{r["amount"]:,.0f} ({r["status"]})'))
    cells = ""
    for week in calendar.Calendar(6).monthdatescalendar(y, mo):
        for day in week:
            its = items.get(day.isoformat(), [])
            kinds = {k for k, _ in its}
            cls = next((k for k in ("od", "due", "up", "ok") if k in kinds), "")
            lines = "".join(f'<div class="ev {k}">{esc(t)}</div>' for k, t in its[:3])
            lines += f'<div class="more">+{len(its) - 3} more</div>' if len(its) > 3 else ""
            det = f"{day:%d %b %Y}\n" + "\n".join(t for _, t in its) if its else f"{day:%d %b %Y}: no entries"
            out = " out" if day.month != mo else ""
            tdy = " today" if day == now else ""
            cells += (f'<div class="day {cls}{out}{tdy}" data-d="{esc(det)}"><div class="n">{day.day}</div>'
                      f'{lines}</div>')
    py, pm = shift_month(y, mo, -1)
    ny, nm = shift_month(y, mo, 1)
    head = "".join(f'<div class="cal-head">{x}</div>' for x in ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"])
    legend = ('<div class="legend"><span class="sw" style="background:rgba(225,29,72,.18);color:#e11d48">Overdue</span>'
              '<span class="sw" style="background:rgba(217,119,6,.18);color:#b45309">Due soon</span>'
              '<span class="sw" style="background:rgba(15,157,88,.18);color:#0f9d58">Expected</span></div>')
    nav = (f'<div class="filters"><a class="btn" href="/calendar?month={py}-{pm:02d}">\u2039 Previous</a>'
           f'<a class="btn" href="/calendar">Today</a><a class="btn" href="/calendar?month={ny}-{nm:02d}">Next \u203a</a>'
           f'<h3 style="margin:0 0 0 8px">{calendar.month_name[mo]} {y}</h3></div>')
    body = (f'{nav}{legend}<div class="card" style="padding:12px"><div class="cal-grid">{head}{cells}</div>'
            f'<div id="detail">Click a day to see its entries.</div></div>')
    return page(req, "/calendar", body,
                status=f'{calendar.month_abbr[mo]}: Debit <b>{rupee(d)}</b> \u00b7 Credit <b>{rupee(c)}</b>',
                title="Calendar")


# ------------------------------------------------------------------ salary
@route("GET", "/salary")
def salary(req):
    rows = req.conn.execute("SELECT * FROM vouchers WHERE user_id=? AND vtype='Salary' ORDER BY date DESC, id DESC",
                            (req.uid,)).fetchall()
    now = today()
    up = sum(r["amount"] for r in rows if r["status"] == "Upcoming")
    got = sum(r["amount"] for r in rows if r["status"] == "Received")
    body = ""
    for r in rows:
        key, label = timing(r["status"], "Salary", dt.date.fromisoformat(r["date"]), now)
        body += row([esc(r["date"]), esc(r["ledger"]), esc(r["mode"]), money(r["amount"]), badge(key, label),
                     esc(r["narration"]),
                     (form_btn(req, "/voucher/settle", "Mark received", "btn sm pri", id=r["id"], next="/salary")
                      if r["status"] == "Upcoming" else "") + " "
                     + form_btn(req, "/voucher/delete", "Delete", "btn sm danger", "Delete this entry?",
                                id=r["id"], next="/salary")], "od" if key == "overdue" else "", (3,))
    foot = (row(["", "<b>UPCOMING total</b>", "", money(up), "", "", ""], "", (3,))
            + row(["", "<b>RECEIVED total</b>", "", money(got), "", "", ""], "", (3,)))
    add = (f'<div class="card"><h3>Add salary</h3>'
           f'<form method="post" action="/voucher/new">{csrf_field(req)}'
           f'<input type="hidden" name="vtype" value="Salary"><input type="hidden" name="next" value="/salary">'
           f'<div class="inline"><div class="field"><label>Expected date</label><input type="date" name="date" '
           f'value="{today().isoformat()}" required></div>'
           f'<div class="field"><label>Source</label><input name="ledger" value="Salary" required></div>'
           f'<div class="field"><label>Amount</label><input name="amount" type="number" step="0.01" min="0.01" required></div>'
           f'<div class="field"><label>Through</label><input name="mode" value="Bank"></div>'
           f'<div class="field"><label>Status</label><select name="status"><option>Upcoming</option>'
           f'<option>Received</option></select></div>'
           f'<div class="field"><label>Narration</label><input name="narr" placeholder="Narration"></div>'
           f'<div class="field" style="flex:0"><button class="btn pri">Add</button></div></div></form></div>')
    return page(req, "/salary", add + table(
        ["Expected / received on", "Source", "Through", "Amount", "Timing", "Narration", "Action"], body, foot, (3,)),
        status=f"Upcoming salary: <b>{rupee(up)}</b>", title="Salary")


# ------------------------------------------------------------------ reports & masters
def ageing(items, now):
    names = ["Not yet due", "1-30 days overdue", "31-60 days overdue", "Over 60 days overdue"]
    sums = {True: [0.0] * 4, False: [0.0] * 4}
    for i in items:
        late = (now - i["date"]).days
        b = 0 if late <= 0 else 1 if late <= 30 else 2 if late <= 60 else 3
        sums[i["pay"]][b] += i["amount"]
    body = "".join(row([n, rupee(sums[True][k]), rupee(sums[False][k])], "", (1, 2)) for k, n in enumerate(names))
    foot = row(["<b>Total</b>", f"<b>{rupee(sum(sums[True]))}</b>", f"<b>{rupee(sum(sums[False]))}</b>"], "", (1, 2))
    return table(["Ageing", "Payables (you owe)", "Receivables (owed to you)"], body, foot, (1, 2))


@route("GET", "/reports")
def reports(req):
    def summary(col, label, order):
        rows = req.conn.execute(
            f"SELECT {col} k, SUM(CASE WHEN vtype='Payment' THEN amount ELSE 0 END) d,"
            f" SUM(CASE WHEN vtype!='Payment' THEN amount ELSE 0 END) c FROM vouchers WHERE user_id=? GROUP BY k ORDER BY {order}",
            (req.uid,)).fetchall()
        body = "".join(row([esc(r["k"]), money(r["d"]), money(r["c"]), money(r["c"] - r["d"])], "", (1, 2, 3))
                       for r in rows)
        d, c = sum(r["d"] for r in rows), sum(r["c"] for r in rows)
        foot = row(["<b>GRAND TOTAL</b>", f"<b>{money(d)}</b>", f"<b>{money(c)}</b>", f"<b>{money(c - d)}</b>"], "", (1, 2, 3))
        return table([label, "Debit", "Credit", "Net"], body, foot, (1, 2, 3))
    items = pending_items(req.conn, req.uid)
    body = ('<div class="row2"><div><h3 style="margin:0 0 10px">Ageing of pending amounts</h3>'
            + ageing(items, today()) + '</div><div><h3 style="margin:0 0 10px">Ledger-wise summary</h3>'
            + summary("ledger", "Ledger", "ledger") + '</div></div>'
            + '<h3 style="margin:22px 0 10px">Month-wise summary</h3>' + summary("substr(date,1,7)", "Month", "k DESC"))
    return page(req, "/reports", body, title="Reports")


@route("GET", "/masters")
def masters(req):
    cards = ""
    for g, title in (("Expense", "Expense heads"), ("Income", "Income heads"), ("Mode", "Payment modes")):
        li = "".join(row([esc(n), form_btn(req, "/masters/delete", "Remove", "btn sm danger",
                                           "Remove this ledger?", name=n, grp=g)], "", (1,))
                     for n in ledger_names(req.conn, req.uid, g))
        cards += (f'<div class="card" style="flex:1;min-width:260px"><h3>{title}</h3>'
                  f'<form method="post" action="/masters/add" class="inline">{csrf_field(req)}'
                  f'<input type="hidden" name="grp" value="{g}"><div class="field"><input name="name" required '
                  f'maxlength="60" placeholder="New {g.lower()} name"></div>'
                  f'<div class="field" style="flex:0"><button class="btn pri">Add</button></div></form>'
                  f'<div class="tblwrap" style="margin-top:8px"><table class="tbl"><tbody>{li}</tbody></table></div></div>')
    body = f'<div style="display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start">{cards}</div>'
    return page(req, "/masters", body, title="Masters")


@route("POST", "/masters/add")
def masters_add(req):
    if req.f.get("grp") in ("Expense", "Income", "Mode") and req.f.get("name"):
        req.conn.execute("INSERT OR IGNORE INTO ledgers VALUES(?,?,?)", (req.uid, req.f["name"][:60], req.f["grp"]))
        req.conn.commit()
    return redirect("/masters")


@route("POST", "/masters/delete")
def masters_delete(req):
    req.conn.execute("DELETE FROM ledgers WHERE user_id=? AND name=? AND grp=?", (req.uid, req.f.get("name"), req.f.get("grp")))
    req.conn.commit()
    return redirect("/masters")


# ------------------------------------------------------------------ server
init_db()


class Threaded(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class Quiet(WSGIRequestHandler):
    def log_message(self, *a):
        pass


if __name__ == "__main__":
    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8000"))
    print(f"Expense Tracker (Security Patch 3.1) running at http://{host}:{port}  (Ctrl+C to stop)")
    try:
        from waitress import serve
        serve(application, host=host, port=port)
    except ImportError:
        with make_server(host, port, application, server_class=Threaded, handler_class=Quiet) as srv:
            srv.serve_forever()
