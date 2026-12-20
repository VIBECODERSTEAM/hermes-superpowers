# Superpowers for Hermes Agent

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A **Hermes-native** Superpowers engineering workflow plugin built for **Hermes Agent (`>=0.22.5`)**. It runs standalone on Hermes Kanban or pairs with **[`calling-mom`](https://github.com/SlyBase/calling-mom)** to add review-failure escalation, model isolation, verify guards, and zero-LLM diagnostics on top of `calling-mom`'s safety gates.

## How It Works

### Interactive Chat Stages (First 3 Steps)

Just like classic Superpowers, the first three stages **always happen interactively with you in chat** — tracked on your project's Kanban board via protected milestone cards that workers and `calling-mom` ignore:

1. **Brainstorming (`superpowers:using-superpowers` / `superpowers:brainstorming`):** Runs Step 0 preflight (creates `.superpowers/inbox/` for briefs or starter files and checks Git setup), creates/reuses a project Kanban board, and keeps `.superpowers/attachments/IDEA.MD` updated on a protected `[brainstorming] [human] [local-only]` card.
2. **Design & Planning (`superpowers:writing-plans`):** Marking brainstorming `done` opens a protected `[planning] [human] [local-only]` card linked to `.superpowers/attachments/DESIGN.MD` and `PLAN.MD`. You review and approve the architecture and sequential task plan right in chat.
3. **Fresh-Session Handoffs (`superpowers:refresh-session`):** Any time a chat gets long (for example moving from Brainstorming to Planning on a stronger model), run `/refresh-session` to save a timestamped `.superpowers/handoffs/HANDOFF-*.md` snapshot, lock the old window, and auto-load only stage-appropriate skills in the next chat session.

### Autonomous Kanban Execution & Finish

Once the plan is approved, `superpowers_publish_plan` creates one shared git worktree and publishes strictly sequential `[review]` task cards (`Task 1 → Task 2 → … → Task N`), plus a live zero-LLM `[execution-log] [human] [local-only]` card linked to `.superpowers/logs/execution-log.md`:

- **Task cards:** Run autonomously using the workflow shown below.
- **Final Whole-Branch Review (`[crit] [review]`):** Runs the full verification suite and hands the entire branch to the independent `reviewer` profile for sign-off.
- **Human Decision Gate (`[Decision] [human] [local-only]`):** Pauses once implementation and final review pass — nothing merges, pushes, or opens a PR until you choose (`finishing-a-development-branch`: merge locally, push & PR, keep branch, or discard).

---

## Vanilla Hermes vs `calling-mom` + `hermes-superpowers`

The table below compares **autonomous card execution from Turn 1 onward**:

| Capability (from Turn 1 onward) | Vanilla Hermes + Kanban | `calling-mom` alone | `hermes-superpowers` alone | Together |
| --- | :---: | :---: | :---: | :---: |
| Built-in `review` lane & `claim_review_task` dispatch | Yes | Yes | Yes | Yes |
| Pre-flight command safety (`[pre-flight] HOLD`) | No | Yes | No *(priv-esc only)* | **`calling-mom`** |
| Mid-run advisor comments & `second_opinion` / Olymp | No | Yes | No | **`calling-mom`** |
| Authoritative `verify:` gate on `kanban_complete` (180s polling) | No | Yes | No *(worker runs `verify:`)* | **`calling-mom`** |
| Auto-redirect `kanban_complete` → `reviewer` on `[review]` cards | No | Yes | No *(worker calls `kanban_request_review`)* | **`calling-mom`** |
| Static cached role prompt (TDD, batched reads, verify rule) | No | No | Yes *(standalone mode)* | **`superpowers`** *(gate-aware)* |
| Cross-card verify target / loop blocker (`on_pre_tool`) | No | No | Yes | **`superpowers`** |
| Same-card verify cap (default `2`/session) | No | No | No *(uncapped standalone)* | **`superpowers`** |
| Auto-assign independent `reviewer` (prevents self-review) | No | No | Yes *(2-layer guard)* | **`superpowers`** |
| Clear/restore worker `model_override` around review | No | No | Yes *(Layer 1 + Layer 2)* | **`superpowers`** |
| Same-card Mom model takeover after N failed reviews | No | No | Yes *(if `superpowers.mom` set)* | **`superpowers`** *(inherits Mom)* |
| DeepSeek peak-UTC deferral between cards | No | No | Yes *(opt-in)* | **`superpowers`** |
| Live `execution-log.md` + `superpowers diagnose` | No | No | Yes | **`superpowers`** |

---

### Without `calling-mom` and `hermes-superpowers` (Vanilla Hermes + Kanban)

![Vanilla Hermes + Kanban (NO calling-mom, NO hermes-superpowers)](assets/vanilla-hermes-kanban.jpg)

Hermes Kanban includes a built-in `review` lane (`kanban_request_review`, `claim_review_task`, `kanban_request_changes`, `kanban_complete`), where any regular Hermes profile can act as a reviewer:

1. **Card Claimed (Turn 1):** The built-in dispatcher claims a `ready` card using the profile's plain prompt and default model — no TDD/batching prompt and no pre-LLM escalation check.
2. **Worker Execution Loop:** Runs with standard tools, approvals, and timeouts — no `[pre-flight] HOLD` on risky commands, no mid-run advisor / `second_opinion` / Olymp, and no verify scope guard or run cap.
3. **Worker Chooses Exit Tool:**
   - `kanban_complete` moves straight to `done` (skipping review and any `verify:` gate).
   - `kanban_request_review(reviewer=...)` moves to the `review` lane — **if `reviewer=` is omitted on a first review, Hermes leaves `assignee` set to the worker itself (self-review)**.
   - `kanban_block` parks the card for a human.
4. **Review Lane (Optional Profile):** The assigned profile claims the card with its plain prompt, with no `verified` stamp to reuse and no `model_override` clearing.
5. **Infinite Same-Worker Loop:** `kanban_request_changes` returns to the exact same worker profile and model indefinitely — no Mom takeover and no automatic pause after repeated review failures.

---

### With `calling-mom` + `hermes-superpowers`

![Card Execution & Escalation: calling-mom + hermes-superpowers](assets/calling-mom-superpowers.jpg)

With both plugins enabled, [`calling-mom`](https://github.com/SlyBase/calling-mom) owns **in-run safety, mid-run advice, and the authoritative `verify:` gate**, while `hermes-superpowers` adds **role prompts, verify guards, reviewer/model isolation, same-card escalation, and diagnostics**:

1. **Card Claimed (Turn 1):** `superpowers` runs a zero-token pre-LLM check (escalating to Mom if the review-failure threshold is met, redirecting misassigned `review` cards, and clearing leftover worker `model_override`s before `reviewer` runs) and injects the static, cache-friendly role prompt.
2. **Worker Execution Loop:**
   - `superpowers` blocks cross-card targets and shell loops unconditionally and caps same-card `verify:` runs at `max_worker_verify_runs` (default `2`/session) when `calling-mom`'s verify gate is active — leaving unit runners (`pytest`, `npm test`), `--help`, and file reads (`grep`/`sed`/`cat`) untouched.
   - `calling-mom` applies `[pre-flight] HOLD` on risky commands (blocking only that command while the worker continues) and provides mid-run advisor / `second_opinion` / Olymp support on demand.
3. **Complete & Verify Gate:** On `kanban_complete`, `calling-mom` executes the card's `verify:` command once (polling in `180s` chunks). Failures return directly to the worker; passes stamp `verified` on clean `HEAD` and redirect `[review]` cards to `reviewer`. `superpowers` recognizes that redirect, logs `worker_finished [OK -> review]`, clears any worker `model_override`, and ensures `assignee` points to `reviewer`.
4. **Independent Reviewer:** Runs on its own configured model (never blocked by the worker verify cap), reuses `calling-mom`'s clean `HEAD` `verified` stamp, and audits the full card diff and compatibility. On approval, the card moves to `done` (optionally deferring the next DeepSeek card during weekday peak UTC).
5. **Same-Card Review Escalation Loop:**
   - **Failures below `N`:** Reviewer `file:line` findings return straight to the base worker (no redundant Mom summary call).
   - **Failure `N` (default `2`):** `superpowers` pins Mom's `model_override` on the same card (inherited from `calling_mom.mom` unless overridden in `superpowers.mom`) and performs a zero-token reclaim so Mom runs on the next tick.
   - **Mom failures `>= M` (default `2`):** Waits for `calling-mom`'s native `second_opinion` / Olymp advisory when configured, then blocks the card (`needs_input`) for human guidance. Human `unblock` or `/retry` resets failure counters while preserving history.

#### Running Either Plugin Alone
- **`calling-mom` alone:** Keeps `[pre-flight] HOLD`, mid-run advisor / Olymp, authoritative `verify:` gate, and automatic `[review]` handoff — without role prompts, verify guards/caps, model isolation, or Mom takeover after repeated review failures.
- **`hermes-superpowers` alone (standalone):** Auto-detects that `calling-mom` is absent/disabled (`calling_mom_verify_gate: auto`), switches to the standalone prompt so workers run `verify:` directly (cross-card guard stays active, same-card `verify:` is uncapped), and keeps reviewer assignment guards, model isolation, optional `superpowers.mom` takeover, execution logging, and diagnostics working cleanly.

---

## Key Features

- **Interactive Chat First:** Brainstorming, design/planning, and final branch decisions stay in chat with protected milestone cards on your Kanban board — safely ignored by workers and `calling-mom`.
- **Fresh-Session Handoffs (`superpowers:refresh-session`):** Distill long chats into timestamped `.superpowers/handoffs/HANDOFF-*.md` snapshots, lock the old window, and resume any saved checkpoint on demand.
- **Sequential Single-Worktree Execution:** Turns approved plans into sequential `[review]` cards on one shared git worktree, ending in `[Final Review]` and a human `[Decision]` gate.
- **Independent Review & Model Isolation:** Two-layer guards prevent worker self-review and keep the `reviewer` profile strictly on its own configured model.
- **Smart `calling-mom` Integration:** Preserves native `calling-mom` pre-flight, advisor, `verify:`, and Olymp safeguards while adding verify guards/caps and same-card Mom escalation.
- **Zero-LLM Execution Log & Diagnostics:** Tracks runs, handoffs, escalations, and token spend in `.superpowers/logs/execution-log.md` and surfaces health/telemetry via `hermes superpowers diagnose`.
- **Optional DeepSeek Off-Peak Deferral:** Opt-in scheduling between cards to pause DeepSeek worker dispatches during Mon–Fri peak UTC hours.
- **No External Memory Coupling:** Zero dependency on external memory plugins.

## Installation & Setup

```bash
# 1. Install plugin from GitHub
hermes plugins install https://github.com/VIBECODERSTEAM/hermes-superpowers

# 2. Run interactive setup for one profile at a time
hermes superpowers setup
# Or target a specific profile directly:
# hermes -p <your-profile> superpowers setup

# 3. Verify installation
hermes superpowers doctor
hermes superpowers status
```

## Optional Configuration (`config.yaml`)

Works out of the box by inheriting each profile's `calling_mom` Mom and `reviewer` configuration. Configure via `hermes superpowers setup` or edit `config.yaml` directly:

```yaml
superpowers:
  mom:                                        # Optional review-failure takeover override; omit to inherit calling_mom.mom
    provider: ""
    model: ""
  worker_review_failures_before_mom: 2
  mom_failures_after_advice_before_human: 2
  calling_mom_verify_gate: auto               # auto | on | off
  max_worker_verify_runs: 2                   # Same-card cap when gate is active (0 = unlimited)
  deepseek_offpeak_only: false
```

## License

Licensed under the [MIT License](LICENSE). Original upstream project: [obra/superpowers](https://github.com/obra/superpowers).
