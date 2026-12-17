#!/usr/bin/env python3
"""Run one heavy command at a time, machine-wide.

Heavy = e2e suites, the full CI check, browser test suites, whole-workspace builds,
synthetic load, and a git push whose pre-push hook runs any of those. Parallel agents
are fine; parallel heavy gates make browser tests flake for no reason.

Usage: heavy.py [--wait SEC] -- COMMAND [ARGS ...]
Blocks until the machine-wide lock is free (or --wait runs out), runs COMMAND,
and exits with its exit code. The lock is released when the process ends, even on a crash.
"""
import argparse
import fcntl
import os
import subprocess
import sys
import time

STATE = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
                     "qwen-skill")
LOCK = os.path.join(STATE, "heavy.lock")


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("--wait", type=int, default=4 * 3600, help="give up after this many seconds")
    p.add_argument("cmd", nargs=argparse.REMAINDER)
    a = p.parse_args()
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    if not cmd:
        sys.exit("heavy: no command (usage: heavy.py -- COMMAND ...)")

    os.makedirs(STATE, exist_ok=True)
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    start = time.time()
    announced = False
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if not announced:
                holder = os.pread(fd, 200, 0).decode(errors="replace").strip()
                print(f"heavy: waiting for the running heavy gate ({holder or 'unknown'})",
                      file=sys.stderr, flush=True)
                announced = True
            if time.time() - start > a.wait:
                sys.exit(f"heavy: gave up after {a.wait}s waiting for the lock")
            time.sleep(5)
    waited = int(time.time() - start)
    os.ftruncate(fd, 0)
    os.pwrite(fd, f"pid {os.getpid()}: {' '.join(cmd)[:150]}".encode(), 0)
    if waited:
        print(f"heavy: got the lock after {waited}s", file=sys.stderr, flush=True)
    try:
        code = subprocess.call(cmd)
    except FileNotFoundError:
        sys.exit(f"heavy: command not found: {cmd[0]}")
    except KeyboardInterrupt:
        code = 130
    os.ftruncate(fd, 0)
    sys.exit(code)


if __name__ == "__main__":
    main()
