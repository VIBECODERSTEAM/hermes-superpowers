---
name: diagnosing-superpowers
description: Use when auditing card execution, comparing base vs reviewer/Mom tokens and timing, checking expected Superpowers behavior, or inspecting errors.log (accepts card number/range like 22 or 1-15, short task ID like 640728, or final)
---

# Diagnosing Superpowers on Hermes

Run read-only workflow, token, timing, and error-log diagnostics for one card (`22`), a card range (`1-15`), a short/full task ID (`640728`, `t_640728de` — works even without `[Task N/` in the title), `final` (`[Final Review]`), a comma-separated list (`1,5,640728`), or all executed cards on the active board.

## Workflow (Read-Only First)

1. **Run the Deterministic Diagnostics Report:**
   - Extract the optional card selector from the user's request (`22`, `1-15`, `640728`, `final`, or omit for all executed cards).
   - Execute **one** read-only command via `terminal`:
     ```bash
     hermes superpowers diagnose <cards-if-provided>
     ```
   - When diagnosing profile or plugin setup issues, also run `hermes superpowers status` and `hermes superpowers doctor`.

2. **Compare Actual Results Against Expected Behavior:**
   - **Independent Reviewer Isolation (`self_review_isolation`):** Confirm `0` worker self-review runs (only the configured `reviewer` profile should review or return `changes_requested`).
   - **Reviewer Model Isolation (`reviewer_model_isolation` & `stray_model_override`):** Confirm every reviewer run executed on the reviewer's own configured model, no `review`/`done` card retains a worker `model_override`, and no reviewer runs were reclaimed due to a leftover worker `model_override`.
   - **Model & Token Balance:** Compare Base Worker vs Reviewer vs Mom Takeover (`IN`, `OUT`, `CACHE` hit rate, run counts, and minutes per card). Flag unexpected Mom spikes or rising reviewer input tokens.
   - **Per-Run Tool & Verify Telemetry (`=== Card State & History ===`):** Inspect inline metrics on each run (`batch=batched/turns`, `rf=read_file`, `sf=search_files`, `insp=shell_inspect`, `test=unit_tests`, `ver=executed(xCrossCard,Nblk)`, `ec=execute_code`), `ver_cmds:` sub-lines (exact deduplicated verify commands executed, excluding guard-blocked attempts), and `reason=` on `reclaimed` runs.
   - **Verify Gate Efficiency (`calling_mom_verify_gate`):** When `calling-mom` verify delegation is active, note any runs that still executed a redundant full `verify:` command right before handoff.
   - **DeepSeek Off-Peak Policy (`deepseek_offpeak`):** When enabled, confirm DeepSeek worker runs started outside Mon–Fri `01:00–04:00` and `06:00–10:00 UTC`.
   - **Iteration Budgets & Protected Cards (`iteration_timeouts`, `protected_cards`):** Confirm `0` `timed_out` runs and confirm `[brainstorming]`, `[planning]`, `[execution-log]`, and `[Decision]` cards remain unassigned.

3. **Audit `errors.log` (Separate Signal From Noise):**
   - Treat `tdd_terminal_exit` (RED-phase test failures), `patch_retry`, `write_guard`, `verify_poll` (`verify running:` chunks), `review_redirect` (`This card is marked for review`), `execute_code_blocked`, `execute_code_probe`, `read_file_not_found`, and `basic_plugin_scope` as **expected/benign**.
   - Investigate **actionable** items (`lsp_timeout`, `stream_drop`, `plugin_error`, `error_or_traceback`, `other_warning`) with targeted read-only inspection (e.g. matching timestamps in `agent.log` or the specific `task_runs` / session row).

4. **Report Evidence First:**
   - Present the concise summary table, every `[FAIL]` or `[WARN]` finding with exact card/run/log evidence, and minimal prioritized next steps.
   - Keep diagnostics strictly read-only until the user approves any code, config, or Kanban change.
