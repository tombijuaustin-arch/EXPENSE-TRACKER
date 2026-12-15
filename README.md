[README.md](https://github.com/user-attachments/files/36358797/README.md)
# EXPENSE-TRACKER
Austin Tom Biju
# Expense Tracker — Security Patch 3.1

A lightweight, browser-based personal expense and income tracker built with Python and SQLite. The application uses a WSGI interface and does not require a separate frontend framework or third-party Python packages for its basic operation.

## Contents

- `expense_tracker_security_patch_3.1.py` — main application and WSGI `application` entry point.
- `expenses_tracker.db` — SQLite database containing the current accounts, ledgers and voucher records.
- `restore_expense_data.py` — utility for importing records from an older SQLite database or a Day Book CSV export.
- `run.sh` — shell launcher for Linux/macOS environments.
- `README.md` — project documentation.

Keep these files together unless you deliberately configure a different database location.

## Features

### Dashboard

- Displays the settled balance (received income minus paid expenses).
- Highlights overdue payments, payments due within seven days, and receipts or salary expected within 30 days.
- Shows recent voucher entries and items that need attention.

### Day Book and vouchers

- Records three voucher types: **Payment**, **Receipt** and **Salary**.
- Captures date, particulars/ledger, amount, payment method, status and narration.
- Supports `Save` and `Save & new` when entering vouchers.
- Filters entries by month, voucher type, text search and pending status.
- Shows debit, credit, pending totals and the settled running balance.
- Allows pending entries to be marked as paid or received, and allows entries to be deleted.
- Exports the filtered Day Book to CSV.

### Automatic due tracking

The application calculates timing labels from each voucher's date and status:

- Payment entries can be `Paid` or `Due`.
- Receipt entries can be `Received` or `Upcoming`.
- Salary entries can be `Upcoming` or `Received`.
- Unsettled entries are labelled as overdue/late, due/expected today, due/expected soon (within three days), or later.

### Calendar

- Displays voucher entries by date in a monthly calendar.
- Provides previous-month, current-month and next-month navigation.
- Uses visual indicators for overdue, due-soon and expected entries.
- Selecting a date displays its entries.

### Salary

- Provides a dedicated list for salary vouchers.
- Shows upcoming and received salary totals.
- Allows an upcoming salary entry to be marked as received.

### Reports

- Pending amount ageing for payables and receivables.
- Ledger-wise debit, credit and net summaries.
- Month-wise debit, credit and net summaries.

### Masters

- Add or remove expense heads, income heads and payment modes.
- Includes starter categories for common expenses, income sources and payment methods.
- New voucher particulars and payment modes can also be added during voucher entry.

### Convenience and interface

- Responsive browser interface with light/dark appearance based on the browser preference.
- Built-in calculator.
- Keyboard shortcuts: `F5` Payment, `F6` Receipt and `F7` Salary.
- Currency display uses the Indian rupee symbol (₹).

## Requirements

- Python **3.8 or later**.
- SQLite support (included with standard Python builds).
- A modern web browser.
- Optional: Waitress for serving the application with a production-oriented WSGI server.

The application uses Python standard-library modules for its core functionality. Waitress is optional; if it is not installed, the script falls back to Python's built-in threaded WSGI server.

## Quick start

### Windows

1. Install Python 3.8 or later and make sure `python` is available in Command Prompt.
2. Open Command Prompt in the project folder.
3. Run:

   ```bat
   python expense_tracker_security_patch_3.1.py
   ```

4. Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.

If your system uses the `py` launcher, you can run `py expense_tracker_security_patch_3.1.py` instead.

### Linux / macOS

From the project directory, run:

```sh
chmod +x run.sh
./run.sh
```

Alternatively:

```sh
python3 expense_tracker_security_patch_3.1.py
```

Then open [http://127.0.0.1:8000](http://127.0.0.1:8000).

Press `Ctrl+C` in the terminal to stop the server.

## Initial sign-in

The application creates this default account when the database is initialized, if it does not already exist:

| Field | Default value |
|---|---|
| Username | `AUSTIN TOM BIJU` |
| Password | `Austin@2002` |

**Security:** Change the default password as soon as possible if password-change functionality is available in your deployment, and do not expose the default credentials to other users. The current source code defines the default account but does not include a password-change route. If you need a different password, update the account through a properly implemented password-management procedure rather than editing the database manually.

The supplied database also contains the username `AUSTIN_TOM_BIJU`; the accompanying text note indicates that this account uses its previous v3 password. If that account is used, sign in with the existing password for that account.

New account registration is disabled by default. To enable it, set `ALLOW_REGISTER=1` before starting the application. Keep registration disabled for a single-user or private deployment.

## Configuration

The application reads the following environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `HOST` | `127.0.0.1` | Network interface/address to bind the web server to. |
| `PORT` | `8000` | Web server port. |
| `EXPENSE_DB` | `expenses_tracker.db` beside the Python file | SQLite database file path. |
| `EXPENSE_V2_DB` | Empty | Optional older database path for the application's one-time startup migration. |
| `HTTPS` | Unset | Set to `1` to add the `Secure` attribute to the session cookie. |
| `ALLOW_REGISTER` | `0` | Set to `1` to enable new account registration. |

Example on Linux/macOS:

```sh
HOST=0.0.0.0 PORT=8000 python3 expense_tracker_security_patch_3.1.py
```

Example in Windows Command Prompt:

```bat
set HOST=0.0.0.0
set PORT=8000
python expense_tracker_security_patch_3.1.py
```

Binding to `0.0.0.0` makes the service listen on network interfaces; it does not by itself configure Windows Firewall, router access, TLS or secure remote deployment. Only expose the service on a trusted network and configure appropriate firewall and HTTPS reverse-proxy protections before using it beyond localhost.

## Optional Waitress server

Install Waitress:

```sh
python -m pip install waitress
```

Then start the application normally:

```sh
python expense_tracker_security_patch_3.1.py
```

When Waitress is installed, the script automatically uses it. Otherwise, it uses the built-in threaded WSGI server. The WSGI callable is named `application` in the main Python file.

## Database and backups

The application stores its data in `expenses_tracker.db` by default. The database contains user accounts, sessions, ledgers and vouchers. SQLite write-ahead logging (WAL) is enabled by the application.

**Back up your data regularly.** Before replacing or restoring the database:

1. Stop the application.
2. Copy `expenses_tracker.db` to a safe backup location.
3. Keep the backup separate from the working project folder where possible.
4. Restart the application after the database operation is complete.

If you configure `EXPENSE_DB`, back up the database at that configured path instead. Preserve any SQLite WAL files while the application is running; for a simple file copy, stop the application first.

The supplied `expenses_tracker.db` was inspected when this README was prepared. It contains **7 voucher records** for `AUSTIN TOM BIJU`, with a calculated settled balance of **₹4,425.50**. The older `README.txt` in the project folder reports different totals; the figures here reflect the database file supplied with this project.

## Restoring older data

`restore_expense_data.py` can import data from an older v2/v3 SQLite database or from a Day Book CSV export.

### Import an older SQLite database

To merge all vouchers from an older database into the default account:

```sh
python3 restore_expense_data.py --db OLD.db --all-into "AUSTIN TOM BIJU"
```

To preserve the old accounts and map records by username:

```sh
python3 restore_expense_data.py --db OLD.db
```

### Import a Day Book CSV

```sh
python3 restore_expense_data.py --csv daybook.csv --user "AUSTIN TOM BIJU"
```

The CSV must include these columns: `Date`, `Voucher`, `Particulars`, `Debit`, `Credit` and `Status`. `Through` and `Narration` are also imported when present.

### Preview an import

Add `--dry-run` to inspect the import without committing the imported records:

```sh
python3 restore_expense_data.py --db OLD.db --all-into "AUSTIN TOM BIJU" --dry-run
```

The restore utility creates a timestamped backup of an existing target database before importing. It skips duplicate and invalid rows, reports totals before and after, and does not overwrite the password of an account that already exists in the target database.

Recurring schedules and invoice records from older versions are not recreated as separate features in version 3.1. Voucher entries associated with them may be imported as ordinary vouchers.

## Security notes

The application includes several security controls in the supplied source:

- Passwords are stored as PBKDF2-HMAC-SHA256 hashes with per-password salts and 200,000 iterations.
- Session identifiers are generated using cryptographically secure random tokens.
- Session cookies are marked `HttpOnly` and `SameSite=Lax`.
- Sessions expire after 30 days.
- POST requests are checked for a CSRF token.
- Database queries use parameterized SQL for user-supplied values.
- Responses include `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` and `Cache-Control: no-store` headers.
- Voucher queries and modifications are scoped to the signed-in user.

These controls do not replace a full production security review. The built-in server is intended for local or controlled use. For deployment on a shared or public network, use HTTPS through a properly configured reverse proxy, restrict network access, protect database backups, keep Python and dependencies updated, and review authentication and account-management requirements.

## Important limitations

- Version 3.1 supports Payment, Receipt and Salary vouchers; it does not provide separate recurring-schedule or invoice-management modules.
- The supplied source provides sign-in, optional registration and sign-out, but no in-app password-change or password-reset route.
- The restore utility imports records; it does not migrate old recurring schedules or invoice objects as independent features.
- CSV export is provided for Day Book entries. The application does not provide a PDF export function in the supplied source.

## Troubleshooting

**The page does not open**

- Confirm the terminal reports that the application is running.
- Check that port `8000` is not already in use.
- Confirm the browser URL is `http://127.0.0.1:8000` when running locally.

**Python command is not recognized on Windows**

- Reinstall Python with the option to add Python to `PATH`, or use the `py` launcher.

**Login fails**

- Check the username and password, including spaces and capitalization.
- The underscore account `AUSTIN_TOM_BIJU` may require its previous v3 password.
- Do not delete or replace the database to solve a login issue without first making a backup.

**The database is not found or a new empty database appears**

- Check the current project folder and the `EXPENSE_DB` environment variable.
- Make sure the application is opening the intended `expenses_tracker.db` file.

**The restore script cannot find the application**

- Keep `restore_expense_data.py` in the same directory as `expense_tracker_security_patch_3.1.py`.

---

**Project:** Expense Tracker — Security Patch 3.1  
**Database:** SQLite  
**Runtime:** Python 3.8+  
**Currency:** Indian Rupee (₹)
