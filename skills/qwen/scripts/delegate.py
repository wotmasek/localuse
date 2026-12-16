#!/usr/bin/env python3
"""Run one task on a local model through `opencode run` and print a short summary.

The full event log goes to a file, so the caller (Claude) reads only the summary.

Usage:
  delegate.py [--session ID] [--dir DIR] [--model PROVIDER/MODEL] [--timeout SEC] [BRIEF ...]
  The brief comes from the arguments, or from stdin when none are given.
  The model comes from --model, else QWEN_MODEL, else the model discover.py saved.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPORT_LIMIT = 2500
CACHE = os.path.join(os.path.expanduser("~"), ".config", "qwen-skill", "env.json")


def saved_model():
    try:
        with open(CACHE) as f:
            return json.load(f).get("chosen_model")
    except (OSError, json.JSONDecodeError):
        return None


def git_status(cwd):
    try:
        out = subprocess.run(["git", "status", "--porcelain"], cwd=cwd,
                             capture_output=True, text=True, timeout=30)
        return out.stdout.splitlines() if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--session", help="continue this opencode session (fix rounds)")
    p.add_argument("--dir", default=".", help="repository to work in")
    p.add_argument("--model", default=os.environ.get("QWEN_MODEL") or saved_model())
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

    workdir = os.path.abspath(a.dir)
    before = git_status(workdir)

    log_dir = os.path.join(tempfile.gettempdir(), "qwen-runs")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}.jsonl")

    cmd = [opencode, "run", "--model", a.model, "--dir", workdir, "--format", "json", "--auto"]
    if a.session:
        cmd += ["--session", a.session]
    cmd += ["--", brief]

    env = dict(os.environ)
    # Without these, opencode tries to reach models.opencode.ai and can hang offline.
    env.setdefault("OPENCODE_DISABLE_MODELS_FETCH", "true")
    env.setdefault("OPENCODE_DISABLE_AUTOUPDATE", "true")

    status, code = "ok", 0
    with open(log_path, "w") as log:
        try:
            # stdin closed: opencode also reads stdin and would block forever on an open pipe.
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=log, text=True,
                                  timeout=a.timeout, env=env, cwd=workdir)
            stdout, code = proc.stdout, proc.returncode
            if code != 0:
                status = "failed"
        except subprocess.TimeoutExpired as e:
            stdout = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            status, code = "timeout", -1
        log.write(stdout)

    session, texts, tools, errors = a.session, [], 0, []
    tok_in = tok_out = 0
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        session = ev.get("sessionID") or session
        part = ev.get("part") or {}
        kind = ev.get("type")
        if kind == "step_start":
            texts = []  # keep only the final step's text: that is the report
        elif kind == "text" and part.get("text"):
            texts.append(part["text"])
        elif kind == "tool_use":
            tools += 1
        elif kind == "step_finish":
            t = part.get("tokens") or {}
            tok_in += t.get("input", 0)
            tok_out += t.get("output", 0)
        elif kind == "error":
            errors.append(json.dumps(ev.get("error") or ev)[:500])

    if errors and status == "ok":
        status = "failed"

    after = git_status(workdir)
    report = "\n".join(texts).strip() or "(no text in final step)"
    if len(report) > REPORT_LIMIT:
        report = report[:REPORT_LIMIT] + f"\n… [truncated, full log: {log_path}]"

    print(f"status: {status} (exit {code})")
    print(f"session: {session or 'unknown'}")
    print(f"qwen_tokens: in={tok_in} out={tok_out}, tool_calls={tools}")
    print(f"log: {log_path}")
    if after is None:
        print("changed_files: (not a git repository)")
    else:
        changed = [l for l in after if l not in (before or [])]
        print("changed_files:" + ("" if changed else " none"))
        for l in changed:
            print("  " + l)
    for e in errors:
        print("error: " + e)
    print("qwen_report:")
    print(report)
    sys.exit(0 if status == "ok" else 1)


if __name__ == "__main__":
    main()
