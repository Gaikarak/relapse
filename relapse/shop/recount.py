"""A stock recount that takes the database lock again and again. It is a real process holding a real lock."""

import sqlite3
import sys
import time

conn = sqlite3.connect(sys.argv[1], timeout=5, isolation_level=None)
while True:
    try:
        conn.execute("BEGIN EXCLUSIVE")
        time.sleep(0.45)
        conn.execute("COMMIT")
    except sqlite3.OperationalError:
        pass
    time.sleep(0.05)
