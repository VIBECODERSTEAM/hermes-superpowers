# Hermes Agent Tool Mapping

| Action | Hermes Tool |
|---|---|
| Read / create / edit a file | `read_file` / `write_file` / `patch` |
| Run a shell command | `terminal` |
| Search files / web | `search_files` / `web_search` / `web_extract` |
| Invoke a skill | `skill_view("superpowers:<skill-name>")` |
| Interactive subagent (chat only) | `delegate_task(goal=..., context=...)` |
| Protected milestone card (`[brainstorming]` / `[ohmygame-design]` / `[planning]`) | `superpowers_brainstorm_card(action="start"\|"update"\|"complete"\|"skip", ...)` |
| Publish plan to Kanban | `superpowers_publish_plan(...)` |
| Check Kanban plan status | `superpowers_plan_status(plan_slug=...)` |
| Distilled fresh-session handoff / resume | `superpowers_session_handoff(action="create"\|"list"\|"load", ...)` |
| Kanban worker board actions | `kanban_show`, `kanban_comment`, `kanban_complete`, `kanban_request_changes`, `kanban_block` |
| Calling Mom architectural advice | `second_opinion(question=..., context=...)` |
