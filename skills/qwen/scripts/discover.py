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


def http_json(url, data=None, api_key=None):
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        req = urllib.request.Request(url, data=json.dumps(data).encode() if data else None,
                                     headers=headers)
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


# Runtime context first; the trained maximum only when nothing else is reported.
CONTEXT_KEYS = ["n_ctx", "max_model_len", "loaded_context_length", "context_length",
                "max_context_length", "n_ctx_train"]


def find_context(obj):
    """Context size reported by an OpenAI-compatible server (llama.cpp, vLLM, LM Studio, ...)."""
    found = {}

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in CONTEXT_KEYS and isinstance(v, int) and v > 0:
                    found.setdefault(k, v)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    return next((found[k] for k in CONTEXT_KEYS if k in found), None)


def resolve_secret(value):
    """opencode config values can be '{env:NAME}' or '{file:PATH}' references."""
    m = re.fullmatch(r"\{env:([A-Za-z_][A-Za-z0-9_]*)\}", value or "")
    if m:
        return os.environ.get(m.group(1))
    m = re.fullmatch(r"\{file:(.+)\}", value or "")
    if m:
        try:
            with open(os.path.expanduser(m.group(1).strip())) as f:
                return f.read().strip()
        except OSError:
            return None
    return value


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


def load_jsonc(path):
    """Parse an opencode.json/.jsonc file: strip comments outside strings and trailing commas."""
    try:
        text = open(path).read()
    except OSError:
        return {}
    out, i, in_str = [], 0, False
    while i < len(text):
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\":
                out.append(text[i + 1:i + 2])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            i = text.find("\n", i)
            i = len(text) if i < 0 else i
            continue
        elif text.startswith("/*", i):
            i = text.find("*/", i)
            i = len(text) if i < 0 else i + 2
            continue
        else:
            out.append(c)
        i += 1
    try:
        return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))
    except json.JSONDecodeError:
        return {}


def raw_api_keys(repo):
    """provider id -> apiKey from the raw config files; `opencode debug config` masks secrets."""
    home_cfg = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                            "opencode")
    paths = [os.path.join(home_cfg, n) for n in ("opencode.json", "opencode.jsonc", "config.json")]
    if os.environ.get("OPENCODE_CONFIG"):
        paths.append(os.environ["OPENCODE_CONFIG"])
    d, chain = repo, []
    while True:  # project configs, nearest last so they win
        chain += [os.path.join(d, n) for n in ("opencode.json", "opencode.jsonc")]
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    paths += reversed(chain)
    keys = {}
    for path in paths:
        for pid, prov in (load_jsonc(path).get("provider") or {}).items():
            key = (prov.get("options") or {}).get("apiKey")
            if key:
                keys[pid] = key
    return keys


def opencode_providers(repo):
    """Local opencode providers: id -> {url, api_key, models: {model id: declared tool support}}.

    opencode also enables cloud providers on its own when it finds their credentials in the
    environment, so only providers with a local or LAN baseURL count.
    """
    try:
        cfg = json.loads(run(["opencode", "debug", "config"], cwd=repo) or "{}")
    except json.JSONDecodeError:
        return {}
    providers, keys = {}, raw_api_keys(repo)
    for pid, prov in (cfg.get("provider") or {}).items():
        opts = prov.get("options") or {}
        url = opts.get("baseURL") or ""
        host = urllib.parse.urlparse(url).hostname or ""
        if not LOCAL_HOST.match(host):
            continue
        providers[pid] = {"url": url.rstrip("/"), "api_key": resolve_secret(keys.get(pid)),
                          "models": {mid: meta.get("tool_call")
                                     for mid, meta in (prov.get("models") or {}).items()}}
    return providers


def probe_provider(prov):
    """Ask a configured provider's own endpoint what it serves, with its API key."""
    data = http_json(prov["url"] + "/models", api_key=prov["api_key"])
    if not data:
        return None
    served = {}
    for m in data.get("data", []) or data.get("models", []):
        mid = m.get("id") or m.get("name") or m.get("model")
        if mid:
            served[mid] = find_context(m) or find_context(data)
    # A single-model server (llama.cpp) often reports a file name as the id: match it to the
    # single model configured in opencode.
    if len(served) == 1 and len(prov["models"]) == 1:
        served = {next(iter(prov["models"])): next(iter(served.values()))}
    return served


def server_slots(prov):
    """How many requests the provider's server runs in parallel, when it says so; else None.
    Basalt: /metrics engine.batch_slots; llama.cpp: /props total_slots."""
    root = re.sub(r"/v1/?$", "", prov["url"])
    m = http_json(root + "/metrics", api_key=prov["api_key"]) or {}
    n = (m.get("engine") or {}).get("batch_slots") if isinstance(m, dict) else None
    if not n:
        props = http_json(root + "/props", api_key=prov["api_key"]) or {}
        n = props.get("total_slots") if isinstance(props, dict) else None
    return int(n) if isinstance(n, (int, float)) and n >= 1 else None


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
        items = data.get("models", []) if kind == "ollama" else data.get("data", [])
        for item in items:
            name = item.get("name") or item.get("model") if kind == "ollama" else item.get("id")
            if not name:
                continue
            info = {"server": server, "tools": None, "context": find_context(item)}
            if kind == "ollama":
                show = http_json("http://127.0.0.1:11434/api/show", {"model": name}) or {}
                info["tools"] = "tools" in (show.get("capabilities") or [])
                ctx = [v for k, v in (show.get("model_info") or {}).items() if k.endswith(".context_length")]
                info["context"] = ctx[0] if ctx else None
            served[name] = info

    providers = opencode_providers(repo) if "opencode" in clis else {}

    rows = []
    for pid, prov in providers.items():
        # The provider's own endpoint is the truth: it may run on any port and need a key.
        own = probe_provider(prov) or {}
        slots = server_slots(prov) if own else None
        host = urllib.parse.urlparse(prov["url"]).netloc
        for name, toolcall in prov["models"].items():
            tier, rank = rate(name, table)
            s = served.get(name, {})
            reachable = name in own or bool(s)
            rows.append({"model": f"{pid}/{name}", "tier": tier, "rank": rank,
                         "server": (f"{pid} @ {host}" if name in own else s.get("server")),
                         "tools": s["tools"] if s.get("tools") is not None else toolcall,
                         "context": own.get(name) or s.get("context"),
                         "in_opencode": True, "reachable": reachable,
                         "endpoint": prov["url"], "parallel": slots})
    in_oc = {name for prov in providers.values() for name in prov["models"]}
    for name, s in served.items():
        if name not in in_oc:
            tier, rank = rate(name, table)
            rows.append({"model": name, "tier": tier, "rank": rank, "server": s["server"],
                         "tools": s["tools"], "context": s["context"], "in_opencode": False,
                         "reachable": True})

    usable = [r for r in rows if r["in_opencode"] and r["tier"] == "ok" and r["tools"] is not False]
    # A model whose server answers now beats one that is only configured.
    usable.sort(key=lambda r: (not r["reachable"], r["rank"]))
    chosen = usable[0]["model"] if usable else None

    warnings = []
    if "opencode" not in clis:
        warnings.append("opencode is not installed: the skill needs it to run the local agent")
    for r in rows:
        if r["tier"] == "ok" and not r["in_opencode"]:
            warnings.append(f"{r['model']} ({r['server']}) is good enough but not configured in opencode")
        if r["in_opencode"] and r["tier"] == "ok" and not r["reachable"]:
            warnings.append(f"{r['model']}: configured, but its server did not answer now")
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
              f"tools={r['tools']}, context={r['context'] or '?'}, in_opencode={r['in_opencode']}, "
              f"reachable={r['reachable']}")
    for w in warnings:
        print("warning: " + w)
    print(f"saved: {CACHE}")


if __name__ == "__main__":
    main()
