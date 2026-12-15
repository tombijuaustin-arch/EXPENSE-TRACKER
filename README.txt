Expense Tracker - Security Patch 3.1 (with restored data)
=========================================================
Start:  ./run.sh      (or: python3 expense_tracker_security_patch_3.1.py)
Open:   http://127.0.0.1:8000
Login:  AUSTIN TOM BIJU / Austin@2002
        AUSTIN_TOM_BIJU / (your old password from the v3 app)

expenses_tracker.db holds the restored data (6 entries, settled balance 4,629.00).
Back up this file before replacing it.
Restore more data later with: python3 restore_expense_data.py --db OLD.db --all-into "AUSTIN TOM BIJU"
