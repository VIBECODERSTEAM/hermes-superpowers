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
3. **Check Escalation & Execution Log:**
   - Inspect card comments (`kanban_show`) for `[superpowers/review-escalation:rev-<id>]` and `calling-mom` advisor / pre-flight comments.
   - Run `hermes superpowers log --sync` or inspect `<project>/.superpowers/logs/execution-log.md` and the protected `[execution-log]` blocked card.
   - Verify `calling_mom.mom` (or `superpowers.mom` override) is configured for Mom takeover (`hermes superpowers setup`).
4. **Report Root Cause First:** Present concrete evidence (command outputs, card events, config keys) before recommending changes.
