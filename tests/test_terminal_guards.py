"""Tests for deterministic pre_tool_call guards against sudo and dangling chat background processes."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_pre_tool_blocks_sudo_and_privilege_escalation_in_chat_and_workers(fake_hermes_env, monkeypatch):
    import escalation

    blocked_cmds = [
        "sudo apt-get install -y postgresql",
        "echo hi && sudo systemctl start postgresql",
        "ls; SUDO=1 sudo -n whoami",
        "$(sudo cat /etc/shadow)",
        "pkexec apt update",
        "doas service postgresql start",
        "su - root -c 'id'",
    ]

    for task_env in ("", "t_0001"):
        if task_env:
            monkeypatch.setenv("HERMES_KANBAN_TASK", task_env)
        else:
            monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
        for cmd in blocked_cmds:
            res = escalation.on_pre_tool(
                None,
                tool_name="terminal",
                args={"command": cmd},
                session_id="sess-guard",
            )
            assert isinstance(res, dict), f"Expected block for {cmd!r} (task={task_env!r})"
            assert res.get("action") == "block"
            assert "sudo" in res.get("message", "").lower() or "privilege" in res.get("message", "").lower()


def test_pre_tool_allows_benign_mentions_of_sudo_in_quotes_or_arguments(fake_hermes_env, monkeypatch):
    import escalation

    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    safe_cmds = [
        'git commit -m "never use sudo in workers"',
        "grep -rn sudo src/",
        "echo 'do not run sudo'",
        "pytest -q tests/test_sudo_policy.py",
    ]
    for cmd in safe_cmds:
        res = escalation.on_pre_tool(
            None,
            tool_name="terminal",
            args={"command": cmd},
            session_id="sess-safe",
        )
        assert res is None, f"Unexpectedly blocked safe command {cmd!r}: {res}"


def test_pre_tool_blocks_background_terminal_processes_in_interactive_chat(fake_hermes_env, monkeypatch):
    import escalation

    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    res = escalation.on_pre_tool(
        None,
        tool_name="terminal",
        args={"command": "python -c 'import time; time.sleep(999)'", "background": True},
        session_id="sess-chat",
    )
    assert isinstance(res, dict)
    assert res.get("action") == "block"
    assert "background" in res.get("message", "").lower()

    # Foreground terminal command in chat is allowed
    ok = escalation.on_pre_tool(
        None,
        tool_name="terminal",
        args={"command": "pytest -q", "background": False},
        session_id="sess-chat",
    )
    assert ok is None


def test_bootstraps_document_no_privilege_escalation_and_clean_foreground_commands():
    import bootstrap

    bs = bootstrap.build_role_bootstraps(str(ROOT / "skills"))
    for role, text in bs.items():
        assert len(text) < bootstrap.MAX_BOOTSTRAP_CHARS
        assert "privilege escalation" in text.lower(), f"{role} bootstrap missing privilege-escalation guidance"
    assert "background" in bs["chat"].lower()
