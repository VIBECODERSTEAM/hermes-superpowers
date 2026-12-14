from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_PATHS = (
    ".claude-plugin",
    ".antigravity-plugin",
    ".codex-plugin",
    ".cursor-plugin",
    ".devin-plugin",
    ".kimi-plugin",
    ".muse-plugin",
    ".opencode",
    ".pi",
    "hooks",
    "gemini-extension.json",
    "GEMINI.md",
    "package.json",
    "index.js",
)


def test_plugin_yaml_declares_hermes_v2_manifest():
    text = (ROOT / "plugin.yaml").read_text(encoding="utf-8")
    assert "name: superpowers" in text
    assert "manifest_version: 2" in text
    assert 'requires_hermes: ">=0.22.5"' in text
    for tool in (
        "superpowers_brainstorm_card",
        "superpowers_publish_plan",
        "superpowers_plan_status",
    ):
        assert f"- {tool}" in text
    for hook in (
        "pre_llm_call",
        "kanban_task_claimed",
        "on_kanban_dispatch_tick",
        "pre_tool_call",
        "transform_tool_result",
    ):
        assert f"- {hook}" in text


def test_no_foreign_harness_artifacts_exist():
    present = [p for p in FORBIDDEN_PATHS if (ROOT / p).exists()]
    assert present == [], f"foreign harness files found: {present}"
