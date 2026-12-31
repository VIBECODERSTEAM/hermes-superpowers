---
name: diagnosing-superpowers
description: Use when auditing card execution, comparing base vs reviewer/Mom tokens and timing, checking expected Superpowers behavior, or inspecting errors.log (accepts card number/range like 22 or 1-15, short task ID like 640728, or final)
---

# Diagnosing Superpowers on Hermes

Run read-only workflow, token, timing, and error-log diagnostics for one card (`22`), a range (`1-15`), a short or full task ID (`640728`, `t_640728de`), `final` (`[Final Review]`), a comma-separated list (`1,5,640728`), or all executed cards on the active board.

## Workflow (Read-Only First)

1. **Run the Deterministic Diagnostics Report:**
   - Extract the optional card selector from the user request (`22`, `1-15`, `640728`, `final`, or omit for all executed cards).
   - Run one read-only command via `terminal`:
     ```bash
     hermes superpowers diagnose <cards-if-provided>
     ```
   - For profile or plugin setup issues, also run `hermes superpowers status` and `hermes superpowers doctor`.

2. **Compare Actual Results Against Expected Behavior:**
   - **Independent Reviewer Isolation (`self_review_isolation`):** Confirm `0` worker self-review runs (only the configured `reviewer` profile reviews or returns `changes_requested`).
   - **Reviewer Model Isolation (`reviewer_model_isolation`, `stray_model_override`):** Confirm every reviewer run executed on the reviewer's own model, zero `review`/`done` cards retain a worker `model_override`, and zero reviewer runs were reclaimed due to a leftover worker override.
   - **Model & Token Balance:** Compare Base Worker, Reviewer, and Mom Takeover (`IN`, `OUT`, `CACHE` hit rate, run counts, minutes per card); flag unexpected Mom spikes or rising reviewer input tokens.
   - **Per-Run Tool & Verify Telemetry (`=== Card State & History ===`):** Check inline run metrics (`batch=batched/turns`, `rf=read_file`, `sf=search_files`, `insp=shell_inspect`, `test=unit_tests`, `ver=executed(xCrossCard,Nblk)`, `ec=execute_code`), deduplicated `ver_cmds:` lines, and `reason=` on `reclaimed` runs.
   - **Verify Gate Efficiency (`calling_mom_verify_gate`):** When `calling-mom` verify delegation is active, flag runs that executed a redundant full `verify:` command right before handoff.
   - **DeepSeek Off-Peak Policy (`deepseek_offpeak`):** When enabled, confirm DeepSeek worker runs started outside Mon-Fri `01:00-04:00` and `06:00-10:00 UTC`.
   - **Iteration Budgets & Protected Cards (`iteration_timeouts`, `protected_cards`):** Confirm `0` `timed_out` runs and confirm `[brainstorming]`, `[ohmygame-design]`, `[planning]`, `[execution-log]`, and `[Decision]` cards remain unassigned.

3. **Audit `errors.log` (Separate Signal from Noise):**
   - Classify `tdd_terminal_exit` (RED-phase test failures), `patch_retry`, `write_guard`, `verify_poll`, `review_redirect`, `execute_code_blocked`, `execute_code_probe`, `read_file_not_found`, and `basic_plugin_scope` as **expected/benign**.
   - Investigate **actionable** classes (`lsp_timeout`, `stream_drop`, `plugin_error`, `error_or_traceback`, `other_warning`) via targeted read-only lookup (matching timestamps in `agent.log` or the specific `task_runs`/session row).

4. **Report Evidence First:**
   - Present the summary table, every `[FAIL]` or `[WARN]` finding with exact card/run/log evidence, and prioritized next steps.
   - Keep diagnostics strictly read-only until the user approves any code, config, or Kanban change.
