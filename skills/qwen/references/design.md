# Designing UI components

Read this when the task needs a new visual component, a new variant or state of one, or a new layout pattern.

The user wants Claude's component designs implemented pixel for pixel. A written description can't deliver that: Qwen would interpret it, and every interpretation drifts. So the pixels have to come from your code, and they are checked automatically against a screenshot you approved.

## Who does what

| Situation | Who |
|---|---|
| New component, new variant or state, new layout pattern | You design it **and write the component code** |
| Using an existing component in a new place, copy changes, wiring data and behaviour | Qwen |
| Rolling a new component out to several places | Qwen, following your USAGE rule |
| Any change to the look of a component you own | You, followed by a new approved screenshot |

Writing the component is a deliberate exception to "Claude doesn't write code". It costs one component's worth of tokens, which is the price of pixel fidelity and far less than chasing drift across a rollout.

## 1. Design-system context: `DESIGN.md`

You design inside the project's design system, but reading its files yourself is expensive. Look for `DESIGN.md` at the repo root.

- **It exists:** read it. Don't explore the repo yourself.
- **It doesn't:** ask the user once whether the skill may add `DESIGN.md`, and later the screenshot baselines, to their repo. If they agree, delegate an exploration brief: Qwen writes `DESIGN.md`, at most ~150 lines, with the token files and token names (colour, spacing, radius, typography, shadow, motion), the styling approach (Tailwind, CSS modules, …), the existing components with their paths and props, where previews or stories live, and how to start the dev server. If they decline, ask Qwen for the same content as a report instead of a file.

After every new component, add one line to `DESIGN.md` naming it, its path and its purpose.

## 2. Design and write the component

Write a short spec. It goes into Qwen's briefs and the reviewer's prompt, and the reasoning is the part code can't carry:

```
INTENT: what the component is for, where the user meets it, what it should feel like, hierarchy
STATES: default, hover, focus-visible, active, disabled, loading, error, empty (those that apply)
BEHAVIOR: interactions, keyboard, motion (duration, easing), what happens on click
USAGE: where to use it, where not, spacing around it (tokens), what it replaces
```

Then write the component in the project's stack:

- Use token names only, never raw hex or px values. That keeps it inside the design system and keeps theming working.
- Implement every state in STATES, plus accessibility: role, aria, visible focus, contrast, and a hit area of at least 44px.
- Reuse the existing primitives listed in `DESIGN.md` instead of re-creating them.
- Follow the user's design preferences: a deliberate look, not a generic one.

Commit the component on its own, so its ownership is clear in history.

## 3. Golden screenshot

Delegate to Qwen. The brief asks for:

- A preview of the component with all states side by side, using the project's existing mechanism (Storybook, a preview route, …) or a minimal dev-only page if there is none.
- A Playwright visual test (`toHaveScreenshot`) of that preview, with animations disabled, fonts loaded before capture, fixed data, a fixed viewport, and `maxDiffPixels: 0`.
- Generating the baseline (`--update-snapshots`), and reporting the screenshot path.

Look at the screenshot once. If something is off, fix your component yourself and have Qwen regenerate the baseline. When it is right, commit the baseline: it is now the approved standard.

If the project has no way to render the component locally, skip the golden screenshot and tell the user that pixel checks are off. Using one shared component everywhere still keeps it consistent.

## 4. Rollout

Delegate to Qwen. The brief asks it to:

- find every place the old pattern is used (grep) and list them before changing anything,
- replace them with the component and wire data and behaviour,
- run the visual test after the changes; it must pass unchanged,
- **not modify the component file**. If the component lacks a prop, state or variant, Qwen says so in NOTES and stops that part. You make the change, then the baseline is regenerated and approved again.

The component's pixels are guaranteed by the shared code and the visual test. The spacing and layout around it come from each call site and are not. For an important placement, look at one in-context screenshot.

## 5. Review

The reviewer gets the spec as well. For rollout changes it also checks:

- that every listed call site was converted, and nothing was missed or left half done,
- that the component file and the baseline screenshot are untouched by Qwen. Any change by Qwen to either is a blocking finding.
