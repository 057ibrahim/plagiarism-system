# Paste this ENTIRE file into PythonAnywhere's WSGI configuration file
# (Web tab -> "WSGI configuration file"), replacing everything in it.
# Every line must start at the far left edge, except the line under "if".
import os
import sys

PROJECT = "/home/YOURUSERNAME/plagiarism_system"
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

os.environ["PLAG_JOURNAL"] = "DELETE"      # safer SQLite mode on PythonAnywhere's file system
os.environ["PLAG_SCAN_MODE"] = "inline"    # scan inside web requests; no background thread

from app import create_app  # noqa: E402

application = create_app()
