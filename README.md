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

- **Zero-Config `/using-superpowers` Integration:** Leaves Hermes's native `/using-superpowers` skill command unshadowed; `pre_llm_call` intercepts it deterministically to create `IDEA.MD` and a protected `[brainstorming] [human] [local-only]` Kanban card (`assignee=None`, `blocked/needs_input`) so workers and `calling-mom` never touch it.
- **Deterministic Kanban Plan Publishing (`superpowers_publish_plan`):**
  - Validates one shared plan git worktree (`dir:<worktree_path>`) and chains all implementation tasks strictly sequentially (`Task 1 -> ... -> Task N`) to prevent git index races. *(Isolated parallel worktrees are deferred in v1 until branch integration before Final Review is added.)*
  - Sets `created_by="user"` and `[review]` + `verify:` lines on every task so `calling-mom` enforces verification and independent `reviewer` sign-off natively.
  - Creates a `[crit] [review]` **Final Whole-Branch Review** card routed to the independent `reviewer` profile, followed by a protected `[Decision] [human] [local-only]` card that pauses for explicit human branch integration (`finishing-a-development-branch`).
- **Non-Intrusive `calling-mom` Extension:**
  - Preserves 100% of `calling-mom`'s native advisory (`same_error`, `loop`, `malformed`, critical file/command checks, pre-flight `HOLD`, `verify:`, `needs_input` answers) and Olymp advisory caps untouched.
  - Extends `calling-mom` strictly for repeated `changes_requested` review rejections on the **same card**, with persistent restart-safe deduplication (`state.py`), configurable `mom_advice_timeout_s`, and a bounded `pre_tool_call` wait-or-timeout gate.
  - Routine human comments/questions never reset escalation counters; only explicit human resume/retry interventions (manual unblock or `/retry` / `[retry]` / `[reset]` / `[you via calling-mom]`) reset counters while preserving 100% of card history.
- **Cache-Friendly Role-Aware Bootstraps:** Static, byte-identical `< 9,000`-char bootstraps for **Chat Controller**, **Kanban Implementer**, and **Kanban Reviewer** (`platform="subagent"` receives `None`).
- **Continuous Mnemosyne & Scoped Advanced Delegation:** Recalls/stores only durable high-signal architectural knowledge in Mnemosyne (never routine task logs); uses `advanced-delegation` exclusively for interactive chat research and spec `builder-check`.
- **Isolated Hermes API Boundary:** Every private Hermes import (`hermes_cli.*`, `agent.*`, `hermes_constants`) lives solely inside `_hermes.py` (enforced by AST tests).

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

# 4. Grant plugins.entries.superpowers.llm access to Calling Mom's Mom model for 1st-review advice
hermes superpowers setup

# 5. Verify installation
hermes superpowers doctor
hermes superpowers status
```

## Optional Configuration (`config.yaml`)

Works out of the box by reading `calling_mom`'s existing Mom and `reviewer` configuration. Optional overrides:

```yaml
superpowers:
  brainstorming_dir: "brainstorming"
  mom_advice_on_first_review_failure: true
  mom_advice_timeout_s: 15.0                  # Configurable timeout; bounded per hook slice; fails open
  mom_advice_max_output_tokens: 500
  worker_review_failures_before_mom: 2
  mom_failures_after_advice_before_human: 2
```

## Contributors

<table>
  <tr>
    <td align="center" width="160">
      <a href="https://github.com/Slav2">
        <img src="https://github.com/Slav2.png?size=96" width="64" height="64" alt="Slav2" /><br />
        <sub><b>Slav2</b></sub>
      </a>
    </td>
    <td align="center" width="160">
      <a href="https://antigravity.google">
        <img src="assets/antigravity-icon.svg" width="64" height="64" alt="Google Antigravity" /><br />
        <sub><b>Antigravity</b></sub>
      </a>
    </td>
  </tr>
</table>

## License

Licensed under the [MIT License](LICENSE). Original upstream project: [obra/superpowers](https://github.com/obra/superpowers).
