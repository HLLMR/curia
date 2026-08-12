"""Runner pure logic — frontmatter strip, prompt assembly, argv, ledger."""

from pathlib import Path

from curia import ledger, runner
from curia.board import Task
from curia.config import Config
from curia.pipeline import role_for_stage


def _cfg(tmp_path: Path) -> Config:
    return Config(
        repo_root=tmp_path,
        board_dir=tmp_path / "board",
        agents_dir=tmp_path / ".claude" / "agents",
        state_dir=tmp_path / ".curia",
        worktree_base=tmp_path / ".curia" / "worktrees",
        ledger_path=tmp_path / ".curia" / "ledger.json",
        mcp_config=tmp_path / ".mcp.json",
        soul_path=tmp_path / "SOUL.md",
        base_branch="main",
        budget_per_tick_usd=2.0,
        budget_per_day_usd=5.0,
        exec_timeout_s=900,
    )


def _task(stage="build"):
    return Task(id="TASK-0001", title="Small thing", status="in-progress", stage=stage,
                role=role_for_stage(stage), created="2026-07-27", body="# Ask\n\nDo the small thing.")


def test_strip_frontmatter_removes_yaml_block():
    text = "---\nname: builder\ndescription: x\n---\nBODY LINE 1\nBODY LINE 2\n"
    assert runner.strip_frontmatter(text) == "BODY LINE 1\nBODY LINE 2"


def test_strip_frontmatter_passthrough_when_no_block():
    assert runner.strip_frontmatter("just a body\n") == "just a body"


def test_build_system_prompt_joins_soul_and_role():
    sp = runner.build_system_prompt("SOUL TEXT", "ROLE TEXT")
    assert "SOUL TEXT" in sp and "ROLE TEXT" in sp
    assert sp.index("SOUL TEXT") < sp.index("ROLE TEXT")


def test_build_system_prompt_handles_empty_soul():
    assert runner.build_system_prompt("", "ROLE TEXT") == "ROLE TEXT"


def test_build_user_prompt_mentions_stage_role_checkpoint():
    up = runner.build_user_prompt(_task("review"), "review")
    assert "review" in up
    assert "reviewer" in up
    # The checkpoint is now substrate-agnostic: it points at the repo's own
    # decision record, not at an MCP server that lived on the platform host.
    assert "decision record" in up
    assert "DECISIONS.md" in up
    assert "Do the small thing." in up


# --- review-verdict enforcement (ADR-046 F4b) ----------------------------
def test_review_verdict_constants():
    assert runner.REVIEW_VERDICT_CONFIRMED == "REVIEW-VERDICT: CONFIRMED"
    assert runner.REVIEW_VERDICT_REFUTED == "REVIEW-VERDICT: REFUTED"
    assert runner.REVIEW_VERDICT_UNVERIFIED == "REVIEW-VERDICT: UNVERIFIED"


def test_build_user_prompt_review_requires_enforced_verdict():
    up = runner.build_user_prompt(_task("review"), "review")
    assert runner.REVIEW_VERDICT_CONFIRMED in up
    assert "advances only on CONFIRMED" in up
    assert "fail" in up.lower() and "closed" in up.lower()


def test_build_user_prompt_deploy_still_has_its_verdict():
    up = runner.build_user_prompt(_task("deploy"), "deploy")
    assert runner.DEPLOY_VERDICT_SAFE in up
    assert "REVIEW-VERDICT" not in up  # deploy uses the deploy verdict, not review's


# --- spec buildability / WBS gate + timeout handling ----------------------
def test_spec_verdict_constants():
    assert runner.SPEC_VERDICT_BUILDABLE == "SPEC-VERDICT: BUILDABLE"
    assert runner.SPEC_VERDICT_SPLIT == "SPEC-VERDICT: SPLIT"


def test_build_user_prompt_spec_requires_buildability_verdict():
    up = runner.build_user_prompt(_task("spec"), "spec")
    assert runner.SPEC_VERDICT_BUILDABLE in up
    assert runner.SPEC_VERDICT_SPLIT in up
    assert "too big" in up.lower()
    assert "sub-task" in up.lower()


def test_execute_timeout_returns_failed_result_not_raise(monkeypatch, tmp_path):
    import subprocess as _sp

    def _raise(*a, **k):
        raise _sp.TimeoutExpired(cmd="claude", timeout=1)

    monkeypatch.setattr(runner.subprocess, "run", _raise)
    res = runner.execute(["claude", "-p", "x"], tmp_path, timeout=1)
    assert res.ok is False
    assert "TIMED OUT" in res.text and "SPLIT" in res.text
    assert res.cost_usd == 0.0


def test_build_claude_argv_shape(tmp_path):
    cfg = _cfg(tmp_path)
    argv = runner.build_claude_argv(cfg, "SYS", "USER", "default")
    assert argv[0] == "claude"
    assert argv[1] == "-p"
    assert argv[2] == "USER"
    assert "--append-system-prompt" in argv
    assert argv[argv.index("--append-system-prompt") + 1] == "SYS"
    # MCP is optional (see tests/test_mcp_is_optional.py). _cfg's tmp_path has
    # no .mcp.json, so the flag must be absent rather than pointing at nothing.
    assert "--mcp-config" not in argv
    assert argv[argv.index("--permission-mode") + 1] == "default"
    assert argv[argv.index("--output-format") + 1] == "json"


def test_build_claude_argv_never_uses_plan_mode(tmp_path):
    # plan mode orphans output to a plan file; the runner must pass whatever
    # per-stage mode it is given verbatim, and no stage maps to `plan`.
    from curia.pipeline import STAGE_PERMISSION
    cfg = _cfg(tmp_path)
    for stage, mode in STAGE_PERMISSION.items():
        assert mode != "plan", f"stage {stage} must not use plan mode"
        argv = runner.build_claude_argv(cfg, "SYS", "USER", mode)
        assert argv[argv.index("--permission-mode") + 1] == mode


def test_worktree_branch_is_per_task():
    assert runner.worktree_branch(_task()) == "foreman/task-0001"


def test_describe_is_dry_run_text(tmp_path):
    cfg = _cfg(tmp_path)
    t = _task("build")
    argv = runner.build_claude_argv(cfg, "SYS", "USER", "bypassPermissions")
    out = runner.describe(cfg, t, argv, runner.worktree_path(cfg, t), "bypassPermissions")
    assert "DRY-RUN" in out
    assert "claude -p" in out
    assert "none (no .mcp.json)" in out


def test_parse_result_reads_cost_and_text():
    raw = '{"result": "hello", "total_cost_usd": 0.0123, "is_error": false}'
    res = runner._parse_result(raw)
    assert res.ok is True
    assert res.text == "hello"
    assert res.cost_usd == 0.0123


def test_parse_result_flags_error():
    raw = '{"result": "boom", "total_cost_usd": 0.01, "is_error": true}'
    res = runner._parse_result(raw)
    assert res.ok is False


def test_parse_result_non_json_is_treated_as_text():
    res = runner._parse_result("plain text output")
    assert res.ok is True
    assert res.text == "plain text output"
    assert res.cost_usd == 0.0


def test_ledger_accumulates_per_day(tmp_path):
    path = tmp_path / "ledger.json"
    assert ledger.spent_today(path, day="2026-07-27") == 0.0
    ledger.record(path, 0.10, day="2026-07-27")
    ledger.record(path, 0.05, day="2026-07-27")
    assert abs(ledger.spent_today(path, day="2026-07-27") - 0.15) < 1e-9
    # A different day is tracked separately.
    assert ledger.spent_today(path, day="2026-07-28") == 0.0


def test_ledger_ignores_negative(tmp_path):
    path = tmp_path / "ledger.json"
    ledger.record(path, -5.0, day="2026-07-27")
    assert ledger.spent_today(path, day="2026-07-27") == 0.0


def test_sanitized_env_strips_secrets_keeps_innocuous():
    base = {
        "PATH": "/usr/bin", "HOME": "/home/hllmr", "CURIA_ARMED": "1",
        "OPENROUTER_API_KEY": "sk-xxx", "HERMES_USER0_WEB_TOKEN": "t",
        "POSTGRES_PASSWORD": "p", "MAGIC_LINK_HMAC_SECRET": "h",
        "COHERE_API_KEY": "c", "RESEND_API_KEY": "r", "SOME_PRIVATE_KEY": "k",
    }
    out = runner.sanitized_env(base)
    assert out["PATH"] == "/usr/bin" and out["HOME"] == "/home/hllmr"
    assert out["CURIA_ARMED"] == "1"  # not secret-shaped; a run may need it
    for leaked in ("OPENROUTER_API_KEY", "HERMES_USER0_WEB_TOKEN",
                   "POSTGRES_PASSWORD", "MAGIC_LINK_HMAC_SECRET",
                   "COHERE_API_KEY", "RESEND_API_KEY", "SOME_PRIVATE_KEY"):
        assert leaked not in out
