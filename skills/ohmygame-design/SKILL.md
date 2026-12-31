---
name: ohmygame-design
description: Use when an approved Superpowers project enters the interactive OhMyGame graphical design stage after IDEA.MD is ready, or when resuming, rolling back, or migrating an ohmygame-design session.
---

# OhMyGame Design (Hermes -> Browser)

Run the OhMyGame UI design stage inside the unified Hermes project directory. Use `IDEA.MD` as input and `DESIGN_UI.MD` as output. Maintain one protected `[ohmygame-design] [human] [local-only]` card per board.

**Announce at start:** `"Using superpowers:ohmygame-design to prepare and review the graphical design."`

## Rules

- Prefix CLI commands with `OMG_NO_BROWSER=1` on headless servers and pass `--json` for structured output.
- Repeat array flags explicitly (`--files a --files b`, `--images a.png --images b.png`).
- Run `omg chat *`, `omg device *`, `omg provider list`, `omg plugin enable`, `omg plugin star`, and `omg plugin program` in the console (`agents: false`). Run `omg chat <cmd> --help` before first use (`omg chat *` is experimental).
- Print exact API key and OAuth commands for the user to run manually in Windows `cmd` over SSH.
- Handle exit codes deterministically: `0` done · `5` running (`omg job wait <id>` or watch in browser) · `6` unknown (`omg jobs --running --json` first) · `7` preview only (show preview, obtain approval, rerun with `--yes`).
- When `omg` is missing, instruct the user to install OhMyGame from https://www.ohmygame.ai/docs in their host terminal, then verify with `omg --version`.
- Use the built-in `OhMyGame` agent (connected Providers) by default. Read defaults from `superpowers.ohmygame` (`cli_path`, `shell_path`, `lan_address`, `providers`, `defaults.image/video/3d/audio`, optional `defaults.language`, `plugins`, `plugin_programs`). When providers are unset, ask the user to run `hermes superpowers setup` to configure providers, gateways, enabled models, and save API keys and OAuth tokens per provider. When `defaults.language` is unset, list enabled Language models from connected Providers and let the user choose one in chat.

## Step 0A: Workspace Init

1. Resolve the Hermes project root (`ohmygame_project_dir`), Kanban board, and completed brainstorming card.
2. Find or create the protected `[ohmygame-design] [human] [local-only]` card via `superpowers_brainstorm_card` (`stage="ohmygame-design"`, `assignee=None`, `initial_status="blocked"`, `block_kind="needs_input"`, parent = completed brainstorming card).
3. Locate `.superpowers/attachments/IDEA.MD` (ask the user for its path if missing).
4. Locate or create `.superpowers/attachments/DESIGN_UI.MD` and link it to the card.
5. Check `.superpowers/backups/` for saved rollback points.
6. Load pending `superpowers_session_handoff` data to restore `ohmygame_project_name`, `canvas_board_id`, `chat_id`, `connected_plugins`, `old_project_dir`, `last_prompt`, `last_attachments`, `last_plan_mode`, `browser_url`, and approval status.

## Step 0B: OhMyGame, Plugins, Browser Access, and Models

### 1. Project & Git

Run OhMyGame inside `ohmygame_project_dir` so all assets stay in one Git repository:

```bash
command -v omg || ls -la "$HOME/.local/bin/omg"
OMG_NO_BROWSER=1 omg status --json
cd "<ohmygame_project_dir>"
omg init --json
omg project list --json                                    # Save `name` as ohmygame_project_name
omg project design .superpowers/attachments/IDEA.MD --json
omg canvas read --json
omg chat list --json
omg project assets --json
```

Ensure `.gitignore` contains:

```gitignore
.ohmygame/*
!.ohmygame/canvas/
!.ohmygame/media/
!.ohmygame/assets.json
.tmp/
node_modules/
dist/
.DS_Store
.env
.env.*
!.env.example
```

### 2. Engine Plugins (Optional)

For Godot, Unity, Unreal Engine, Cocos Creator, Blender, Aseprite, or Tiled:

```bash
omg plugin list --json
omg plugin list --all --json
omg plugin add <name>                                      # Preview (exit 7); obtain approval first
omg plugin add <name> --yes                                # Install after approval
omg plugin enable <name> --json                            # Enable if disabled (localOnly)
cd "<ohmygame_project_dir>" && omg plugin star <name> --json
omg plugin program <name> --json                           # Check binary path; pass `<program> <path>` to override
```

### 3. Browser Access (Trusted LAN)

```bash
# Run `omg stop` once first when OMG_LAN_ADDRESS changes from the detected interface.
OMG_LAN_ADDRESS=<hermes-ip> omg device pair --json         # 5-min /pair#<code> URL (trusted LAN, HTTP)
omg device list --json
```

- Project URL: `http://<hermes-ip>:35847/p/<url-encoded-ohmygame_project_name>` (append `?chat=<chat-id>` after chat creation).
- Use the browser for design chat, Canvas, Assets, and Preview; run management commands through Hermes on the server.

### 4. Models

```bash
# Required: OhMyGame chat + image
omg chat agents --json
omg chat models --agent <agent> --json
omg provider list --json
omg models image --json
# Optional: video, 3d, audio, account
omg models video --json
omg models 3d --json
omg models audio --json
omg account status --json
```

When **chat** or **image** requires setup, offer:
1. **Set up OhMyGame providers and models:** Ask the user to run `hermes superpowers setup` (OhMyGame setup block) to configure providers, gateways, enabled models, and save API keys and OAuth tokens per provider, then wait for confirmation and rerun the checks.
2. **Skip OhMyGame design stage** -> Main Menu **E**.

Present a summary (paths, browser URL, plugins, chat agent/model, media readiness, saved backups) and obtain confirmation before showing the Main Menu.

## Backup Helper

Run before replacing state (Options B, C rollback, D) and during Step 2 **B**:

```bash
cd "<ohmygame_project_dir>"
TS="$(date +%Y%m%d-%H%M%S)"
mkdir -p .superpowers/backups
cp .superpowers/attachments/DESIGN_UI.MD ".superpowers/backups/DESIGN_UI-$TS.MD"
omg export ".superpowers/backups/omg-backup-$TS.zip" --chats --json
```

## Step 1: Main Menu (A-E)

Present applicable options:
- **A)** Generate new UI from `IDEA.MD`
- **B)** Regenerate using `IDEA.MD` and previous prompt *(when `last_prompt` exists)*
- **C)** Load existing design or roll back to a saved state *(when OhMyGame work or backups exist)*
- **D)** Migrate and reproduce existing frontend from a separate old project directory
- **E)** Skip OhMyGame designer stage

### Option A: Generate New UI from `IDEA.MD`

1. Read `.superpowers/attachments/IDEA.MD`. Collect any extra files or images linked in `IDEA.MD` and include them as `--files <extra-file>` or `--images <extra-image>` attachments.
2. Draft the initial OhMyGame prompt (style, scenes, Canvas layout, variants, `@<plugin>` when connected).
3. Present the prompt for editing along with `agent`, `model`, optional `effort`, `mode` (`accept-edits` recommended; explain `auto` if chosen), `--files` attachments, and `--plan` toggle (Claude Code / Codex).
4. After confirmation, create the board and send the seeded chat:
   ```bash
   cd "<ohmygame_project_dir>"
   omg canvas boards --add "<project-slug> UI v1" --json
   omg chat start --agent <agent> --model <model> --mode <mode> --json
   omg chat send "<confirmed-prompt>" --chat <chat-id> --board <canvas-board-id> \
     --document .superpowers/attachments/IDEA.MD --files .superpowers/attachments/IDEA.MD \
     [--files <extra-file> ...] [--images <extra-image> ...] [--effort <level>] [--plan] --wait 0 --json
   ```
5. Record `canvas_board_id`, `chat_id`, plugins, model settings, attachments, and prompt in `DESIGN_UI.MD` and the card (`superpowers_brainstorm_card(action="update", ...)`), then proceed to **Step 2**.

### Option B: Regenerate Using `IDEA.MD` and Previous Prompt

1. Check `omg jobs --running --json`; wait (`omg job wait <id>`) or ask to cancel (`omg job cancel <id>`).
2. Present `last_prompt`, attachments, `plan`, `agent`, `model`, and `mode` for optional edits.
3. Run **Backup Helper**.
4. Create the new board first, archive the old chat, and seed the fresh chat:
   ```bash
   omg canvas boards --add "<project-slug> UI v<N>" --json
   omg chat archive --chat <old-chat-id> --json
   omg chat start --agent <agent> --model <model> --mode <mode> --json
   omg chat send "<prompt>" --chat <new-chat-id> --board <new-canvas-board-id> \
     --document .superpowers/attachments/IDEA.MD --files .superpowers/attachments/IDEA.MD \
     [--files <extra-file> ...] [--images <extra-image> ...] [--effort <level>] [--plan] --wait 0 --json
   ```
5. After confirming the backup and new board exist, remove the old board (`omg canvas boards --board <old-canvas-board-id> --remove --json`) unless the user asks to keep it.
6. Update `DESIGN_UI.MD` and the card (`superpowers_brainstorm_card(action="update", ...)`), proceed to **Step 2**, and instruct the user to **refresh the browser tab**.

### Option C: Load Existing Design or Roll Back

Offer:
1. **Continue latest state:** Run `omg canvas read --json`, `omg chat list --json`, `omg project assets --json`, and `omg jobs --running --json`. Select the active `canvas_board_id`/`chat_id` and proceed to **Step 2**.
2. **Roll back to a saved state:**
   - List `.superpowers/backups/DESIGN_UI-*.MD` and `omg-backup-*.zip` by timestamp and ask the user to select and confirm one.
   - Check `omg jobs --running --json` (wait or cancel active jobs) and run **Backup Helper** to snapshot current state first.
   - Extract the selected `omg-backup-*.zip` to a temporary folder and restore `ohmygame.json`, `.ohmygame/canvas/`, `.ohmygame/media/`, `.ohmygame/assets.json`, `.ohmygame/chats/`, and saved assets into `ohmygame_project_dir`, keeping `.git/` and `.superpowers/` untouched.
   - Copy the matching `DESIGN_UI-<TS>.MD` back to `.superpowers/attachments/DESIGN_UI.MD`.
   - Rerun `omg canvas read --json` and `omg chat list --json`, update the card, proceed to **Step 2**, and instruct the user to **refresh the browser tab**.

### Option D: Migrate Existing Frontend from a Separate Directory

1. Ask the user for the separate old project path (`old_project_dir`). Require a path distinct from `ohmygame_project_dir` so the old project stays unmodified during design.
2. Read `old_project_dir` read-only (routes/screens, layout, CSS/tokens, engine UI scenes, assets). Optionally capture a screenshot when runnable (`omg preview --json`, then `omg browser open "<preview-url>" --snapshot none --screenshot --max-width 1280 --save-as .tmp/existing-ui.jpg`).
3. Draft a reproduction prompt (including `@<plugin>` when connected) and present prompt, `--files`/`--images`, `agent`/`model`/`mode`, and `--plan` for confirmation.
4. Run **Backup Helper** if `DESIGN_UI.MD` exists. Create a board (`omg canvas boards --add "<project-slug> Migrated UI" --json`), start a chat (`omg chat start`), and send the prompt with `IDEA.MD` and selected reference files/screenshots (`omg chat send --wait 0 --json`).
5. Save `old_project_dir` and draft `DESIGN_UI.MD`, update the card (`superpowers_brainstorm_card(action="update", ...)`), and proceed to **Step 2**.

### Option E: Skip OhMyGame Designer Stage

Record `Design Status: skipped` in `DESIGN_UI.MD`, call `superpowers_brainstorm_card(action="skip", task_id=..., skip_reason=...)`, ask whether to revoke LAN pairing (`omg device remove <name-or-id>`), and advance to `superpowers:writing-plans` on the `[planning]` card.

## Step 2: Browser Handoff Menu (A-C)

Provide link: `http://<hermes-ip>:35847/p/<url-encoded-ohmygame_project_name>?chat=<chat-id>`

*(After **Option B** or **Option C rollback**, remind the user to refresh the browser tab. When `--plan` is active, note that the plan can be approved inside the browser chat.)*

Invite the user to work in the OhMyGame browser, then present:
- **A)** Return to prompt editing *(return to Step 1 with saved state; report active jobs)*
- **B)** Save temporary state
- **C)** Finish design, finalize `DESIGN_UI.MD`, and continue to planning

### B: Save Temporary State

1. Run `omg jobs --running --json`, `omg canvas read --board <canvas-board-id> --json`, `omg project assets --json`, and `omg chat show --chat <chat-id> --json`.
2. Run **Backup Helper** to create a rollback point.
3. Update `DESIGN_UI.MD` (`in_progress` / `pending`), update the card (`superpowers_brainstorm_card(action="update", ...)`), and call `superpowers_session_handoff(action="create", stage="ohmygame-design", status="in_progress", ...)` with all active OhMyGame metadata and open questions.

### C: Finish Design and Finalize `DESIGN_UI.MD`

1. Check `omg jobs --running --json`; wait (`omg job wait <id>`) or ask to cancel (`omg job cancel <id>`).
2. Run `omg canvas read --board <canvas-board-id> --json`, `omg project assets --json`, and `omg chat show --chat <chat-id> --json`.
3. **When started from Option D (migration):** Ask the user to select:
   - **1) Transfer and adapt existing codebase:** Copy source, config, and asset files from `old_project_dir` into `ohmygame_project_dir` (excluding `.git/`, `node_modules/`, build caches, and `.env*`; review file conflicts before replacing). Record `migration_mode: transfer_and_adapt` and list files to adapt in `DESIGN_UI.MD`.
   - **2) Generate new codebase:** Keep the approved OhMyGame project and `DESIGN_UI.MD` as the clean starting point. Record `migration_mode: new_codebase`.
   - Mark `old_project_dir` retired (`old_project_retired: true`) and keep it untouched as an archive.
4. Write finalized `DESIGN_UI.MD` and request final confirmation (`design_status="awaiting_approval"`).
5. After confirmation: mark `DESIGN_UI.MD` approved (version and date), verify `.gitignore` matches Step 0B, complete the card via `superpowers_brainstorm_card(action="complete", task_id=..., ...)` (opening/reusing `[planning]`), ask whether to revoke LAN pairing (`omg device remove <name-or-id>`), and hand off `IDEA.MD`, approved `DESIGN_UI.MD`, and migration metadata to `superpowers:writing-plans`.

## `DESIGN_UI.MD` Sections

1. Header (`Project`, `ohmygame_project_dir`, `ohmygame_project_name`, `canvas_board_id`, `chat_id`, `connected_plugins`, `agent/model/mode`, `Design Status`, `Approval Status`, `Design Version`)
2. Global Visual Style
3. Scene Inventory & Scene Designs (layout, UI elements, states, variants, assets, node IDs, notes)
4. Shared Components & Responsive Layouts
5. Media Assets & OhMyGame Canvas References
6. Migration & Backups / Prompt History (`old_project_dir`, `migration_mode`, `old_project_retired`, backup files)
7. Open Visual Questions & Final Approval
