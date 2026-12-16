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

## Finding the local setup

The machine's local coding setup is detected once and saved, not on every run, because scanning costs time and tokens and rarely changes.

Run `python3 <skill-dir>/scripts/discover.py --dir <repo>` when any of these holds:

- `~/.config/qwen-skill/env.json` doesn't exist (first use),
- the task text starts with `--rescan` (drop that flag from the task afterwards),
- `delegate.py` fails in a way that points at the setup: model not found, connection refused, provider error.

Otherwise skip it: `delegate.py` reads the saved model by itself.

The script checks the CLIs on PATH, the local model servers (Ollama, LM Studio, llama.cpp, vLLM), the providers opencode can use, hardware, and rates each model against `references/models.json`: a model has to be at least close to Qwen3-Coder at agentic coding, support tool calling, and have a context of at least 32k. It picks the best usable one and saves it. It only counts opencode providers that point at a local or LAN address, because opencode also enables paid cloud providers on its own when it finds their credentials.

Then act on the result:

- **`chosen_model` is set:** tell the user in one line which model will be used, and pass on any warnings. A small Ollama context warning matters: without it fixed, the agent silently loses most of its task.
- **`chosen_model: NONE`, but a good model is served and not configured in opencode:** show the user the provider entry to add to their `opencode.json` (local `baseURL`, the model id) and stop. Don't edit their config yourself.
- **Only models rated `unknown`:** list them and ask the user whether one of them is good enough. If they say yes, add its name pattern to the `ok` list in `references/models.json` and run discovery again.
- **Only `below` or nothing at all:** say so and stop. Don't fall back to a weak model: it would fail the work and you would end up paying for the fixes.

`QWEN_MODEL` set in the environment overrides the saved choice.

## Before the first delegation

If `git status --porcelain` shows uncommitted changes, tell the user before the first delegation: Qwen runs with auto-approved permissions, and a clean tree is what makes its work easy to inspect and revert. Continue only once they say so.

## When you do the work yourself

Only in these cases:

1. Writing the brief would cost about as much as making the change: a few lines in a file already in your context.
2. The decision depends on context from your conversation with the user that Qwen can't get without a long explanation: product choices, picking between options. Make the decision, then delegate the implementation.
3. Designing UI components: new components, variants, states and layout patterns. You write the component code yourself, so the user gets your design pixel for pixel; Qwen builds the screenshot test and rolls the component out. See "UI design" below.
4. Verifying, integrating and reporting: that is your job.

Everything else goes to Qwen, including feature work, refactors, debugging and **exploration**. If you need to understand how something works in the repo, ask Qwen and request a short answer, instead of opening files.

## What to delegate and what to ask back

| Task | Qwen returns |
|---|---|
| Implementation, refactor, tests, boilerplate | Changed files plus the report format below |
| Exploration ("how does X work", "where is Y handled") | A concise answer with file:line references, at most ~200 words |
| Debugging | Root cause and evidence (reproduction steps) in SUMMARY, the fix with a test, report format below |
| UI: screenshot harness, rollout of a component you wrote, using existing components | Changed files, list of call sites, visual test result, report format below |
| Push, deploy, irreversible operations | Never delegated; forbidden in every brief |

## UI design

When the task needs a new visual component, a new variant or state of one, or a new layout pattern, read `references/design.md` and follow it. In short: you own the look. You design the component and write its code on the project's design tokens, approve one screenshot of all its states as the standard, and Qwen rolls it out without touching the component, with a visual test proving the pixels didn't change. Using existing components, wiring data and copy changes need none of this and go to Qwen as usual.

## Splitting the task

- **Prefer few, larger pieces.** Each brief has fixed overhead, and Qwen keeps coherence better on a whole feature than on fragments. One feature is one brief by default.
- Split only when parts are independent, when the whole won't fit in Qwen's context, or at a natural checkpoint (explore first, then implement).
- Every piece needs a checkable "done": tests pass, a command prints X, a file contains Y. If you can't state one, the piece is cut wrong.
- Run pieces one after another, never in parallel: they share one working tree.

Before starting, show the user the plan in at most 3 lines and proceed. Wait for their go-ahead only if the plan has more than 3 pieces or includes a critical path (see below).

## Writing the brief

Qwen has not seen your conversation. The brief is all it knows, so it must stand alone. Point to files; don't paste code into the brief, because Qwen reads files with its own tokens, not yours.

```
GOAL: what must work when you are done (1-2 sentences)
CONTEXT: only what you can't find in the repo (decisions, requirements from the user)
SCOPE: where to start looking; what not to touch
DONE WHEN: checkable criterion + the exact test command
CONSTRAINTS: no git push, no deploy, no destructive commands, no commits; don't change public APIs unless required
REPORT: for code changes, exactly this, nothing longer:
  SUMMARY: what you changed and why, at most 5 sentences
  TESTS: commands you ran and their result
  NOTES: anything uncertain, assumptions you made, risks you see, things you skipped ("none" if none)
  (for exploration tasks: the answer format from the table above)
```

NOTES matters most: it is where Qwen tells you and the reviewer what it wasn't sure about. Ask for it in every code brief.

Write briefs in English: they are shorter and models follow them better.

## Running Qwen

```bash
python3 <skill-dir>/scripts/delegate.py --dir <repo> <<'BRIEF'
...brief...
BRIEF
```

`<skill-dir>` is this skill's base directory. The script prints only a summary: `status`, `session`, `changed_files`, and Qwen's final report. The full event log is in the file it names; open it only when something is unclear and the summary doesn't explain it.

Local runs can take longer than the Bash tool's 10-minute limit. Run the script with `run_in_background: true` and wait for the completion notification instead of polling. Keep the `session` id: fix rounds continue that session.

## Verifying (cheap first)

1. **Always:** read the summary, check `changed_files` against the brief's scope, run the tests or linter yourself and read only the tail of the output.
2. If something fails, send the failure to Qwen (fix rounds below) instead of investigating yourself.
3. Read code yourself only when a failure is unclear after Qwen's attempts.

## Review

Every change is reviewed by a separate Claude subagent before it is committed. The only exception is a change that touches nothing but documentation or comments.

Decide whether the change is on a **critical path**: one where a bug carries elevated risk of exposing data or compromising security, for example login and session handling, cryptography, authorization checks, handling of secrets, user input reaching SQL, shell, HTML or file paths, payments, personal data, data deletion. You decide; when in doubt, treat it as critical, because a review is cheap next to an incident.

Spawn the reviewer with the Agent tool, `subagent_type: general-purpose`, `model: opus`, and `effort: medium` for ordinary changes or `effort: high` for critical paths. Build its prompt from `references/reviewer.md`. Give it the user's original task, the brief Qwen got, Qwen's report as returned (on a re-review, the report from its latest fix round), the path classification and how to get the diff.

Qwen's report can point the reviewer at real problems (its NOTES), but its claims are not evidence. The reviewer prompt makes it read the diff first and treat the report as leads to check, so it judges the code and not the claims.

Only findings of severity **critical** or **high** block. Medium and low go into the final report for the user to decide.

## Fix rounds

```
Qwen implements -> tests -> review
  no blocking findings          -> commit
  blocking findings             -> Qwen fixes (same session) -> tests -> re-review
  ... at most 2 fix rounds, each followed by a re-review
  still blocking after round 2:
    fundamentally wrong         -> the reviewer fixes it (exception, see below)
    otherwise                   -> stop, no commit, report to the user
```

- Fix rounds continue Qwen's session with `--session <id>`, and the message is only the failure or the reviewer's findings, passed on as written. Qwen remembers the rest, so this is cheap.
- A test failure without blocking review findings works the same way: at most 2 fix rounds, then one fresh attempt with a better brief in a new session (often the brief was the problem), then stop and report to the user.
- When you stop, never take over the coding yourself. Report what failed and ask the user how to continue: silent takeovers are what destroy the savings.

### The reviewer-fixes exception

It should be rare. It applies only after the second fix round, and only if the change is fundamentally wrong, meaning at least one of these holds:

- the approach itself is wrong (home-made crypto, plaintext passwords, authorization done on the client),
- it meets none of the "done when" criteria,
- the same blocking finding survived both fix rounds, so Qwen isn't converging.

Then spawn a reviewer subagent (same model and effort as for the review) with the findings and allow it to edit the code. A reviewer that wrote the fix is no longer independent, so after its fix run the tests and spawn a **fresh** reviewer to check it. If that fails too, stop and report to the user.

## Committing

After a piece passes tests and review, commit it locally with a short message describing the change. Never push. A commit per piece gives the user a clean rollback point if a later piece breaks something.

## Final report to the user

Keep it short:

- what was done, piece by piece, with commit hashes,
- what Qwen did, what you did yourself and why, and how many fix rounds each piece needed,
- review results: blocking findings fixed, medium and low findings left open,
- anything stopped or unresolved, and what you need from the user.
