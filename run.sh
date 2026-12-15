#!/bin/sh
# Start Expense Tracker 3.1 on http://127.0.0.1:8000
cd "$(dirname "$0")"
exec python3 expense_tracker_security_patch_3.1.py
