---
name: ohmygame-design
description: Use when an approved Superpowers project enters the interactive OhMyGame graphical design stage after IDEA.MD is ready, or when resuming, rolling back, or migrating an ohmygame-design session.
---

# OhMyGame Design (Hermes → Browser)

Run the OhMyGame UI design session inside the unified Hermes project directory. Use `IDEA.MD` as input. Use `DESIGN_UI.MD` as output. Keep one protected `[ohmygame-design] [human] [local-only]` card per board.

Announce: "I'm using superpowers:ohmygame-design to prepare and review the graphical design."

## Rules

- Prefix CLI commands with `OMG_NO_BROWSER=1` on headless servers. Add `--json` to parse output.
- Repeat array flags (`--files a --files b`, `--images a.png --images b.png`).
- Run `omg chat *`, `omg device *`, `omg provider list`, `omg plugin enable`, `omg plugin star`, and `omg plugin program` in the console (`agents: false`). Run `omg chat <cmd> --help` before first use (`omg chat *` is experimental).
- Ask the user to run API key and OAuth commands manually in Windows `cmd` over SSH. Print exact commands for the user to copy.
- Exit codes: `0` done · `5` running (`omg job wait <id>` or watch in browser) · `6` unknown (`omg jobs --running --json` first) · `7` preview only (show preview, ask approval, rerun with `--yes`).
- If `omg` is absent, ask the user to install OhMyGame from https://www.ohmygame.ai/docs in their host terminal, then verify with `omg --version`.
- Use the built-in `OhMyGame` agent (connected Providers) by default. Read configured defaults from `superpowers.ohmygame` (`cli_path`, `shell_path`, `lan_address`, `browser_port`, `providers`, `defaults.image/video/3d/audio`, optional `defaults.language`, `plugins`, `plugin_programs`). When `defaults.language` is unset, list enabled Language models from connected Providers and let the user pick one in the chat session.

## Step 0A: Workspace init

1. Resolve the Hermes project root (`ohmygame_project_dir`), Kanban board, and completed brainstorming card.
2. Find or create the protected `[ohmygame-design] [human] [local-only]` card with `superpowers_brainstorm_card` (`stage="ohmygame-design"`, `assignee=None`, `initial_status="blocked"`, `block_kind="needs_input"`, parent = completed brainstorming card).
3. Find `.superpowers/attachments/IDEA.MD`. If it is absent, ask the user for its path.
4. Find or create `.superpowers/attachments/DESIGN_UI.MD` and link it to the card.
5. Check `.superpowers/backups/` for saved rollback points.
6. Load pending `superpowers_session_handoff` data to restore `ohmygame_project_name`, `canvas_board_id`, `chat_id`, `connected_plugins`, `old_project_dir`, `last_prompt`, `last_attachments`, `last_plan_mode`, `browser_url`, and approval status.

## Step 0B: OhMyGame, plugins, browser access, and models

### 1. Project & Git

Run OhMyGame inside the Hermes project root so project files stay in one Git repo:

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

### 2. Engine plugins (optional)

When using Godot, Unity, Unreal Engine, Cocos Creator, Blender, Aseprite, or Tiled:

```bash
omg plugin list --json
omg plugin list --all --json
omg plugin add <name>                                      # Preview (exit 7); get approval first
omg plugin add <name> --yes                                # Install after approval
omg plugin enable <name> --json                            # Enable if disabled (localOnly)
cd "<ohmygame_project_dir>" && omg plugin star <name> --json
omg plugin program <name> --json                           # Check binary path; pass `<program> <path>` to override
```

### 3. Browser access (trusted LAN)

```bash
# Run `omg stop` once first if OMG_LAN_ADDRESS changes from the detected interface.
OMG_LAN_ADDRESS=<hermes-ip> omg device pair --json         # 5-min /pair#<code> URL (trusted LAN, HTTP)
omg device list --json
```

- Project URL: `http://<hermes-ip>:<port>/p/<url-encoded-ohmygame_project_name>` (add `?chat=<chat-id>` once created).
- Use the browser for design chat, Canvas, Assets, and Preview. Run management commands through Hermes on the server.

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

If **chat** or **image** needs setup, offer:
1. **Set up models:** print these exact commands for the user to run in Windows `cmd` (Windows 10/11), then wait for confirmation and run the checks again:
   ```cmd
   ssh <user>@<hermes-ip>
   omg provider list
   omg provider key <provider> "<API_KEY>"
   ```
   For OAuth or agent sign-in instead of an API key, print the matching command (`omg account login`, `claude`, `codex login`, `agy acp --login`, or `opencode auth login`).
2. **Skip OhMyGame design stage** → Main Menu **E**.

Show the summary (paths, browser URL, plugins, chat agent/model, media readiness, saved backups). Ask confirmation before showing the Main Menu.

## Backup helper

Run before replacing state (Option B, C rollback, D) and during Step 2 **B**:

```bash
cd "<ohmygame_project_dir>"
TS="$(date +%Y%m%d-%H%M%S)"
mkdir -p .superpowers/backups
cp .superpowers/attachments/DESIGN_UI.MD ".superpowers/backups/DESIGN_UI-$TS.MD"
omg export ".superpowers/backups/omg-backup-$TS.zip" --chats --json
```

## Step 1: Main Menu (A–E)

Show applicable options:

- **A)** Generate new UI from `IDEA.MD`
- **B)** Regenerate using `IDEA.MD` and previous prompt *(when `last_prompt` exists)*
- **C)** Load existing design or roll back to a saved state *(when OhMyGame work or backups exist)*
- **D)** Migrate and reproduce existing frontend from a separate old project directory
- **E)** Skip OhMyGame designer stage

### Option A: Generate new UI from `IDEA.MD`

1. Read `.superpowers/attachments/IDEA.MD`.
2. Draft the initial OhMyGame prompt (style, scenes, Canvas layout, variants, `@<plugin>` if connected).
3. Show the prompt for editing with `agent`, `model`, optional `effort`, `mode` (`accept-edits` recommended; explain `auto` if chosen), `--files` attachments, and `--plan` toggle (Claude Code / Codex).
4. After confirmation, create the board and send the seeded chat:
   ```bash
   cd "<ohmygame_project_dir>"
   omg canvas boards --add "<project-slug> UI v1" --json
   omg chat start --agent <agent> --model <model> --mode <mode> --json
   omg chat send "<confirmed-prompt>" --chat <chat-id> --board <canvas-board-id> \
     --document .superpowers/attachments/IDEA.MD --files .superpowers/attachments/IDEA.MD \
     [--files <extra-file> ...] [--images <extra-image> ...] [--effort <level>] [--plan] --wait 0 --json
   ```
5. Save `canvas_board_id`, `chat_id`, plugins, model settings, attachments, and prompt in `DESIGN_UI.MD` and the card (`superpowers_brainstorm_card(action="update", ...)`). Go to **Step 2**.

### Option B: Regenerate using `IDEA.MD` and previous prompt

1. Check `omg jobs --running --json`. Wait (`omg job wait <id>`) or ask to cancel (`omg job cancel <id>`).
2. Show `last_prompt`, attachments, `plan`, `agent`, `model`, and `mode` for optional edits.
3. Run **Backup helper**.
4. Create the new board first, archive the old chat, and seed the fresh chat:
   ```bash
   omg canvas boards --add "<project-slug> UI v<N>" --json
   omg chat archive --chat <old-chat-id> --json
   omg chat start --agent <agent> --model <model> --mode <mode> --json
   omg chat send "<prompt>" --chat <new-chat-id> --board <new-canvas-board-id> \
     --document .superpowers/attachments/IDEA.MD --files .superpowers/attachments/IDEA.MD \
     [--files <extra-file> ...] [--images <extra-image> ...] [--effort <level>] [--plan] --wait 0 --json
   ```
5. After confirming backup and new board exist, remove the old board (`omg canvas boards --board <old-canvas-board-id> --remove --json`) or keep it if requested.
6. Update `DESIGN_UI.MD` and the card (`superpowers_brainstorm_card(action="update", ...)`). Go to **Step 2** and tell the user to **refresh the browser tab**.

### Option C: Load existing design or roll back

Offer:
1. **Continue latest state:** run `omg canvas read --json`, `omg chat list --json`, `omg project assets --json`, `omg jobs --running --json`. Select the active `canvas_board_id`/`chat_id` and go to **Step 2**.
2. **Roll back to a saved state:**
   - List `.superpowers/backups/DESIGN_UI-*.MD` and `omg-backup-*.zip` by timestamp. Ask the user to pick one and confirm.
   - Check `omg jobs --running --json` (wait or cancel active jobs).
   - Run **Backup helper** to save the current state first.
   - Unpack the selected `omg-backup-*.zip` to a temporary folder, restore `ohmygame.json`, `.ohmygame/canvas/`, `.ohmygame/media/`, `.ohmygame/assets.json`, `.ohmygame/chats/`, and saved asset files into `ohmygame_project_dir`, keeping `.git/` and `.superpowers/` intact.
   - Copy the matching `DESIGN_UI-<TS>.MD` back to `.superpowers/attachments/DESIGN_UI.MD`.
   - Re-read `omg canvas read --json` and `omg chat list --json`, update the card, go to **Step 2**, and tell the user to **refresh the browser tab**.

### Option D: Migrate existing frontend from a separate directory

1. Ask the user for the path to the separate old project directory (`old_project_dir`). If it matches `ohmygame_project_dir`, ask for a separate path first so the old project stays unchanged during design.
2. Read `old_project_dir` as reference only (routes/screens, layout, CSS/tokens, engine UI scenes, assets). Optionally capture a screenshot if runnable (`omg preview --json`, then `omg browser open "<preview-url>" --snapshot none --screenshot --max-width 1280 --save-as .tmp/existing-ui.jpg`).
3. Draft a reproduction prompt (include `@<plugin>` if connected). Show prompt, proposed `--files` / `--images` from `old_project_dir`, `agent`/`model`/`mode`, and `--plan` for user editing and confirmation.
4. Run **Backup helper** if `DESIGN_UI.MD` exists. Create a board (`omg canvas boards --add "<project-slug> Migrated UI" --json`), start a chat (`omg chat start`), and send the prompt with `IDEA.MD` and selected reference files/screenshots (`omg chat send --wait 0 --json`).
5. Save `old_project_dir` and recreated draft `DESIGN_UI.MD`, update the card (`superpowers_brainstorm_card(action="update", ...)`), and go to **Step 2**.

### Option E: Skip OhMyGame designer stage

Record `Design Status: skipped` in `DESIGN_UI.MD`, call `superpowers_brainstorm_card(action="skip", task_id=..., skip_reason=...)`, ask whether to revoke LAN pairing (`omg device remove <name-or-id>`), and advance to `superpowers:writing-plans` on the `[planning]` card.

## Step 2: Browser Handoff Menu (A–C)

Show link: `http://<hermes-ip>:<port>/p/<url-encoded-ohmygame_project_name>?chat=<chat-id>`

*(After **Option B** or **Option C rollback**, tell the user to refresh the browser tab. If `--plan` is active, note they can approve the plan in the browser chat.)*

Ask the user to work in the OhMyGame browser, then show:

- **A)** Return to prompt editing *(back to Step 1 with saved state; report active jobs)*
- **B)** Save temporary state
- **C)** Finish design, finalize `DESIGN_UI.MD`, and continue to design/planning stages

### B: Save temporary state

1. Read `omg jobs --running --json`, `omg canvas read --board <canvas-board-id> --json`, `omg project assets --json`, and `omg chat show --chat <chat-id> --json`.
2. Run **Backup helper** to create a rollback point.
3. Update `DESIGN_UI.MD` (`in_progress` / `pending`), update the card (`superpowers_brainstorm_card(action="update", ...)`), and save `superpowers_session_handoff(action="create", stage="ohmygame-design", status="in_progress", ...)` with `active_card_id`, `canvas_board_id`, `chat_id`, paths, `old_project_dir`, prompt/attachments, `last_plan_mode`, model settings, `browser_url`, `paired_devices`, backups, and open questions.

### C: Finish design and finalize `DESIGN_UI.MD`

1. Check `omg jobs --running --json`. Wait (`omg job wait <id>`) or ask to cancel (`omg job cancel <id>`).
2. Read `omg canvas read --board <canvas-board-id> --json`, `omg project assets --json`, and `omg chat show --chat <chat-id> --json`.
3. **If started from Option D (migration):** ask the user to choose:
   - **1) Transfer and adapt existing codebase:** copy source, config, and asset files from `old_project_dir` into `ohmygame_project_dir` (exclude `.git/`, `node_modules/`, build caches, and `.env*`; review file conflicts before replacing). Record `migration_mode: transfer_and_adapt` and list files to adapt to the approved UI in `DESIGN_UI.MD`.
   - **2) Generate new codebase:** keep the approved OhMyGame project and `DESIGN_UI.MD` as the clean starting point. Record `migration_mode: new_codebase`.
   - Record `old_project_dir` as **retired** (`old_project_retired: true`) and keep it unchanged as an archive.
4. Write finalized `DESIGN_UI.MD` and ask for final confirmation (`design_status="awaiting_approval"`).
5. After confirmation: mark `DESIGN_UI.MD` approved (version, date), ensure `.gitignore` matches Step 0B, complete the protected card via `superpowers_brainstorm_card(action="complete", task_id=..., ...)` (spawning/reusing `[planning]`), ask whether to revoke LAN pairing (`omg device remove <name-or-id>`), and pass `IDEA.MD` and approved `DESIGN_UI.MD` (plus migration status) to `superpowers:writing-plans`.

## `DESIGN_UI.MD` Sections

1. Header (`Project`, `ohmygame_project_dir`, `ohmygame_project_name`, `canvas_board_id`, `chat_id`, `connected_plugins`, `agent/model/mode`, `Design Status`, `Approval Status`, `Design Version`)
2. Global Visual Style
3. Scene Inventory & Scene Designs (layout, UI elements, states, variants, assets, node IDs, notes)
4. Shared Components & Responsive Layouts
5. Media Assets & OhMyGame Canvas References
6. Migration & Backups / Prompt History (`old_project_dir`, `migration_mode`, `old_project_retired`, backup files)
7. Open Visual Questions & Final Approval
