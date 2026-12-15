# Superpowers for Hermes Agent

A pure, **Hermes-native** Superpowers engineering workflow plugin built specifically for **Hermes Agent (`>=0.22.5`)**, designed to work seamlessly alongside **Hermes Kanban**, **`calling-mom`**, **`mnemosyne`**, and **`advanced-delegation`**.

All non-Hermes harness adapters (Claude Code, Antigravity, Cursor, Codex, OpenCode, Pi, Gemini, Devin, Kimi, Muse) have been removed.

## How It Works

```text
Interactive Hermes Chat (/using-superpowers <topic>)
  ├── Auto-creates protected [brainstorming] [human] [local-only] card + IDEA.MD
  ├── Interactive Q&A + Mnemosyne recall + Advanced Delegation recon & builder-check
  ├── Approves Design Spec & Implementation Plan -> marks Brainstorming card DONE
  └── superpowers_publish_plan (1 shared git worktree, strictly sequential)
        │
        ▼
  Task 1 [review] ─► Task 2 [review] ─► ... ─► Task N [review]
        │                                             │
        │  Per-card review-failure ladder (same card) │
        │  • 1st fail: Mom-only advice (no Olymp,     │
        │    wait-or-timeout gate, restart-safe)      │
        │  • 2nd fail: Card upgraded to Mom-grade     │
        │  • Mom fail: Native calling-mom             │
        │    second_opinion / Olymp advisory first    │
        │  • Explicit human resume resets counters    │
        ▼                                             ▼
  Final Whole-Branch Review [crit] [review] (independent reviewer profile)
        │
        ▼
  [Decision] [human] [local-only] (blocked: needs_input — pauses for human choice)
  1) Merge locally  2) Push & PR  3) Keep branch  4) Discard
```

## Key Features

- **Zero-Config `/using-superpowers` Integration:** Leaves Hermes's native `/using-superpowers` skill command unshadowed; `pre_llm_call` intercepts it deterministically to create `IDEA.MD` and a protected `[brainstorming] [human] [local-only]` Kanban card (`assignee=None`, `blocked/needs_input`) so workers and `calling-mom` never touch it.
- **Deterministic Kanban Plan Publishing (`superpowers_publish_plan`):**
  - Validates one shared plan git worktree (`dir:<worktree_path>`) and chains all implementation tasks strictly sequentially (`Task 1 -> ... -> Task N`) to prevent git index races. *(Isolated parallel worktrees are explicitly deferred in v1 until branch integration before Final Review is added.)*
  - Sets `created_by="user"` and `[review]` + `verify:` lines on every task so `calling-mom` enforces verification and independent `reviewer` sign-off natively.
  - Creates a `[crit] [review]` **Final Whole-Branch Review** card routed to the independent `reviewer` profile, followed by a protected `[Decision] [human] [local-only]` card that pauses for explicit human branch integration (`finishing-a-development-branch`).
- **Non-Intrusive `calling-mom` Extension:**
  - Preserves 100% of `calling-mom`'s native advisory (`same_error`, `loop`, `malformed`, critical file/command checks, pre-flight `HOLD`, `verify:`, `needs_input` answers) and Olymp advisory caps untouched.
  - Extends `calling-mom` strictly for repeated `changes_requested` review rejections on the **same card**:
    1. **1st failed review:** Mom-only second opinion (`ctx.llm` directly to Mom, zero Olymp escalation) with persistent restart-safe deduplication (`state.py`), configurable `mom_advice_timeout_s`, and a `pre_tool_call` wait gate so Attempt 2 waits until Mom's advice lands or timeout expires (failing open cleanly).
    2. **2nd failed review:** Pins the card's `model_override` / `provider_override` to Mom without overwriting any existing override and preserving static prompt-cache prefixes.
    3. **Mom failures:** Nudges Mom to use `calling-mom`'s native `second_opinion` (preserving Olymp's `_GATE`) before ever parking for human input.
    4. **Explicit Human Resume Reset:** Routine human comments/questions never reset escalation counters; only explicit human resume/retry interventions (manual unblock or `/retry` / `[retry]` / `[reset]` / `[you via calling-mom]`) reset counters while preserving 100% of card history.
- **Cache-Friendly Role-Aware Bootstraps:** Static, byte-identical `< 9,000`-char bootstraps for **Chat Controller**, **Kanban Implementer**, and **Kanban Reviewer** (`platform="subagent"` receives `None`).
- **Continuous Mnemosyne & Scoped Advanced Delegation:** Recalls/stores only durable high-signal architectural knowledge in Mnemosyne (never routine task logs); uses `advanced-delegation` exclusively for interactive chat research and spec `builder-check`.
- **Isolated Hermes API Boundary:** Every private Hermes import (`hermes_cli.*`, `agent.*`) lives solely inside `_hermes.py` (enforced by AST tests).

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

## Running Tests

Zero third-party runtime dependencies (Python 3.10+ stdlib only). Run the test suite with `pytest`:

```bash
pytest -v
```
