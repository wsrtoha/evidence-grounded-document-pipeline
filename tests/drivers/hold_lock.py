"""Test driver: hold one workspace lock until killed (real competing process)."""
import fcntl
import os
import sys
import time

ws, name = sys.argv[1], sys.argv[2]
os.makedirs(os.path.join(ws, "locks"), mode=0o700, exist_ok=True)
fd = os.open(os.path.join(ws, "locks", name), os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
sys.stdout.write("READY\n")
sys.stdout.flush()
time.sleep(60)
