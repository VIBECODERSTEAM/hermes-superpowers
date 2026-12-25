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
        "superpowers_session_handoff",
    ):
        assert f"- {tool}" in text
    for hook in (
        "pre_llm_call",
        "kanban_task_claimed",
        "on_kanban_dispatch_tick",
        "pre_tool_call",
        "post_tool_call",
        "transform_tool_result",
    ):
        assert f"- {hook}" in text


def test_no_foreign_harness_artifacts_exist():
    present = [p for p in FORBIDDEN_PATHS if (ROOT / p).exists()]
    assert present == [], f"foreign harness files found: {present}"

    for path in list(ROOT.glob("*.py")) + [ROOT / "README.md", ROOT / "plugin.yaml"] + list((ROOT / "skills").rglob("*.md")):
        text = path.read_text(encoding="utf-8").lower()
        assert "advanced-delegation" not in text and "advanced delegation" not in text, (
            f"Unexpected advanced-delegation reference in {path.relative_to(ROOT)}"
        )


def test_every_skill_has_valid_frontmatter_and_no_foreign_or_obsolete_refs():
    skills_dir = ROOT / "skills"
    assert skills_dir.is_dir(), "skills/ directory missing"
    skill_dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir())
    names = {p.name for p in skill_dirs}
    expected = {
        "using-superpowers",
        "brainstorming",
        "ohmygame-design",
        "writing-plans",
        "kanban-driven-development",
        "executing-plans",
        "test-driven-development",
        "systematic-debugging",
        "verification-before-completion",
        "requesting-code-review",
        "receiving-code-review",
        "using-git-worktrees",
        "finishing-a-development-branch",
        "dispatching-parallel-agents",
        "writing-skills",
        "diagnosing-superpowers",
        "refresh-session",
    }
    assert expected <= names, f"missing skills: {expected - names}"
    assert "subagent-driven-development" not in names

    forbidden_tokens = (
        ".claude-plugin",
        ".antigravity-plugin",
        ".codex-plugin",
        ".cursor-plugin",
        ".devin-plugin",
        ".kimi-plugin",
        ".muse-plugin",
        ".opencode",
        "claude-code-tools.md",
        "antigravity-tools.md",
        "codex-tools.md",
        "pi-tools.md",
        "muse-tools.md",
        "subagent-driven-development",
    )
    for sdir in skill_dirs:
        skill_md = sdir / "SKILL.md"
        assert skill_md.is_file(), f"missing SKILL.md in {sdir}"
        for md in sdir.rglob("*.md"):
            text = md.read_text(encoding="utf-8")
            if md == skill_md:
                assert text.startswith("---\n") and "\ndescription:" in text, f"bad frontmatter in {md}"
            for tok in forbidden_tokens:
                assert tok not in text, f"{md} contains forbidden reference {tok!r}"


def test_real_skills_tree_builds_bootstraps_under_hermes_spill_limit():
    import bootstrap

    bootstraps = bootstrap.build_role_bootstraps(str(ROOT / "skills"))
    for role, text in bootstraps.items():
        assert len(text) < bootstrap.MAX_BOOTSTRAP_CHARS, f"{role} bootstrap too large ({len(text)} chars)"
    bs_skill = (ROOT / "skills" / "brainstorming" / "SKILL.md").read_text(encoding="utf-8")
    assert "Workspace & Git Repository Preflight" in bs_skill
    assert "Initialization Check-In Gate" in bs_skill
    assert "git remote -v" in bs_skill
    assert ".superpowers/inbox" in bs_skill
    assert ".zip" in bs_skill.lower()
    assert (ROOT / "README.md").is_file()
