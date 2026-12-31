---
name: refresh-session
description: Distill project knowledge into a timestamped .superpowers/handoffs/HANDOFF-*.md file, lock the current chat session, and resume cleanly in a fresh window with stage-appropriate skills
---

# Refresh Session (Distilled Fresh-Session Handoff)

Use this skill when:
1. Moving from Brainstorming to Design/Planning in a fresh session (for example to clear context or switch models).
2. Refreshing a long interactive session (such as polishing or maintenance) with distilled state and only stage-relevant skills instead of auto-compaction.
3. Resuming a saved handoff via `superpowers:refresh-session resume` or `/refresh-session resume`.

## Mode A: Create a Fresh-Session Handoff (Default)

### Step 1: Identify Current Stage and Status

Collect:
- `stage`: `brainstorming`, `ohmygame-design`, `planning`, `polishing`, `finishing`, or `maintenance`.
- `status`: `in_progress`, `awaiting_approval`, `approved`, `skipped`, or `finished`.
- `board` and `active_card_id` (when a Kanban board or milestone card is active).
- `key_files`: exact paths to `.superpowers/attachments/IDEA.MD`, `DESIGN_UI.MD`, `DESIGN.MD`, `PLAN.MD`, actively edited files, and any project files linked in `IDEA.MD` (for example structured schemas, catalogs, asset lists, and content records such as `data/ui_scenes.json`, `data/schemas/*.json`, and `data/content/*.json`).
- **When `stage == "ohmygame-design"`:** Include all active OhMyGame metadata fields in `superpowers_session_handoff(action="create", ...)` so the handoff and `[ohmygame-design]` card stay synchronized:
  - Workspace & board: `ohmygame_project_dir`, `ohmygame_project_name`, `canvas_board_id` (distinct from Kanban `board`).
  - Chat & models: `chat_id`, `chat_agent`, `chat_model`, `chat_effort`, `chat_mode`, `connected_plugins`, `media_provider_status` (readiness only; omit secrets).
  - Prompt & backups: `last_prompt`, `last_attachments`, `last_plan_mode`, `latest_backup`, `backup_history`, `approval_status`.
  - Migration & browser: `old_project_dir`, `migration_mode`, `old_project_retired`, `browser_url`, `browser_access_method`, `paired_devices`.

### Step 2: Write `HANDOFF-YYYY-MM-DD_HHMMSS.md`

Call `superpowers_session_handoff(action="create", ...)` with high-signal markdown in `content` (disk handoff files have no 10 KB limit; the next session reads the full file via `read_file`):
1. **Project & Goal Snapshot** — purpose, current milestone, active branch, and `HEAD` commit.
2. **Verified Decisions & Constraints** — settled user decisions and architectural rules.
3. **Completed Work** — implemented, tested, and verified items with file paths and test commands.
4. **Active State & Open Items** — remaining issues or planning questions in priority order.
5. **Key Attachments & Files** — `.superpowers/attachments/IDEA.MD`, `DESIGN_UI.MD`, `DESIGN.MD`, `PLAN.MD`, and key source/test paths.
6. **Exact First Step for the Next Session** — the immediate action to execute after loading the handoff and stage skills.

The tool automatically:
- Writes `<project>/.superpowers/handoffs/HANDOFF-YYYY-MM-DD_HHMMSS.md` and links it (plus stage attachments and `key_files`) onto the active milestone card.
- Selects stage-specific `skills_to_load` (for `ohmygame-design`: `in_progress`/`awaiting_approval` loads `superpowers:ohmygame-design`; `approved`/`skipped`/`finished` loads `superpowers:writing-plans`).
- Marks the handoff pending for auto-load on Turn 1 of the next fresh chat session in the project.
- Hard-locks the current `session_id` (immediately or on return via `post_tool_call` when `session_lock` is `locking_on_return`).

### Step 3: Closing Confirmation

Stop calling tools immediately after `superpowers_session_handoff(action="create", ...)`. Reply concisely with:
- The saved handoff filename (`HANDOFF-YYYY-MM-DD_HHMMSS.md`).
- The `skills_to_load` list for the next session.
- A clear closure note: **This session is closed — open a new chat session to continue** (switching models first if desired). Treat `session_lock` values `locked` and `locking_on_return` as closed without warning that the session is unlocked.

## Mode B: Explicit Resume (`superpowers:refresh-session resume`)

When the user invokes `superpowers:refresh-session resume` or `/refresh-session resume`:
1. When no filename is specified, call `superpowers_session_handoff(action="list")`, list timestamped handoffs newest-first (`date/time`, `stage`, `status`, `summary`), and ask which one to load.
2. Call `superpowers_session_handoff(action="load", handoff=...)` for the chosen or specified file.
3. Load each returned entry in `skills_to_load` via `skill_view(...)` (for `ohmygame-design`, restore `active_card_id`, `canvas_board_id`, `chat_id`, and returned OhMyGame metadata) and execute the handoff's **Exact First Step**.
