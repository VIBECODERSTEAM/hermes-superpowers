# Superpowers for Hermes Agent

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A **Hermes-native** Superpowers engineering workflow plugin built specifically for **Hermes Agent (`>=0.22.5`)**, designed to work seamlessly alongside **Hermes Kanban**, **`calling-mom`**, **`mnemosyne`**, and **`advanced-delegation`**.

Based on the original [obra/superpowers](https://github.com/obra/superpowers) project.

## How It Works

![Superpowers for Hermes — End-to-End Workflow](assets/how-it-works.jpg)

1. **Interactive Chat (`/using-superpowers <topic>`):** Creates a protected `[brainstorming] [human] [local-only]` Kanban card linked to `IDEA.MD`, recalls durable conventions from **Mnemosyne**, uses **Advanced Delegation** for codebase recon and spec validation, and marks the Brainstorming card `done` once the Design Spec and Implementation Plan are approved.
2. **Sequential Kanban Tasks (`superpowers_publish_plan`):** Publishes `Task 1 [review] → Task 2 [review] → … → Task N [review]` on a single shared git worktree (`dir:<worktree>`). On review rejections, everything stays inside the **same card**:
   - **1st failed review:** Mom posts second-opinion advice (no execution takeover, no Olymp) and the worker retries.
   - **2nd failed review:** The card's execution model escalates to Mom-grade while preserving prompt-cache prefixes and full history.
   - **Subsequent Mom failures:** Nudges `calling-mom`'s native `second_opinion` / Olymp advisory gate before ever blocking for human input.
   - **Explicit human resume:** Resets retry counters without losing prior history or advice.
3. **Final Whole-Branch Review (`[crit] [review]`):** Runs the full test suite (`verify:`) and hands the whole branch off to the independent `reviewer` profile for sign-off.
4. **Human Decision Gate (`[Decision] [human] [local-only]`):** Pauses cleanly for your explicit choice (`finishing-a-development-branch`): **(1) Merge locally**, **(2) Push & PR**, **(3) Keep branch**, or **(4) Discard**.

## Key Features

- **Chat Brainstorming with Board Visibility:** Run `/using-superpowers <topic>` in regular chat to design interactively while keeping a protected brainstorming card (`IDEA.MD`) visible on your Kanban board — safely ignored by workers and `calling-mom`.
- **Plan-to-Kanban Execution:** Turns approved plans into a sequential chain of task cards on one shared git worktree, so each task builds cleanly on reviewed commits with zero git conflicts.
- **Independent Review on Every Card:** Every task and the final whole-branch review run tests (`verify:`) and pass through an independent `reviewer` profile before moving forward.
- **Smart `calling-mom` Review Escalation:** Keeps all native `calling-mom` and Olymp safeguards intact, while adding automatic review-failure recovery on the same card (Mom advice on failure #1 → Mom takeover on failure #2 → native Olymp advisory before asking you).
- **Human-Controlled Finish:** Pauses cleanly once implementation and final review pass — nothing merges, pushes, or creates a PR without your approval.
- **Fits Your Hermes Stack:** Uses **Mnemosyne** for durable project knowledge, **Advanced Delegation** for fast interactive research, and role-aware prompts tailored to Chat, Implementer, and Reviewer sessions.

## Installation & Setup

```bash
# 1. Install plugin from GitHub
hermes plugins install https://github.com/VIBECODERSTEAM/hermes-superpowers

# 2. Configure Calling Mom (Mom / Olymp models) if not already set
hermes calling-mom setup

# 3. Create the shared independent reviewer profile (used by calling-mom for `[review]` cards)
#    Skip if you already have a `reviewer` profile or pointed `calling_mom.review.reviewer` at an existing strong profile.
hermes profile create reviewer --clone-from <your-profile> --no-alias
hermes -p reviewer config set model.default <strong-model> --force
hermes -p reviewer config set model.provider <provider> --force
# If cloned from a local-model profile, remove inherited local endpoint settings:
#   model.base_url, model.api_key, model.api_mode
# Disable calling-mom on the reviewer profile so it does not supervise itself:
hermes -p reviewer plugins disable calling-mom

# 4. Run interactive Superpowers setup
#    Without `-p`, shows a checkbox menu to pick which Hermes profiles to configure,
#    then lets you pick Mom / Alt Mom provider+model, review thresholds, and grants LLM permissions.
hermes superpowers setup
# Or target a single profile directly (skips the profile checklist):
# hermes -p <your-profile> superpowers setup

# 5. Verify installation
hermes superpowers doctor
hermes superpowers status
```

## Optional Configuration (`config.yaml`)

Works out of the box by inheriting each profile's `calling_mom` Mom, Alt Mom, and `reviewer` configuration. Any `superpowers.mom` / `superpowers.mom_fallback` overrides apply to **code-review failures only** and never modify `calling_mom`'s own settings. Run `hermes superpowers setup` interactively (or with flags like `--profiles`, `--mom`, `--alt-mom`, `--timeout`, `--non-interactive`) or edit `config.yaml` directly:

```yaml
superpowers:
  mom:                                        # Optional review-failures-only override; omit to inherit calling_mom.mom
    provider: ""
    model: ""
  mom_fallback:                               # Optional review-failures-only Alt Mom fallback
    provider: ""
    model: ""
  brainstorming_dir: "brainstorming"
  mom_advice_on_first_review_failure: true
  mom_advice_timeout_s: 120.0                 # Configurable timeout; bounded per hook slice; fails open
  mom_advice_max_output_tokens: 4000          # Includes reasoning tokens; blocks for human if exhausted
  worker_review_failures_before_mom: 2
  mom_failures_after_advice_before_human: 2
```

## License

Licensed under the [MIT License](LICENSE). Original upstream project: [obra/superpowers](https://github.com/obra/superpowers).
