#!/usr/bin/env python3
"""
Restore / merge your data into Expense Tracker 3.1
==================================================
Keep this file in the same folder as  expense_tracker_security_patch_3.1.py

Examples
  # 1) From the old v2 / v3 database file (recommended - keeps dates, status and narration)
  python restore_expense_data.py --db expenses_v3.db --all-into "AUSTIN TOM BIJU"

  # 2) From a Day Book CSV exported with the "Export CSV" button (set Month = all first)
  python restore_expense_data.py --csv daybook.csv --user "AUSTIN TOM BIJU"

Options
  --db PATH          old SQLite database to read from (v2 or v3)
  --csv PATH         CSV exported from the Day Book
  --user NAME        account that receives CSV rows (default AUSTIN TOM BIJU)
  --all-into NAME    put EVERY row of --db into this one account (use this for a single-person book)
  --target PATH      3.1 database to write to (default: EXPENSE_DB or expenses_tracker.db here)
  --dry-run          show what would be imported, change nothing

What it does
  * Makes a timestamped backup of the 3.1 database before writing anything.
  * Copies users (matched by user name, never overwriting an existing password), ledgers and vouchers.
  * Keeps every voucher's date, amount, through, status and narration.
  * Skips rows that are already present, so running it twice is safe.
  * Recurring schedules and invoices from v3 are not copied: those features were removed in 3.1.
    Their entries are already vouchers, so they come across as normal entries.
  * Prints totals before and after, so you can check the balance matches your old book.
"""
import argparse
import csv
import datetime as dt
import importlib.util
import os
import shutil
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PATCH_FILE = os.path.join(HERE, "expense_tracker_security_patch_3.1.py")
STAT = {"Payment": ["Paid", "Due"], "Receipt": ["Received", "Upcoming"], "Salary": ["Upcoming", "Received"]}
DEFAULT_USER = "AUSTIN TOM BIJU"


def load_app(target):
    """Load the 3.1 program so its schema, default user and helpers are used exactly as the app uses them."""
    os.environ["EXPENSE_DB"] = target
    spec = importlib.util.spec_from_file_location("expense_patch31", PATCH_FILE)
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    return app


def valid_date(s):
    try:
        return dt.date.fromisoformat((s or "").strip()).isoformat()
    except ValueError:
        return None


def to_float(s):
    try:
        return round(float(str(s or "0").replace(",", "").strip()), 2)
    except ValueError:
        return None


def uid_for_name(conn, name):
    r = conn.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()
    return r["id"] if r else None


def insert_voucher(conn, uid, date, vtype, ledger, amount, mode, status, narration, stats):
    if vtype not in STAT or status not in STAT[vtype] or not date or not amount or amount <= 0 or not ledger:
        stats["skipped_invalid"] += 1
        return
    dup = conn.execute(
        "SELECT 1 FROM vouchers WHERE user_id=? AND date=? AND vtype=? AND ledger=? AND amount=? AND status=?"
        " AND IFNULL(narration,'')=IFNULL(?,'')", (uid, date, vtype, ledger, amount, status, narration or "")).fetchone()
    if dup:
        stats["skipped_duplicate"] += 1
        return
    conn.execute("INSERT INTO vouchers(user_id,date,vtype,ledger,amount,mode,status,narration) VALUES(?,?,?,?,?,?,?,?)",
                 (uid, date, vtype, ledger[:60], amount, (mode or "")[:30], status, (narration or "")[:200]))
    stats["inserted"] += 1
    if ledger:
        grp = "Expense" if vtype == "Payment" else "Income"
        conn.execute("INSERT OR IGNORE INTO ledgers VALUES(?,?,?)", (uid, ledger[:60], grp))
    if mode:
        conn.execute("INSERT OR IGNORE INTO ledgers VALUES(?,?,?)", (uid, mode[:30], "Mode"))


def restore_from_db(app, conn, src_path, all_into, stats):
    src = sqlite3.connect(src_path)
    src.row_factory = sqlite3.Row
    tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "vouchers" not in tables:
        sys.exit("The file has no 'vouchers' table - is it an Expense Book database?")

    target_uid_all = uid_for_name(conn, all_into) if all_into else None
    if all_into and target_uid_all is None:
        sys.exit(f"No account named '{all_into}' in the 3.1 database.")

    # Users: map by name. Never overwrite the password of an account that already exists in 3.1.
    user_map = {}
    if "users" in tables:
        for u in src.execute("SELECT * FROM users"):
            uid = uid_for_name(conn, u["username"])
            if uid is None:
                cur = conn.execute("INSERT INTO users(username,salt,pw,created) VALUES(?,?,?,?)",
                                   (u["username"], u["salt"], u["pw"], u["created"]))
                uid = cur.lastrowid
                stats["users_added"].append(u["username"])
            user_map[u["id"]] = uid

    # Ledgers (heads and payment modes)
    if "ledgers" in tables:
        for l in src.execute("SELECT * FROM ledgers"):
            uid = target_uid_all if all_into else user_map.get(l["user_id"])
            if uid:
                conn.execute("INSERT OR IGNORE INTO ledgers VALUES(?,?,?)", (uid, l["name"], l["grp"]))

    # Vouchers: the core of the book
    cols = {c[1] for c in src.execute("PRAGMA table_info(vouchers)")}
    for v in src.execute("SELECT * FROM vouchers ORDER BY id"):
        uid = target_uid_all if all_into else user_map.get(v["user_id"])
        if not uid:
            stats["skipped_invalid"] += 1
            continue
        insert_voucher(conn, uid, valid_date(v["date"]), v["vtype"], v["ledger"], to_float(v["amount"]),
                       v["mode"] if "mode" in cols else "", v["status"],
                       v["narration"] if "narration" in cols else "", stats)

    stats["invoices_seen"] = src.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] if "invoices" in tables else 0
    stats["recurring_seen"] = src.execute("SELECT COUNT(*) FROM recurring").fetchone()[0] if "recurring" in tables else 0
    src.close()


def restore_from_csv(app, conn, csv_path, user, stats):
    uid = uid_for_name(conn, user)
    if uid is None:
        sys.exit(f"No account named '{user}' in the 3.1 database.")
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        need = {"Date", "Voucher", "Particulars", "Debit", "Credit", "Status"}
        if not need.issubset(set(reader.fieldnames or [])):
            sys.exit(f"CSV headers must include: {', '.join(sorted(need))}. Found: {reader.fieldnames}")
        for r in reader:
            vtype = (r.get("Voucher") or "").strip()
            debit, credit = to_float(r.get("Debit")), to_float(r.get("Credit"))
            amount = debit if vtype == "Payment" else credit
            insert_voucher(conn, uid, valid_date(r.get("Date")), vtype, (r.get("Particulars") or "").strip(),
                           amount, (r.get("Through") or "").strip(), (r.get("Status") or "").strip(),
                           (r.get("Narration") or "").strip(), stats)


def main():
    p = argparse.ArgumentParser(description="Restore Expense Tracker data into version 3.1")
    p.add_argument("--db", help="old v2/v3 SQLite database")
    p.add_argument("--csv", help="Day Book CSV export")
    p.add_argument("--user", default=DEFAULT_USER, help="account for CSV rows")
    p.add_argument("--all-into", help="put every row of --db into this account")
    p.add_argument("--target", help="3.1 database file")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    if bool(a.db) == bool(a.csv):
        p.error("give exactly one of --db or --csv")

    target = a.target or os.environ.get("EXPENSE_DB") or os.path.join(HERE, "expenses_tracker.db")
    target = os.path.abspath(target)
    if os.path.exists(target):
        backup = f"{target}.bak-{dt.datetime.now():%Y%m%d-%H%M%S}"
        shutil.copy2(target, backup)
        print(f"Backup of current 3.1 database saved to: {backup}")

    app = load_app(target)        # creates the 3.1 schema and the default account if missing
    conn = app.db()
    stats = {"inserted": 0, "skipped_duplicate": 0, "skipped_invalid": 0, "users_added": []}
    before = app.totals(conn, uid_for_name(conn, a.all_into or a.user) or 1)

    if a.db:
        restore_from_db(app, conn, a.db, a.all_into, stats)
    else:
        restore_from_csv(app, conn, a.csv, a.user, stats)

    uid = uid_for_name(conn, a.all_into or a.user)
    after = app.totals(conn, uid) if uid else before   # measured before commit/rollback
    if a.dry_run:
        conn.rollback()
        print("DRY RUN - nothing was saved.")
    else:
        conn.commit()
    conn.close()

    print()
    print(f"Vouchers imported      : {stats['inserted']}")
    print(f"Already present (kept) : {stats['skipped_duplicate']}")
    print(f"Invalid rows skipped   : {stats['skipped_invalid']}")
    if stats["users_added"]:
        print(f"Accounts added         : {', '.join(stats['users_added'])}")
    if a.db:
        print(f"Invoices in old file   : {stats.get('invoices_seen', 0)} (not copied; paid ones are kept as receipts)")
        print(f"Recurring schedules    : {stats.get('recurring_seen', 0)} (not copied; their entries are kept)")
    print()
    print(f"Settled balance before : {before['bal']:,.2f}")
    print(f"Settled balance after  : {after['bal']:,.2f}")
    print(f"Pending payments after : {after['due']:,.2f}")
    print(f"Pending receipts after : {after['up']:,.2f}")
    print()
    print("Done. Start the app and sign in as the account you restored into.")


if __name__ == "__main__":
    main()
