# Superpowers for Hermes Agent

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A **Hermes-native** Superpowers engineering workflow plugin built specifically for **Hermes Agent (`>=0.22.5`)**, designed to work seamlessly alongside **Hermes Kanban**, **`calling-mom`**, and **`mnemosyne`**.

Based on the original [obra/superpowers](https://github.com/obra/superpowers) project.

## How It Works

![Superpowers for Hermes — End-to-End Workflow](assets/how-it-works.jpg)

1. **Interactive Chat (`superpowers:using-superpowers` / `/using-superpowers`):** Runs Step 0 preflight (creates `.superpowers/inbox/` for dropping initial briefs, files, or starter `.zip` archives, and checks Git & remote setup), auto-creates a project Kanban board if missing, tracks interactive human stages with protected milestone cards (`[brainstorming]` → `.superpowers/attachments/IDEA.MD`; `[planning]` → `.superpowers/attachments/DESIGN.MD` + `PLAN.MD`), and recalls durable conventions from **Mnemosyne**. When Brainstorming finishes, you can continue Design & Planning in the same window or hand off to a fresh session (optionally on a stronger model) via `superpowers:refresh-session`.
2. **Sequential Kanban Tasks (`superpowers_publish_plan`):** Publishes `Task 1 [review] → Task 2 [review] → … → Task N [review]` on a single shared git worktree (`dir:<worktree>`), plus a live zero-LLM `[execution-log] [human] [local-only]` blocked card linked to `.superpowers/logs/execution-log.md`. On review rejections, everything stays inside the **same card**:
   - **Fail #1 — Worker retries:** The independent reviewer's `file:line` findings return directly to the worker for Attempt 2 (no redundant Mom summary call; `calling-mom`'s mid-run advisor remains available during worker runs).
   - **Fail #2 — Mom takeover:** The card's execution model escalates to Mom (`model_override`) on the same card while preserving prompt-cache prefixes and full history.
   - **Further Mom failures:** Nudges `calling-mom`'s native `second_opinion` / Olymp advisory gate before ever blocking for human input.
   - **Explicit human resume:** Resets retry counters without losing prior history or advice.
3. **Final Whole-Branch Review (`[crit] [review]`):** Runs the full test suite (`verify:`) and hands the whole branch off to the independent `reviewer` profile for sign-off.
4. **Human Decision Gate (`[Decision] [human] [local-only]`):** Pauses cleanly for your explicit choice (`finishing-a-development-branch`): **(1) Merge locally**, **(2) Push & PR**, **(3) Keep branch**, or **(4) Discard**.
5. **Session Refresh & Resume (`superpowers:refresh-session` / `/refresh-session`):** Any time a chat gets long (such as moving from Brainstorming to Planning, or polishing after the initial release), run `/refresh-session` to distill project context into a timestamped `.superpowers/handoffs/HANDOFF-YYYY-MM-DD_HHMMSS.md` + **Mnemosyne** and hard-lock the old window. The next new chat session in that project automatically loads the latest handoff with only stage-appropriate skills (dropping finished skills like `brainstorming`). To manually pick and resume any previous handoff checkpoint at any time, run `superpowers:refresh-session resume` (or `/refresh-session resume`).

## Key Features

- **Chat Brainstorming & Design/Planning with Board Visibility:** Interactive human stages always run in chat while keeping protected milestone cards (`[brainstorming]` → `IDEA.MD`, `[planning]` → `DESIGN.MD` + `PLAN.MD` under `.superpowers/attachments/`) visible on your project's Kanban board — safely ignored by workers and `calling-mom`.
- **Fresh-Session Handoffs (`superpowers:refresh-session`):** Move Brainstorming → Planning into a clean session (even on a stronger model) or refresh a long polishing chat into a timestamped `.superpowers/handoffs/HANDOFF-*.md` + Mnemosyne notes. Hard-locks the old session so you can't drift, auto-loads only the skills needed for the current stage in the new window, and supports `superpowers:refresh-session resume` to pick any saved handoff.
- **Plan-to-Kanban Execution:** Turns approved plans into a sequential chain of task cards on one shared git worktree, so each task builds cleanly on reviewed commits with zero git conflicts.
- **Independent Review on Every Card:** Every task and the final whole-branch review run tests (`verify:`) and pass through an independent `reviewer` profile before moving forward.
- **Smart `calling-mom` Review Escalation:** Keeps all native `calling-mom` mid-run advisor, pre-flight, and Olymp safeguards intact, while adding automatic review-failure recovery on the same card (Fail #1: worker retries from reviewer findings → Fail #2: Mom takeover → native Olymp advisory before asking you).
- **Live Zero-LLM Execution Log:** Automatically tracks every worker run, reviewer verdict, escalation, and model used in `.superpowers/logs/execution-log.md` and surfaces the latest card overview on a protected `[execution-log]` blocked card (`hermes superpowers log`).
- **Human-Controlled Finish:** Pauses cleanly once implementation and final review pass — nothing merges, pushes, or creates a PR without your approval.
- **Fits Your Hermes Stack:** Uses **Mnemosyne** for durable project knowledge and role-aware prompts tailored to Chat, Implementer, and Reviewer sessions.

## Installation & Setup

```bash
# 1. Install plugin from GitHub
hermes plugins install https://github.com/VIBECODERSTEAM/hermes-superpowers

# 2. Run interactive Superpowers setup for one profile at a time:
#    - Without `-p`, lets you pick a single Hermes profile to configure (never modifies other profiles)
#    - Picks review-failure Mom takeover model (or inherits from calling-mom) + thresholds
#    - Prints clear recommendations & commands for your `reviewer` profile and `calling-mom`
hermes superpowers setup
# Or target a specific profile directly:
# hermes -p <your-profile> superpowers setup

# 3. Verify installation
hermes superpowers doctor
hermes superpowers status
```

## Optional Configuration (`config.yaml`)

Works out of the box by inheriting each profile's `calling_mom` Mom and `reviewer` configuration. An optional `superpowers.mom` override applies to **code-review failure takeover only** and never modifies `calling_mom`'s own settings. Run `hermes superpowers setup` interactively (or with flags like `--mom`, `--worker-fails-before-mom`, `--mom-fails-before-human`, `--non-interactive`) or edit `config.yaml` directly:

```yaml
superpowers:
  mom:                                        # Optional review-failure takeover override; omit to inherit calling_mom.mom
    provider: ""
    model: ""
  worker_review_failures_before_mom: 2
  mom_failures_after_advice_before_human: 2
```

## License

Licensed under the [MIT License](LICENSE). Original upstream project: [obra/superpowers](https://github.com/obra/superpowers).
