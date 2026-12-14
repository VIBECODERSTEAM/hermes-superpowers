---
name: diagnosing-superpowers
description: Use when a Hermes Superpowers workflow, Kanban plan, Calling Mom escalation, or skill trigger did not behave as expected
---

# Diagnosing Superpowers on Hermes

Systematically diagnose why a Superpowers skill, Brainstorming card, Kanban plan, or Calling Mom escalation misbehaved.

## Diagnostic Checklist

1. **Plugin Health & Configuration:**
   - Run `hermes superpowers doctor` and `hermes superpowers status` via `terminal`.
   - Run `hermes calling-mom doctor` and `hermes calling-mom status` to verify Mom/Olymp routes and reviewer profile health.
2. **Check Protected Cards & Board State:**
   - Run `superpowers_plan_status(plan_slug=...)` or `hermes kanban list --json`.
   - Verify `[brainstorming]` and `[Decision]` cards carry `[human] [local-only]`, `assignee=None`, and `status=blocked (needs_input)`.
3. **Check Escalation & Deduplication State:**
   - Inspect card comments (`kanban_show`) for `[superpowers/mom-advice:rev-<id>]`, `[superpowers/mom-advice-timeout:rev-<id>]`, `[superpowers/review-escalation:rev-<id>]`, and `calling-mom` advice comments.
   - Inspect `<hermes_data>/plugin-data/superpowers/superpowers-state.json` for stuck/expired `pending` records.
   - Verify `plugins.entries.superpowers.llm` grants `allow_model_override: true` for Calling Mom's Mom model (fix with `hermes superpowers setup`).
4. **Report Root Cause First:** Present concrete evidence (command outputs, card events, config keys) before recommending changes.
