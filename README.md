# localuse

Claude Code skills for doing more of the work on local models and spending fewer Claude tokens.

## `/qwen`: delegate coding to a local agent

`/qwen <task>` turns Claude into an orchestrator. A local model running in [opencode](https://opencode.ai) does the reading and writing; Claude plans, writes briefs, checks results and reports. Every code change is reviewed by a separate Claude subagent before it is committed.

- **Claude** splits the task into a few large pieces, writes a self-contained brief for each and verifies the result cheaply (test output, changed files), without reading the codebase itself.
- **The local agent** explores the repo, writes code and runs tests.
- **The reviewer** (Opus, `medium` effort, or `high` on security-critical paths) reads the diff first, then the task, brief and the agent's report, and treats the report's claims as things to check.
- Blocking findings go back to the local agent for at most 2 fix rounds. After that the skill stops and asks you; Claude never takes over the coding on its own.

- **UI components are Claude's.** For a new component, variant or layout pattern, Claude writes the spec and the component code on your design tokens, and approves one screenshot of all its states. The local agent rolls the component out without touching it, and a Playwright visual test with zero tolerance proves the pixels stayed the same. The design-system context is kept in a short `DESIGN.md` in your repo, if you allow it. See [`references/design.md`](skills/qwen/references/design.md).

The full flow, with the delegation rules, is in [`docs/flow.png`](docs/flow.png).

### Requirements

- Claude Code
- [opencode](https://opencode.ai) on `PATH`
- a local model server (Ollama, LM Studio, llama.cpp or vLLM) with a model at least close to Qwen3-Coder at agentic coding, with tool calling and a context of at least 32k
- Python 3 (standard library only)
- a git repository to work in

### Install

```bash
git clone https://github.com/wotmasek/localuse.git
mkdir -p ~/.claude/skills
ln -s "$(pwd)/localuse/skills/qwen" ~/.claude/skills/qwen
```

The symlink means a `git pull` updates the skill. Copy the folder instead if you'd rather pin a version.

### Configure the local model in opencode

opencode has to know the local server. For Ollama, put this in `~/.config/opencode/opencode.json` (or `opencode.json` in a project):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "ollama": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Ollama",
      "options": { "baseURL": "http://localhost:11434/v1" },
      "models": {
        "qwen3-coder:30b": { "name": "Qwen3 Coder 30B", "tool_call": true }
      }
    }
  }
}
```

**Ollama context:** Ollama serves models with a small context by default, and an agent with a truncated context silently loses most of its task. Start the server with a larger one, for example `OLLAMA_CONTEXT_LENGTH=65536 ollama serve`.

### Use

```
/qwen add rate limiting to the login endpoint
/qwen --rescan        # detect the local setup again
```

On first use the skill runs `scripts/discover.py`. It finds local model servers and the opencode providers that point at them (any port, with the provider's API key), rates the models against [`references/models.json`](skills/qwen/references/models.json), and saves its choice to `~/.config/qwen-skill/env.json`. Set `QWEN_MODEL=provider/model` and `QWEN_CONTEXT=<tokens>` to override the detected model and context size. Run logs go to `~/.local/state/qwen-skill/runs/` (the last 100 are kept).

Only providers with a local or LAN address count. opencode also turns on paid cloud providers by itself when it finds their credentials in your environment, and the skill must not pick those.

`references/models.json` decides which models are good enough. It is a starting point, so edit it to match what works on your machine.

### Safety

The local agent runs with opencode's `--auto`, which approves its own commands without asking; otherwise it would stop at the first permission prompt. Before the first delegation the skill asks for a clean git tree, every brief forbids push, deploy and destructive commands, and each finished piece is committed locally so you can roll it back. For a hard block that the model can't ignore, add `deny` rules (for example for `git push`) to the `permission` section of your opencode config.

The worker doesn't see your Claude Code skills: `delegate.py` sets `OPENCODE_DISABLE_CLAUDE_CODE_SKILLS` for opencode, so the local agent can't load `/qwen` and call itself. Set `QWEN_WORKER_CLAUDE_SKILLS=1` to give it your other skills back; the recursion guard stays on either way.

### Troubleshooting

- **A push with a long pre-push hook fails with exit 141 although the gates are green.** git opens the SSH connection to GitHub before the hook runs, and GitHub drops it while the hook runs. Keep it alive: `GIT_SSH_COMMAND="ssh -o ServerAliveInterval=20 -o ServerAliveCountMax=60" git push …`.
- **Gates turn red at random while the local model and builds run.** Two heavy gates at once overload the machine and browser tests start flaking. Several local agent sessions can run in parallel (one per server slot, the rest queue), but every heavy gate runs through `scripts/heavy.py`, one at a time machine-wide. Don't start heavy commands by hand outside it during a run.
- **Plugins or hooks that force a minimal output style** (for example a SessionStart hook that switches the session into a terse mode) can conflict with a project's rules and with UI work. Turn them off for projects that forbid them.

### Status

Early version. Used on one real migration backlog with a local Qwen 35B-A3B model; the fixes from that run are in. The scripts are tested against mock model servers.
