#!/usr/bin/env python3
"""Find local coding-agent setups and pick a model for the qwen skill.

Checks: CLIs on PATH, local model servers (Ollama, LM Studio, llama.cpp, vLLM),
the models opencode can use, tool-calling support, context size, and hardware.
Prints a short report and saves the result to the cache file, which delegate.py reads.

Usage: discover.py [--dir REPO]
"""
import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import urllib.parse
import urllib.request

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(os.path.expanduser("~"), ".config", "qwen-skill", "env.json")
MIN_CONTEXT = 32768
CLIS = ["opencode", "ollama", "lms", "llama-server", "vllm", "qwen", "aider"]
SERVERS = {  # name -> (models URL, kind)
    "ollama": ("http://127.0.0.1:11434/api/tags", "ollama"),
    "lmstudio": ("http://127.0.0.1:1234/v1/models", "openai"),
    "llama.cpp": ("http://127.0.0.1:8080/v1/models", "openai"),
    "vllm": ("http://127.0.0.1:8000/v1/models", "openai"),
}
# Local servers must not go through any HTTP proxy set in the environment.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_json(url, data=None):
    try:
        req = urllib.request.Request(url, data=json.dumps(data).encode() if data else None,
                                     headers={"Content-Type": "application/json"})
        with OPENER.open(req, timeout=3) as r:
            return json.loads(r.read())
    except Exception:
        return None


def run(cmd, cwd=None, timeout=60):
    try:
        env = dict(os.environ, OPENCODE_DISABLE_MODELS_FETCH="true",
                   OPENCODE_DISABLE_AUTOUPDATE="true")
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env=env)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def hardware():
    out = []
    gpu = run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"])
    out += [f"GPU {l.strip()}" for l in gpu.splitlines() if l.strip()]
    if platform.system() == "Darwin":
        mem = run(["sysctl", "-n", "hw.memsize"]).strip()
        chip = run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip()
        if mem:
            out.append(f"{chip or 'Mac'}, unified memory {int(mem) // 2**30} GiB")
    elif os.path.exists("/proc/meminfo"):
        m = re.search(r"MemTotal:\s+(\d+)", open("/proc/meminfo").read())
        if m:
            out.append(f"RAM {int(m.group(1)) // 2**20} GiB")
    return out or ["unknown"]


def rate(name, table):
    n = name.lower()
    for i, pat in enumerate(table["ok"]):
        if pat in n:
            return "ok", i
    for pat in table["below"]:
        if pat in n:
            return "below", None
    return "unknown", None


LOCAL_HOST = re.compile(r"^(localhost|127\.|0\.0\.0\.0|\[?::1\]?|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|[\w-]+\.local$)")


def opencode_models(repo):
    """provider/model -> declared tool support, for opencode providers pointing at local or LAN hosts.

    opencode also enables cloud providers on its own when it finds their credentials in the
    environment, so only providers with a local baseURL count.
    """
    try:
        cfg = json.loads(run(["opencode", "debug", "config"], cwd=repo) or "{}")
    except json.JSONDecodeError:
        return {}
    models = {}
    for pid, prov in (cfg.get("provider") or {}).items():
        url = ((prov.get("options") or {}).get("baseURL") or "")
        host = urllib.parse.urlparse(url).hostname or ""
        if not LOCAL_HOST.match(host):
            continue
        for mid, meta in (prov.get("models") or {}).items():
            models[f"{pid}/{mid}"] = meta.get("tool_call")
    return models


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dir", default=".")
    a = p.parse_args()
    repo = os.path.abspath(a.dir)
    table = json.load(open(os.path.join(SKILL_DIR, "references", "models.json")))

    clis = [c for c in CLIS if shutil.which(c)]
    served = {}  # model name -> {server, tools, context}
    for server, (url, kind) in SERVERS.items():
        data = http_json(url)
        if not data:
            continue
        names = [m.get("name") or m.get("model") for m in data.get("models", [])] if kind == "ollama" \
            else [m.get("id") for m in data.get("data", [])]
        for name in filter(None, names):
            info = {"server": server, "tools": None, "context": None}
            if kind == "ollama":
                show = http_json("http://127.0.0.1:11434/api/show", {"model": name}) or {}
                info["tools"] = "tools" in (show.get("capabilities") or [])
                ctx = [v for k, v in (show.get("model_info") or {}).items() if k.endswith(".context_length")]
                info["context"] = ctx[0] if ctx else None
            served[name] = info

    oc = opencode_models(repo) if "opencode" in clis else {}

    rows = []
    for full, toolcall in oc.items():
        name = full.split("/", 1)[1]
        tier, rank = rate(name, table)
        s = served.get(name, {})
        rows.append({"model": full, "tier": tier, "rank": rank, "server": s.get("server"),
                     "tools": s["tools"] if s.get("tools") is not None else toolcall,
                     "context": s.get("context"), "in_opencode": True})
    in_oc = {full.split("/", 1)[1] for full in oc}
    for name, s in served.items():
        if name not in in_oc:
            tier, rank = rate(name, table)
            rows.append({"model": name, "tier": tier, "rank": rank, "server": s["server"],
                         "tools": s["tools"], "context": s["context"], "in_opencode": False})

    usable = [r for r in rows if r["in_opencode"] and r["tier"] == "ok" and r["tools"] is not False]
    usable.sort(key=lambda r: r["rank"])
    chosen = usable[0]["model"] if usable else None

    warnings = []
    if "opencode" not in clis:
        warnings.append("opencode is not installed: the skill needs it to run the local agent")
    for r in rows:
        if r["tier"] == "ok" and not r["in_opencode"]:
            warnings.append(f"{r['model']} ({r['server']}) is good enough but not configured in opencode")
        if r["context"] and r["context"] < MIN_CONTEXT:
            warnings.append(f"{r['model']}: model context {r['context']} < {MIN_CONTEXT}, too small for agent work")
    chosen_row = next((r for r in rows if r["model"] == chosen), None)
    if chosen_row and chosen_row["server"] == "ollama":
        ctx = os.environ.get("OLLAMA_CONTEXT_LENGTH")
        if not ctx or int(ctx) < MIN_CONTEXT:
            warnings.append(f"Ollama serves with a small context unless OLLAMA_CONTEXT_LENGTH is set "
                            f"(now: {ctx or 'unset'}); set it to >= {MIN_CONTEXT} for the Ollama server, "
                            f"or the agent silently loses most of its task")

    result = {"chosen_model": chosen, "clis": clis, "hardware": hardware(),
              "models": rows, "warnings": warnings}
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(result, open(CACHE, "w"), indent=2)

    print(f"chosen_model: {chosen or 'NONE'}")
    print("clis: " + (", ".join(clis) or "none"))
    print("hardware: " + "; ".join(result["hardware"]))
    print("models:" + ("" if rows else " none found"))
    for r in rows:
        print(f"  {r['model']}: tier={r['tier']}, server={r['server'] or '-'}, "
              f"tools={r['tools']}, context={r['context'] or '?'}, in_opencode={r['in_opencode']}")
    for w in warnings:
        print("warning: " + w)
    print(f"saved: {CACHE}")


if __name__ == "__main__":
    main()
