---
name: qwen
description: Orchestrate a coding task by delegating the reading and writing to a local Qwen agent (opencode), with Claude planning, verifying and reviewing. Invoked by the user only, as /qwen <task>.
disable-model-invocation: true
---

# Delegate to local Qwen

Task from the user: $ARGUMENTS

If that is empty, ask the user what to do and stop.

## Why this skill exists

The user pays for Claude tokens and runs Qwen locally for free. Qwen is a capable coding agent; treat it as a peer engineer, not an intern. So the split of work is driven by cost:

- **You (Claude) are the orchestrator:** you plan, write briefs, verify, decide, report.
- **Qwen is the worker:** it explores the repo, reads files, writes code, runs commands and tests.
- **A separate Claude reviewer** reads every code change, because reading costs several times less than writing.

Everything you read stays in your context for the rest of the session and is paid for again and again. Your main discipline is **not reading the codebase yourself**. Qwen reads it; you read briefs, short reports, diff stats, test tails and review findings.

The user's and the project's own instructions (CLAUDE.md, AGENTS.md) override the defaults in this skill wherever they differ: reviewer models, branch and push workflow, gates, file locations.

## Finding the local setup

The machine's local coding setup is detected once and saved, not on every run, because scanning costs time and tokens and rarely changes.

Run `python3 <skill-dir>/scripts/discover.py --dir <repo>` when any of these holds:

- `~/.config/qwen-skill/env.json` doesn't exist (first use),
- the task text starts with `--rescan` (drop that flag from the task afterwards),
- `delegate.py` fails in a way that points at the setup: model not found, connection refused, provider error.

Otherwise skip it: `delegate.py` reads the saved model and context size by itself.

The script checks the CLIs on PATH, the model servers on their default ports, and the endpoint of every opencode provider that points at a local or LAN address, using its API key. It rates each model against `references/models.json`: a model has to be at least close to Qwen3-Coder at agentic coding, support tool calling, and have a context of at least 32k. It picks the best usable one, preferring models whose server answers right now. Cloud providers never count, because opencode enables paid ones on its own when it finds their credentials.

Then act on the result:

- **`chosen_model` is set:** tell the user in one line which model will be used, and pass on any warnings. A small Ollama context warning matters: without it fixed, the agent silently loses most of its task.
- **`chosen_model: NONE`, but a good model is served and not configured in opencode:** show the user the provider entry to add to their `opencode.json` (local `baseURL`, the model id) and stop. Don't edit their config yourself.
- **Only models rated `unknown`:** list them and ask the user whether one of them is good enough. If they say yes, add its name pattern to the `ok` list in `references/models.json` and run discovery again.
- **Only `below` or nothing at all:** say so and stop. Don't fall back to a weak model: it would fail the work and you would end up paying for the fixes.

`QWEN_MODEL` and `QWEN_CONTEXT` in the environment override the saved model and context size.

## Workspace

Qwen runs with auto-approved permissions, so it must work in a tree that belongs to this task alone.

- **The checkout is free and clean:** work in it.
- **It has uncommitted changes, or other work is going on in it** (another session, the user, a branch you don't own): don't work there and don't ask the user to clean it. Create a worktree for the task, `git worktree add <path> -b <branch>`, next to the repo and outside it, and pass that path as `--dir`.
- **More than one piece in flight** (see "Pipelining"): one worktree per piece.

Worktrees share one `.git`: its config, its stash and its refs. That is why every brief forbids `git stash` and config changes.

Remove a worktree once its piece is merged.

## When you do the work yourself

Only in these cases:

1. Writing the brief would cost about as much as making the change: a few lines in a file already in your context.
2. The decision depends on context from your conversation with the user that Qwen can't get without a long explanation: product choices, picking between options. Make the decision, then delegate the implementation.
3. Designing UI components: new components, variants, states and layout patterns. You write the component code yourself, so the user gets your design pixel for pixel; Qwen builds the screenshot test and rolls the component out. See "UI design" below.
4. Running long gates (full CI check, e2e suites): you start them in the background and read only the tail. That costs you a few hundred tokens, and keeps Qwen free for the next piece.
5. Verifying, integrating, merging and reporting: that is your job.

Everything else goes to Qwen, including feature work, refactors, debugging and **exploration**. If you need to understand how something works in the repo, ask Qwen and request a short answer, instead of opening files.

## What to delegate and what to ask back

| Task | Qwen returns |
|---|---|
| Implementation, refactor, tests, boilerplate | Changed files plus the report format below |
| Exploration ("how does X work", "where is Y handled") | A concise answer with file:line references, at most ~200 words |
| Debugging | Root cause and evidence in SUMMARY, the fix with a test, report format below |
| Environment setup: install, build, database, local services, test lanes | What it ran, what works now, what is still broken and why, report format below |
| UI: screenshot harness, rollout of a component you wrote, using existing components | Changed files, list of call sites, visual test result, report format below |
| Push, deploy, irreversible operations | Never delegated; forbidden in every brief |

Environment setup is a good fit for Qwen: it means reading a lot of operational docs and trying things, which is exactly the reading you shouldn't pay for.

For debugging, ask for evidence of the classification: a failure is "flaky" or "deterministic" only after several runs, including one on the base commit. Qwen's first verdicts can be premature.

## UI design

When the task needs a new visual component, a new variant or state of one, or a new layout pattern, read `references/design.md` and follow it. In short: you own the look. You design the component and write its code on the project's design tokens, approve one screenshot of all its states as the standard, and Qwen rolls it out without touching the component, with a visual test proving the pixels didn't change. Using existing components, wiring data and copy changes need none of this and go to Qwen as usual.

## Splitting the task

- **Prefer few, larger pieces, but not too large.** Each brief has fixed overhead, and Qwen keeps coherence better on a whole feature than on fragments. But a piece that spans many areas runs Qwen out of context: one brief covering server, client core, contract, tests and mutation tests took 277 tool calls and overflowed. Split when a piece touches more than two packages or top-level modules, and split further when a previous piece ended above ~70% of the context window.
- Split also when parts are independent, or at a natural checkpoint (explore first, then implement).
- Every piece needs a checkable "done": a gate passes, a command prints X, a file contains Y. If you can't state one, the piece is cut wrong.

Before starting, show the user the plan in at most 3 lines and proceed. Wait for their go-ahead only if the plan has more than 3 pieces or includes a critical path (see below).

## Pipelining

Long gates leave Qwen idle if pieces run strictly one after another. Overlap them instead:

1. Piece N: Qwen implements, then quick checks (unit tests, typecheck, lint, the tests near the change), then review.
2. Piece N moves to its long gates, which you run in the background. Meanwhile Qwen starts piece N+1 in its own worktree. If N+1 builds on N, branch it from N's branch.
3. Merge N into the target branch only when its gates are green and its review passed. If N needs fixes, fix them on N's branch, then rebase N+1.

Run several Qwen sessions in parallel, one worktree each. `delegate.py` takes one of the model server's parallel slots before it starts and queues while all are busy (the count comes from discovery, `QWEN_PARALLEL` overrides it, default 2), so you can start pieces freely. What overloads the machine is heavy gates, not the agents: e2e suites, the full CI check, browser test suites, whole-workspace builds and synthetic load make browser tests flake when two run at once. Run every heavy gate, yours and Qwen's, through `python3 <skill-dir>/scripts/heavy.py -- <command>`: it lets one run at a time machine-wide and queues the rest. A `git push` whose pre-push hook runs a heavy gate goes through it too.

## Writing the brief

Qwen has not seen your conversation. The brief is all it knows, so it must stand alone. Point to files; don't paste code into the brief, because Qwen reads files with its own tokens, not yours.

```
GOAL: what must work when you are done (1-2 sentences)
CONTEXT: only what you can't find in the repo (decisions, requirements from the user);
  for a piece after the first, the path of the handoff file
SCOPE: where to start looking; what not to touch
DONE WHEN: checkable criterion + the exact gate commands, including the repo's full gate
  (the one CI or the pre-push hook runs), not only unit tests and typecheck
CONSTRAINTS:
  - first read CLAUDE.md / AGENTS.md in the repo and follow their rules
  - <copy the repo's hard rules here: data and security invariants, forbidden paths, file locations>
  - no git push, no commits, no git stash, no git config changes, no deploy, no destructive commands
  - test and debug code must not weaken a safety check outside tests (no env switch that disables a constraint)
  - run e2e, the full CI check, browser test suites, whole-workspace builds and any load generation only through `"$QWEN_HEAVY" -- <command>`
  - test fixtures use only values the production writer can produce; name that writer
  - don't change public APIs unless required
REPORT: in English, exactly this, nothing longer:
  SUMMARY: what you changed and why, at most 5 sentences
  TESTS: commands you ran and their result
  NOTES: anything uncertain, assumptions you made, risks you see, things you skipped ("none" if none)
  (for exploration tasks: the answer format from the table above)
```

- **NOTES matters most:** it is where Qwen tells you and the reviewer what it wasn't sure about. Ask for it in every code brief.
- **Copy the repo's hard rules into CONSTRAINTS** even though the brief also says to read CLAUDE.md: a rule written in the brief can't be missed.
- **The full gate in DONE WHEN matters:** otherwise Qwen's "green" means less than it sounds.
- **Write briefs in English** and ask for the report in English: Qwen tends to switch to the language of the repo's docs, which costs you more tokens to read.

## Running Qwen

```bash
python3 <skill-dir>/scripts/delegate.py --dir <repo or worktree> <<'BRIEF'
...brief...
BRIEF
```

`<skill-dir>` is this skill's base directory. The script prints a summary: `status`, `session`, its slot (and how long it queued), token use with the session's context fill, `changed_files`, warnings, and Qwen's final report. NOTES is never cut. The full event log is in `~/.local/state/qwen-skill/runs/`, starting with the brief, so a failed run can be retried from it; open it only when the summary doesn't explain something. If the model server is down, the script stops at once with `model server not reachable`: start the server, then retry. The worker's scratch files go to its own `TMPDIR` under `~/.local/state`, never the system `/tmp`.

- **Run it in the background** (`run_in_background: true`) and wait for the completion notification: local runs take longer than the Bash tool's 10-minute limit.
- **A new piece always starts a new session.** One session carried through exploration, a piece, five fix rounds and a design reached 230k of 262k tokens and died. Use `--session <id>` only for fix rounds of the same piece.
- **Carry context between pieces in a handoff file:** decisions, the design, the state of earlier pieces, at most ~60 lines, in `~/.local/state/qwen-skill/handoff/<repo>.md`. Name it in the next brief's CONTEXT. It is cheaper than a long session and survives one.
- **`warning: context overflow after the report`:** the work and the report are done and usable. Continue normally, but in a fresh session.
- **`warning: session context at N%`:** no more fix rounds in that session beyond a short one; start fresh with the handoff file.

The worker doesn't see your Claude Code skills (the script turns them off for opencode), so it can't call this skill recursively. Set `QWEN_WORKER_CLAUDE_SKILLS=1` only if the user wants the worker to use their other skills.

## Verifying (cheap first)

1. **Always:** read the summary, check `changed_files` against the brief's scope, and run the quick checks yourself, reading only the tail of the output.
2. **Long gates** (full CI check, e2e): run them yourself in the background through `heavy.py`, and read the tail.
3. If something fails, send the failure to Qwen (fix rounds below) instead of investigating yourself.
4. Read code yourself only when a failure is unclear after Qwen's attempts.

## Review

Every change is reviewed by a separate Claude subagent before it is merged. The only exception is a change that touches nothing but documentation or comments.

Decide whether the change is on a **critical path**: one where a bug carries elevated risk of exposing or losing data or compromising security, for example login and session handling, cryptography, authorization checks, handling of secrets, user input reaching SQL, shell, HTML or file paths, payments, personal data, data migration and deletion, sync. You decide; when in doubt, treat it as critical, because a review is cheap next to an incident.

On a critical path the reviewer is the only real gate. Qwen's green tests and its claims ("the scope is proven", "covered by the test") are not evidence: in real use Qwen missed two data-loss bugs while its tests and mutants were green, and a test it called proof passed without the code it was meant to prove.

Spawn the reviewer with the Agent tool, `subagent_type: general-purpose`. Take the model and effort from the user's or the project's instructions when they name one (a project may require a specific model for security review). Otherwise use `model: opus` with `effort: medium` for ordinary changes and `effort: high` for critical paths. Build its prompt from `references/reviewer.md`. Give it the user's original task, the brief Qwen got, Qwen's report as returned (on a re-review, the report from its latest fix round), the path classification and how to get the diff.

Qwen's report can point the reviewer at real problems (its NOTES), but its claims are not evidence. The reviewer prompt makes it read the diff first and treat the report as leads to check, so it judges the code and not the claims.

Only findings of severity **critical** or **high** block. Medium and low go into the final report for the user to decide.

## Fix rounds

```
Qwen implements -> checks -> review
  no blocking findings          -> commit, long gates, merge
  blocking findings             -> Qwen fixes (same session) -> checks -> re-review
  ... at most 2 fix rounds, each followed by a re-review
  still blocking after round 2:
    fundamentally wrong         -> the reviewer fixes it (exception, see below)
    otherwise                   -> stop, no merge, report to the user
```

- Fix rounds continue Qwen's session with `--session <id>`, and the message is only the failure or the reviewer's findings, passed on as written. Qwen remembers the rest, so this is cheap. If the session's context is already high, start a fresh one with the handoff file and the findings instead.
- A failure without blocking review findings works the same way: at most 2 fix rounds, then one fresh attempt with a better brief in a new session (often the brief was the problem), then stop and report to the user.
- When you stop, never take over the coding yourself. Report what failed and ask the user how to continue: silent takeovers are what destroy the savings.

### The reviewer-fixes exception

It should be rare. It applies only after the second fix round, and only if the change is fundamentally wrong, meaning at least one of these holds:

- the approach itself is wrong (home-made crypto, plaintext passwords, authorization done on the client),
- it meets none of the "done when" criteria,
- the same blocking finding survived both fix rounds, so Qwen isn't converging.

Then spawn a reviewer subagent (same model and effort as for the review) with the findings and allow it to edit the code. A reviewer that wrote the fix is no longer independent, so after its fix run the checks and spawn a **fresh** reviewer to check it. If that fails too, stop and report to the user.

## Committing, merging, pushing

- After a piece passes its checks and review, commit it on its branch with a short message describing the change. A commit per piece gives the user a clean rollback point.
- Merge into the target branch only once the long gates are green.
- Don't push unless the user's task or the project's workflow requires it. When it does, push only the working branches that workflow names, never to protected branches (main, master, release branches, or whatever the project protects), and never force-push.

## Final report to the user

Keep it short:

- what was done, piece by piece, with commit hashes and branches,
- what Qwen did, what you did yourself and why, and how many fix rounds each piece needed,
- review results: blocking findings fixed, medium and low findings left open,
- anything stopped or unresolved, and what you need from the user.
