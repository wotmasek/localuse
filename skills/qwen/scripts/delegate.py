#!/usr/bin/env python3
"""Run one task on a local model through `opencode run` and print a short summary.

The full event log goes to a file, so the caller (Claude) reads only the summary.

Usage:
  delegate.py [--session ID] [--dir DIR] [--model PROVIDER/MODEL] [--timeout SEC] [BRIEF ...]
  The brief comes from the arguments, or from stdin when none are given.
  The model comes from --model, else QWEN_MODEL, else the model discover.py saved.
  The context window comes from QWEN_CONTEXT, else the one discover.py saved.
  Parallel runs: each run takes one of N slots (QWEN_PARALLEL, else the server's slot count
  discover.py saved, else 2) and queues while all are busy, so several pieces can run at once
  in their own worktrees. Heavy gates go through heavy.py, one at a time machine-wide.
"""
import argparse
import fcntl
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

CACHE = os.path.join(os.path.expanduser("~"), ".config", "qwen-skill", "env.json")
STATE_ROOT = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
                          "qwen-skill")
STATE = os.path.join(STATE_ROOT, "runs")
SLOTS = os.path.join(STATE_ROOT, "slots")
TMP_ROOT = os.path.join(STATE_ROOT, "tmp")
HEAVY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "heavy.py")
DEFAULT_PARALLEL = 2
KEEP_LOGS = 100
HEAD_LIMIT = 3000   # SUMMARY + TESTS
NOTES_LIMIT = 4000  # NOTES is never cut below this: it is the part the orchestrator needs most
CONTEXT_WARN = 0.7
WORKER_FLAG = "QWEN_SKILL_WORKER"


def saved_setup():
    """(model, context, endpoint, parallel) as discover.py saved them; None where unknown."""
    try:
        with open(CACHE) as f:
            env = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None, None, None, None
    model = env.get("chosen_model")
    row = next((m for m in env.get("models", []) if m.get("model") == model), {})
    return model, row.get("context"), row.get("endpoint"), row.get("parallel")


def server_down(endpoint):
    """A reason string when the model server does not answer at all; None when it is up.
    Any HTTP answer (401 included) counts as up: only a refused or timed-out connection is down."""
    try:
        urllib.request.urlopen(endpoint.rstrip("/") + "/models", timeout=3)
    except urllib.error.HTTPError:
        return None
    except (urllib.error.URLError, OSError) as e:
        return str(getattr(e, "reason", e))
    return None


def take_slot(n, wait):
    """Hold one of n slot locks for the life of this process; queue while all are busy.
    Returns (slot number, seconds waited, fd to keep open)."""
    os.makedirs(SLOTS, exist_ok=True)
    start, announced = time.time(), False
    while True:
        for i in range(1, n + 1):
            fd = os.open(os.path.join(SLOTS, f"slot-{i}.lock"), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return i, int(time.time() - start), fd
            except BlockingIOError:
                os.close(fd)
        if not announced:
            print(f"delegate: all {n} slots busy, queued", file=sys.stderr, flush=True)
            announced = True
        if time.time() - start > wait:
            sys.exit(f"delegate: no free slot after {wait}s (QWEN_PARALLEL={n})")
        time.sleep(10)


def git_status(cwd):
    try:
        out = subprocess.run(["git", "status", "--porcelain"], cwd=cwd,
                             capture_output=True, text=True, timeout=30)
        return out.stdout.splitlines() if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def cut_middle(text, limit):
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + "\n… [cut] …\n" + text[-half:]


def shape_report(report, log_path):
    """Keep NOTES whole; shorten SUMMARY/TESTS from the middle if they run long."""
    m = re.search(r"^\s*\**NOTES\**\s*:", report, re.MULTILINE)
    if not m:
        return cut_middle(report, HEAD_LIMIT + NOTES_LIMIT)
    head, notes = report[:m.start()].rstrip(), report[m.start():].strip()
    out = cut_middle(head, HEAD_LIMIT) + "\n" + cut_middle(notes, NOTES_LIMIT)
    if len(head) > HEAD_LIMIT or len(notes) > NOTES_LIMIT:
        out += f"\n[report shortened; full text in {log_path}]"
    return out


def prune_logs():
    logs = sorted(glob.glob(os.path.join(STATE, "*.jsonl")))
    for old in logs[:-KEEP_LOGS]:
        try:
            os.remove(old)
        except OSError:
            pass


def main():
    if os.environ.get(WORKER_FLAG):
        sys.exit("delegate: refusing to run inside a delegated worker (recursion)")

    saved_model, saved_ctx, endpoint, saved_parallel = saved_setup()
    p = argparse.ArgumentParser()
    p.add_argument("--session", help="continue this opencode session (fix rounds only)")
    p.add_argument("--dir", default=".", help="repository or worktree to work in")
    p.add_argument("--model", default=os.environ.get("QWEN_MODEL") or saved_model)
    p.add_argument("--timeout", type=int, default=3600)
    p.add_argument("brief", nargs="*")
    a = p.parse_args()

    brief = " ".join(a.brief).strip() or sys.stdin.read().strip()
    if not brief:
        sys.exit("delegate: empty brief")
    if not a.model:
        sys.exit("delegate: no model; run discover.py first, or set QWEN_MODEL")
    opencode = shutil.which("opencode")
    if not opencode:
        sys.exit("delegate: `opencode` not found on PATH")
    window = int(os.environ.get("QWEN_CONTEXT") or saved_ctx or 0)
    parallel = max(1, int(os.environ.get("QWEN_PARALLEL") or saved_parallel or DEFAULT_PARALLEL))
    if endpoint:
        down = server_down(endpoint)
        if down:
            sys.exit(f"delegate: model server not reachable at {endpoint} ({down}); start it, "
                     "then retry (run discover.py if it moved)")

    workdir = os.path.abspath(a.dir)
    before = git_status(workdir)

    os.makedirs(STATE, exist_ok=True)
    prune_logs()
    run_id = time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}"
    log_path = os.path.join(STATE, run_id + ".jsonl")
    slot, waited, _slot_fd = take_slot(parallel, a.timeout)

    cmd = [opencode, "run", "--model", a.model, "--dir", workdir, "--format", "json", "--auto"]
    if a.session:
        cmd += ["--session", a.session]
    cmd += ["--", brief]

    env = dict(os.environ)
    # Without these, opencode tries to reach models.opencode.ai and can hang offline.
    env.setdefault("OPENCODE_DISABLE_MODELS_FETCH", "true")
    env.setdefault("OPENCODE_DISABLE_AUTOUPDATE", "true")
    # opencode also loads Claude Code skills, this one included; the worker must not see it.
    # QWEN_WORKER_CLAUDE_SKILLS=1 keeps the user's other Claude skills visible to the worker.
    if not os.environ.get("QWEN_WORKER_CLAUDE_SKILLS"):
        env.setdefault("OPENCODE_DISABLE_CLAUDE_CODE_SKILLS", "true")
    env[WORKER_FLAG] = "1"
    # The worker runs heavy gates through this, one at a time machine-wide.
    env["QWEN_HEAVY"] = HEAVY
    # Keep the worker's scratch files out of the system /tmp; removed after the run.
    tmpdir = os.path.join(TMP_ROOT, run_id)
    os.makedirs(tmpdir, exist_ok=True)
    env["TMPDIR"] = env["TMP"] = env["TEMP"] = tmpdir

    status, code = "ok", 0
    with open(log_path, "w") as log:
        # The brief goes first, so a failed run can be retried without rewriting it.
        log.write(json.dumps({"type": "brief", "dir": workdir, "session": a.session,
                              "text": brief}) + "\n")
        log.flush()
        try:
            # stdin closed: opencode also reads stdin and would block forever on an open pipe.
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=log, text=True, timeout=a.timeout, env=env, cwd=workdir)
            stdout, code = proc.stdout, proc.returncode
            if code != 0:
                status = "failed"
        except subprocess.TimeoutExpired as e:
            stdout = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            status, code = "timeout", -1
        log.write(stdout)
    shutil.rmtree(tmpdir, ignore_errors=True)

    session, step_text, report_text, tools, errors = a.session, [], "", 0, []
    tok_in = tok_out = last_ctx = 0
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        session = ev.get("sessionID") or session
        part = ev.get("part") or {}
        kind = ev.get("type")
        if kind == "step_start":
            step_text = []
        elif kind == "text" and part.get("text"):
            step_text.append(part["text"])
            # The report is the last step that said something; a later empty step must not erase it.
            report_text = "\n".join(step_text)
        elif kind == "tool_use":
            tools += 1
        elif kind == "step_finish":
            t = part.get("tokens") or {}
            cache = t.get("cache") or {}
            tok_in += t.get("input", 0)
            tok_out += t.get("output", 0)
            last_ctx = t.get("input", 0) + cache.get("read", 0) + cache.get("write", 0) + t.get("output", 0)
        elif kind == "error":
            errors.append(json.dumps(ev.get("error") or ev)[:500])

    warnings = []
    overflow = any(re.search(r"overflow|context.{0,20}(length|window|exceed)|too many tokens", e, re.I)
                   for e in errors)
    if overflow and report_text and status != "timeout":
        # The work and the report were done before the context ran out: the result is usable.
        status = "ok"
        warnings.append("context overflow after the report: work finished, but start the next "
                        "piece in a fresh session")
    elif errors and status == "ok":
        status = "failed"

    if window and last_ctx:
        share = last_ctx / window
        if share >= CONTEXT_WARN:
            warnings.append(f"session context at {share:.0%} of {window}: use a fresh session "
                            "for anything beyond a short fix round")

    after = git_status(workdir)
    report = shape_report(report_text.strip(), log_path) if report_text.strip() \
        else "(no report text)"

    print(f"status: {status} (exit {code})")
    print(f"session: {session or 'unknown'}")
    print(f"slot: {slot}/{parallel}" + (f" (queued {waited}s)" if waited else ""))
    ctx_note = f", context={last_ctx}" + (f"/{window}" if window else "")
    print(f"qwen_tokens: in={tok_in} out={tok_out}{ctx_note}, tool_calls={tools}")
    print(f"log: {log_path}")
    if after is None:
        print("changed_files: (not a git repository)")
    else:
        changed = [l for l in after if l not in (before or [])]
        print("changed_files:" + ("" if changed else " none"))
        for l in changed:
            print("  " + l)
    for w in warnings:
        print("warning: " + w)
    for e in errors:
        print("error: " + e)
    print("qwen_report:")
    print(report)
    sys.exit(0 if status == "ok" else 1)


if __name__ == "__main__":
    main()
