---
name: refresh-session
description: Distill project knowledge into a timestamped .superpowers/handoffs/HANDOFF-*.md file, lock the current chat session, and resume cleanly in a fresh window with stage-appropriate skills
---

# Refresh Session (Distilled Fresh-Session Handoff)

Use this skill when:
1. You want to **move from Brainstorming to Design & Planning in a fresh session** (for example, to clear brainstorming context and switch to a stronger model for planning), OR
2. You have been chatting for a long time (e.g., **polishing / post-processing** a project) and want to restart cleanly with distilled project state and **only the skills needed for the current stage** instead of relying on lossy auto-compaction, OR
3. The user explicitly invokes `superpowers:refresh-session resume` (or `/refresh-session resume`) to pick and load a previous timestamped handoff file.

## Mode A: Create a Fresh-Session Handoff (Default)

### Step 1: Identify Current Stage & Status
Determine:
- `stage`: one of `brainstorming`, `ohmygame-design`, `planning`, `polishing`, `finishing`, or `maintenance`.
- `status`: `in_progress`, `awaiting_approval`, `approved`, `skipped`, or `finished`.
- `board` and `active_card_id` (if a Kanban project board / milestone card is active).
- `key_files`: exact absolute or project-relative paths to `.superpowers/attachments/IDEA.MD`, `DESIGN_UI.MD`, `DESIGN.MD`, `PLAN.MD`, and any actively edited files.
- **When `stage == "ohmygame-design"`:** pass all active OhMyGame metadata fields to `superpowers_session_handoff(action="create", ...)` so they are preserved on both the handoff and the `[ohmygame-design]` card: `ohmygame_project_dir`, `ohmygame_project_name`, `canvas_board_id` (distinct from Kanban `board`), `chat_id`, `chat_agent`, `chat_model`, `chat_effort`, `chat_mode`, `connected_plugins`, `last_prompt`, `last_attachments`, `last_plan_mode`, `latest_backup`, `backup_history`, `old_project_dir`, `migration_mode`, `old_project_retired`, `browser_url`, `browser_access_method`, `paired_devices`, `media_provider_status` (readiness only, never secrets), and `approval_status`.

### Step 2: Distill Complete Working State into `HANDOFF-YYYY-MM-DD_HHMMSS.md`
Call `superpowers_session_handoff(action="create", ...)` with thorough, high-signal markdown in `content` (handoff files on disk have **no** 10 KB limit; the next session reads the file in full via `read_file`):
1. **Project & Goal Snapshot** — what the project does, current milestone, and active branch/HEAD commit.
2. **Verified Decisions & Constraints** — non-negotiable user decisions and architectural rules so the next session never re-asks settled questions.
3. **Completed Work** — what is already built, tested, and verified (with exact file paths and test commands).
4. **Active State & Open Items** — current issues, polish items, or next planning questions, in priority order.
5. **Key Attachments & Files** — `.superpowers/attachments/IDEA.MD`, `DESIGN.MD`, `PLAN.MD`, and relevant source/test files.
6. **Exact First Step for the Next Session** — the immediate concrete action to take after reading the handoff and loading stage skills.

The tool automatically:
- Saves `<project>/.superpowers/handoffs/HANDOFF-YYYY-MM-DD_HHMMSS.md` and links it (along with any extra stage files such as `AUDIT.md` in `.superpowers/attachments/` or `key_files`) directly onto the active Kanban milestone card,
- Selects only the active stage's `skills_to_load` (for `ohmygame-design`: `in_progress`/`awaiting_approval` loads `superpowers:ohmygame-design`; `approved`/`skipped`/`finished` loads `superpowers:writing-plans`; new sessions start clean with no prior skills loaded),
- Marks the handoff pending for auto-load on turn 1 of the next fresh chat session in this project, and
- **Hard-locks the current `session_id`** (immediately or via the `post_tool_call` hook when `session_lock` is `locking_on_return`) so any accidental follow-up message in this window is blocked before inference with a reminder to open a new session.

### Step 3: Brief Closing Confirmation
Do **not** call any more tools after `superpowers_session_handoff(action="create", ...)`. Reply concisely with:
- The saved handoff filename (`HANDOFF-YYYY-MM-DD_HHMMSS.md`),
- Which active stage skill(s) (`skills_to_load`) the next session will load,
- A clear note: **This session is now closed — start a new chat session to continue** (and switch models first if desired). Do not warn that the session is unlocked when `session_lock` is `locked` or `locking_on_return`.

---

## Mode B: Explicit Resume (`superpowers:refresh-session resume`)

When the user runs `superpowers:refresh-session resume` or `/refresh-session resume`:
1. If they did not specify a filename, call `superpowers_session_handoff(action="list")` and display the available timestamped handoff files (newest first, with date/time, `stage`, `status`, and `summary`) and ask which one to load.
2. Once chosen (or if they passed a filename directly), call `superpowers_session_handoff(action="load", handoff=...)`.
3. Load the returned `skills_to_load` via `skill_view(...)` (for `ohmygame-design`, restore `active_card_id`, `canvas_board_id`, `chat_id`, and all returned OhMyGame metadata) and continue from the handoff's **Exact First Step**.
