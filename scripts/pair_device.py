"""Issue one single-use device code in the running deployment."""
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.core import db, _token_key

code = secrets.token_urlsafe(18)
with db() as conn:
    conn.execute("DELETE FROM device_pairing WHERE expires<=?", (time.time(),))
    conn.execute("INSERT INTO device_pairing VALUES(?,?)", (_token_key(code), time.time() + 600))
print(code)
